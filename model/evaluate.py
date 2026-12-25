"""V2.4 automated grading and self-evaluation.

python3 run.py evaluate [--sports nfl,nba,nhl,mlb] [--date YYYY-MM-DD] [--days N] [--json] [--no-store]

Steps (v24_dashboard_spec.md section 1):
  1. fetch final scores -> game_results        2. closing lines
  3. pick graded snapshot (latest pregame)     4. settle forecasts + alerts
  5. realized CLV (priority chain)             6. rolling 7d / 30d / season metrics
  7. drift rules                               8. champion vs challenger
  9. write evaluation_runs

prediction_snapshots is never updated. Drift downgrades are display-only.
"""
from __future__ import annotations

import json
import math
import statistics
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import config
from backtest import metrics as M
from data import http
from data.books import canonical_book
from data.quality import parse_iso_utc
from markets.odds import american_to_prob, devig_with_crosscheck, logit_consensus
from models import distributions as D
from storage import db

ET = ZoneInfo(config.LOCAL_TZ)
ROOT = Path(__file__).resolve().parent
ALL_SPORTS = ("nfl", "nba", "nhl", "mlb")
MARKETS = ("moneyline", "spread", "total")
ESPN_SITE = "https://site.api.espn.com/apis/site/v2/sports"
ESPN_CORE = "https://sports.core.api.espn.com/v2/sports"
SEASON_START = {"nfl": (9, 1), "nba": (10, 1), "nhl": (10, 1), "mlb": (3, 15)}
MIN_PAIRED = {"nfl": 150, "nba": 250, "nhl": 250, "mlb": 400}
TIER_DOWN = {"strong": "actionable", "actionable": "watch", "watch": "none", "none": "none", "suspect": "suspect"}


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _table_exists(con, name: str) -> bool:
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def _utc(x) -> datetime | None:
    return parse_iso_utc(x)


def et_date(x) -> date | None:
    dt = _utc(x)
    return dt.astimezone(ET).date() if dt else None


def season_start(sport: str, ref: date) -> date:
    m, d = SEASON_START[sport]
    start = date(ref.year, m, d)
    if ref < start:
        start = date(ref.year - 1, m, d)
    return start


def _r(x, nd=4):
    if x is None:
        return None
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return round(x, nd) if math.isfinite(x) else None


def _int(x):
    try:
        return int(float(x))
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# 1. Results
# ---------------------------------------------------------------------------

def classify_espn_status(name: str, state: str | None, completed: bool | None, detail: str | None,
                         sport: str, period: int | None) -> tuple[str, str | None]:
    """Return (result_state, end_type) from an ESPN status.type block."""
    n = (name or "").upper()
    det = detail or ""
    if n == "STATUS_FINAL" or (completed and (state == "post") and "FINAL" in n):
        end = "REG"
        if "/OT" in det:
            end = "OT"
        elif "/SO" in det:
            end = "SO"
        elif sport == "mlb" and period and period > 9:
            end = "EXTRA_INNINGS"
        return "final", end
    if "POSTPONED" in n:
        return "postponed", None
    if "CANCEL" in n or "ABANDONED" in n or "FORFEIT" in n:
        return "canceled" if "CANCEL" in n else "void", None
    if "SUSPEND" in n:
        return "suspended", None
    return "pending", None


def classify_mlb_statsapi(status: dict) -> str:
    """MLB StatsAPI trap: postponed games carry abstractGameState='Final'. Use detailedState."""
    det = (status or {}).get("detailedState") or ""
    coded = (status or {}).get("codedGameState") or ""
    if det in ("Final", "Completed Early") and coded == "F":
        return "final"
    if det.startswith("Postponed"):
        return "postponed"
    if det.startswith("Cancel"):
        return "canceled"
    if det.startswith("Suspended"):
        return "suspended"
    return "pending"


def _espn_event_result(sport: str, e: dict, source: str) -> dict | None:
    try:
        c = e["competitions"][0]
    except (KeyError, IndexError):
        return None
    st = (c.get("status") or e.get("status") or {})
    t = st.get("type") or {}
    period = _int(st.get("period"))
    sides = {x.get("homeAway"): x for x in c.get("competitors", [])}
    if "home" not in sides or "away" not in sides:
        return None
    state, end = classify_espn_status(t.get("name", ""), t.get("state"), t.get("completed"),
                                      t.get("detail") or t.get("shortDetail"), sport, period)
    hs, as_ = _int(sides["home"].get("score")), _int(sides["away"].get("score"))
    if state == "final" and (hs is None or as_ is None):
        state = "pending"
    hreg = areg = None
    if sport == "nhl":
        hl = [_int(l.get("value")) for l in sides["home"].get("linescores", []) or []]
        al = [_int(l.get("value")) for l in sides["away"].get("linescores", []) or []]
        if len(hl) >= 3 and len(al) >= 3 and None not in hl[:3] + al[:3]:
            hreg, areg = sum(hl[:3]), sum(al[:3])
    start = e.get("date")
    try:
        start = datetime.fromisoformat(str(start).replace("Z", "+00:00")).astimezone(timezone.utc).isoformat()
    except ValueError:
        pass
    return {
        "sport": sport, "event_id": str(e.get("id")), "source": source, "source_game_id": None,
        "status_name": t.get("name"), "status_detail": t.get("detail") or t.get("shortDetail"),
        "result_state": state, "home_score": hs if state == "final" else None,
        "away_score": as_ if state == "final" else None, "end_type": end, "periods": period,
        "home_reg_score": hreg, "away_reg_score": areg, "start_utc": start,
        "home_abbr": (sides["home"].get("team") or {}).get("abbreviation"),
        "away_abbr": (sides["away"].get("team") or {}).get("abbreviation"),
    }


def fetch_espn_results(sport: str, day: date, fetcher=None) -> dict[str, dict]:
    get = fetcher or (lambda url, params=None: http.get(url, params=params, cache_seconds=0))
    path = config.SPORTS[sport].espn_path
    out: dict[str, dict] = {}
    try:
        j = get(f"{ESPN_SITE}/{path}/scoreboard", {"dates": day.strftime("%Y%m%d")})
    except Exception:
        j = {}
    for e in (j or {}).get("events", []) or []:
        r = _espn_event_result(sport, e, "espn_scoreboard")
        if r:
            out[r["event_id"]] = r
    return out


def fetch_espn_summary_result(sport: str, event_id: str, fetcher=None) -> dict | None:
    get = fetcher or (lambda url, params=None: http.get(url, params=params, cache_seconds=0))
    path = config.SPORTS[sport].espn_path
    try:
        s = get(f"{ESPN_SITE}/{path}/summary", {"event": event_id})
        hdr = (s or {}).get("header") or {}
        comp = (hdr.get("competitions") or [None])[0]
        if not comp:
            return None
        e = {"id": event_id, "date": comp.get("date"), "competitions": [comp]}
        return _espn_event_result(sport, e, "espn_summary")
    except Exception:
        return None


def fetch_nhl_crosscheck(day: date, fetcher=None) -> list[dict]:
    get = fetcher or (lambda url, params=None: http.get(url, params=params, cache_seconds=0))
    try:
        j = get(f"https://api-web.nhle.com/v1/score/{day.isoformat()}", None)
    except Exception:
        return []
    return list((j or {}).get("games", []) or [])


def fetch_mlb_crosscheck(day: date, fetcher=None) -> list[dict]:
    get = fetcher or (lambda url, params=None: http.get(url, params=params, cache_seconds=0))
    try:
        j = get("https://statsapi.mlb.com/api/v1/schedule",
                {"sportId": 1, "date": day.isoformat(), "hydrate": "linescore"})
    except Exception:
        return []
    return [g for d in (j or {}).get("dates", []) or [] for g in d.get("games", []) or []]


def apply_crosschecks(sport: str, results: dict[str, dict], day: date, fetcher=None) -> list[str]:
    """Cross-check ESPN results against NHL API / MLB StatsAPI. Returns notes."""
    notes: list[str] = []
    if sport == "nhl":
        games = fetch_nhl_crosscheck(day, fetcher)
        for r in results.values():
            for g in games:
                ha = config.norm_nhl(((g.get("homeTeam") or {}).get("abbrev")) or "")
                aa = config.norm_nhl(((g.get("awayTeam") or {}).get("abbrev")) or "")
                if ha != config.norm_nhl(r.get("home_abbr") or "") or aa != config.norm_nhl(r.get("away_abbr") or ""):
                    continue
                r["source_game_id"] = str(g.get("id"))
                gs, sched = g.get("gameState"), g.get("gameScheduleState")
                if sched in ("PPD",) and r["result_state"] != "final":
                    r["result_state"] = "postponed"
                elif sched in ("CNCL",) and r["result_state"] != "final":
                    r["result_state"] = "canceled"
                if gs in ("OFF", "FINAL") and r["result_state"] == "final":
                    hs, as_ = _int((g.get("homeTeam") or {}).get("score")), _int((g.get("awayTeam") or {}).get("score"))
                    if hs is not None and (hs, as_) != (r["home_score"], r["away_score"]):
                        notes.append(f"nhl {r['event_id']}: ESPN {r['away_score']}-{r['home_score']} vs NHL API {as_}-{hs}")
                    lpt = ((g.get("gameOutcome") or {}).get("lastPeriodType")
                           or (g.get("periodDescriptor") or {}).get("periodType"))
                    if lpt in ("REG", "OT", "SO"):
                        r["end_type"] = lpt
    elif sport == "mlb":
        games = fetch_mlb_crosscheck(day, fetcher)
        for r in results.values():
            for g in games:
                ht = ((g.get("teams") or {}).get("home") or {}).get("team") or {}
                at = ((g.get("teams") or {}).get("away") or {}).get("team") or {}
                # match on name containment of abbreviation is unreliable; use ESPN ids stored? fall back to names
                if not _mlb_team_match(r, ht, at):
                    continue
                st = classify_mlb_statsapi(g.get("status") or {})
                r["source_game_id"] = str(g.get("gamePk"))
                if st != "final" and r["result_state"] == "final":
                    # StatsAPI says not final (e.g. postponed reported as abstract Final) -> do not grade
                    notes.append(f"mlb {r['event_id']}: ESPN final but StatsAPI detailedState="
                                 f"{(g.get('status') or {}).get('detailedState')}")
                    r["result_state"] = st
                elif st == "final" and r["result_state"] != "final":
                    pass
                if st == "final":
                    hs = _int(((g.get("teams") or {}).get("home") or {}).get("score"))
                    as_ = _int(((g.get("teams") or {}).get("away") or {}).get("score"))
                    if r["result_state"] == "final" and hs is not None and (hs, as_) != (r["home_score"], r["away_score"]):
                        notes.append(f"mlb {r['event_id']}: score mismatch ESPN vs StatsAPI")
                    inn = _int((g.get("linescore") or {}).get("currentInning"))
                    if inn and inn > 9:
                        r["end_type"] = "EXTRA_INNINGS"
                r["status_detail"] = r.get("status_detail")
                break
    return notes


def _mlb_team_match(r: dict, ht: dict, at: dict) -> bool:
    def norm(s):
        return "".join(ch for ch in (s or "").lower() if ch.isalnum())
    hn, an = norm(ht.get("name")), norm(at.get("name"))
    rh, ra = norm(r.get("home_name")), norm(r.get("away_name"))
    if rh and ra:
        return rh == hn and ra == an
    # abbreviation fallback
    return (config.norm_mlb(ht.get("abbreviation") or "") == config.norm_mlb(r.get("home_abbr") or "")
            and config.norm_mlb(at.get("abbreviation") or "") == config.norm_mlb(r.get("away_abbr") or ""))


# ---------------------------------------------------------------------------
# 2. Settlement
# ---------------------------------------------------------------------------

def settle_bet(sport: str, market: str, side: str, line: float | None, home_abbr: str, away_abbr: str,
               home_score: int, away_score: int) -> str:
    """Push-aware settlement. Scores are as reported (include OT/SO/extra innings; NHL SO = +1 winner)."""
    margin = home_score - away_score
    total = home_score + away_score
    s = (side or "").strip()
    if market == "moneyline":
        if margin == 0:
            return "push" if sport == "nfl" else "loss" if sport in ("nhl", "mlb", "nba") else "push"
        home_won = margin > 0
        if s == home_abbr or s.lower() == "home":
            return "win" if home_won else "loss"
        if s == away_abbr or s.lower() == "away":
            return "loss" if home_won else "win"
        raise ValueError(f"unknown moneyline side {side!r}")
    if market == "spread":
        if line is None:
            raise ValueError("spread bet without line")
        if s == home_abbr or s.lower() == "home":
            v = margin + float(line)       # line is side-oriented (home spread)
        elif s == away_abbr or s.lower() == "away":
            v = -margin + float(line)      # line is side-oriented (away spread = -spread_home)
        else:
            raise ValueError(f"unknown spread side {side!r}")
    elif market == "total":
        if line is None:
            raise ValueError("total bet without line")
        if s.lower() == "over":
            v = total - float(line)
        elif s.lower() == "under":
            v = float(line) - total
        else:
            raise ValueError(f"unknown total side {side!r}")
    else:
        raise ValueError(f"unknown market {market!r}")
    if abs(v) < 1e-9:
        return "push"
    return "win" if v > 0 else "loss"


def settle_reference(sport: str, market: str, line: float | None, home_score: int, away_score: int,
                     home_abbr: str) -> str:
    """Outcome of the reference side (home / over) for forecast grading."""
    side = "over" if market == "total" else home_abbr
    return settle_bet(sport, market, side, line, home_abbr, "", home_score, away_score)


def pnl_flat(result: str, price: int | None) -> float | None:
    if result == "void":
        return 0.0
    if price is None:
        return None
    return round(M.settle_bet_profit(result, M.american_to_decimal(price)), 4)


def pnl_kelly(result: str, price: int | None, stake_fraction: float | None, tier: str) -> float | None:
    if result == "void":
        return 0.0
    if price is None:
        return None
    units = 0.0 if tier == "suspect" else float(stake_fraction or 0.0) * 100.0
    b = M.american_to_decimal(price) - 1.0
    mult = b if result == "win" else (0.0 if result == "push" else -1.0)
    return round(units * mult, 4)


# ---------------------------------------------------------------------------
# 3. Graded snapshot selection
# ---------------------------------------------------------------------------

def pick_graded_snapshots(con, sport: str, event_id: str, start_utc: str) -> list[dict]:
    """Latest prediction_snapshots row per model_version with captured_at < start_utc."""
    start = _utc(start_utc)
    rows = con.execute(
        "SELECT * FROM prediction_snapshots WHERE sport=? AND event_id=? ORDER BY captured_at",
        (sport, event_id)).fetchall()
    best: dict[str, dict] = {}
    for r in rows:
        cap = _utc(r["captured_at"])
        if cap is None or start is None or not (cap < start):
            continue
        mv = r["model_version"]
        if mv not in best or cap >= _utc(best[mv]["captured_at"]):
            best[mv] = dict(r)
    return list(best.values())


def _median(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def consensus_line_at_snapshot(lines: list[dict], alerts: list[dict], market: str) -> float | None:
    # NOTE: for spreads alerts_json[].consensus_fair_value is the consensus fair HOME MARGIN
    # (opposite sign to spread_home), so it is only used for totals. Spread uses the median
    # consensus spread_home across the snapshot's books.
    if market == "total":
        for a in alerts:
            if a.get("market") == "total" and a.get("consensus_fair_value") is not None:
                return float(a["consensus_fair_value"])
    key = "spread_home" if market == "spread" else "total"
    vals = []
    for ln in lines:
        b = canonical_book(ln.get("book"))
        if b == "espn_draftkings" and any(canonical_book(x.get("book")) == "draftkings" for x in lines):
            continue
        vals.append(ln.get(key))
    return _median(vals)


def forecast_prob(
    sport: str,
    proj: dict,
    market: str,
    line: float | None,
    *,
    evaluated_markets: list[dict] | None = None,
) -> float | None:
    """Return the exact originally published simulation probability (V2.5 Priority 6).

    Reads stored evaluated_markets (from evaluated_markets table or proj['simulation']['evaluated_markets'])
    first. Only falls back to legacy analytical PMF reconstruction for pre-V2.5 snapshots.
    """
    em_list = evaluated_markets
    if em_list is None:
        em_list = ((proj.get("simulation") or {}).get("evaluated_markets")) or []
    for em in em_list:
        if em.get("market") != market:
            continue
        if market == "moneyline":
            p = em.get("market_independent_prob")
            if p is not None:
                return float(p)
        else:
            ref_line = em.get("reference_line")
            if line is None or (ref_line is not None and abs(float(ref_line) - float(line)) < 1e-6):
                p = em.get("market_independent_prob")
                if p is not None:
                    return float(p)
    if market == "moneyline":
        sim_mip = ((proj.get("simulation") or {}).get("market_independent_prob") or {}).get("ml_home")
        if sim_mip is not None:
            return float(sim_mip)
        p = proj.get("home_win_prob")
        return float(p) if p is not None else None
    if line is None or proj.get("proj_margin_home") is None or proj.get("proj_total") is None:
        return None
    pm = D.game_pmfs(sport, float(proj["proj_margin_home"]), float(proj["proj_total"]),
                     proj_home_score=proj.get("proj_home_score"), proj_away_score=proj.get("proj_away_score"),
                     sigma_margin_mult=float(proj.get("sigma_margin_mult") or 1.0),
                     sigma_total_mult=float(proj.get("sigma_total_mult") or 1.0))
    if market == "spread":
        w, p, l = D.settle_spread(pm["margin_pmf"], float(line))
    else:
        w, p, l = D.settle_total(pm["total_pmf"], float(line))
    return float(D.conditional_win_prob(w, l))


# ---------------------------------------------------------------------------
# 4. Closing lines & CLV
# ---------------------------------------------------------------------------

def _book_rows_before_start(con, sport, event_id, book, start: datetime) -> list[dict]:
    rows = con.execute("SELECT * FROM market_snapshots WHERE sport=? AND event_id=? ORDER BY captured_at",
                       (sport, event_id)).fetchall()
    out = []
    cb = canonical_book(book)
    for r in rows:
        rb = r["book"]
        if canonical_book(rb) != cb and not (cb == "draftkings" and rb == "espn_draftkings"):
            continue
        cap = _utc(r["captured_at"])
        if cap is None or not (cap < start):
            continue
        out.append(dict(r) | {"_cap": cap, "_espn": rb == "espn_draftkings"})
    # prefer real book rows over the ESPN DraftKings proxy when both exist at the same time
    return out


def _latest(rows: list[dict]) -> dict | None:
    if not rows:
        return None
    real = [r for r in rows if not r.get("_espn")]
    pool = real or rows
    return max(pool, key=lambda r: r["_cap"])


def find_closing_quote(con, sport: str, event_id: str, book: str, start_utc: str,
                       core_lookup=None, *, entry_captured_at: str | None = None) -> dict:
    """Priority chain: snapshot_close_t15 -> snapshot_close_early -> closing_lines -> espn_core_close_proxy -> missing.

    V2.5 Priority 6: never count the original entry quote (captured_at <= entry_captured_at)
    as independent closing-line evidence!
    """
    start = _utc(start_utc)
    if start is None:
        return {"clv_source": "missing"}
    entry_dt = _utc(entry_captured_at) if entry_captured_at else None
    rows = _book_rows_before_start(con, sport, event_id, book, start)
    if entry_dt is not None:
        rows = [r for r in rows if r["_cap"] > entry_dt]
    t15 = [r for r in rows if r["_cap"] >= start - timedelta(minutes=15)]
    pick = _latest(t15)
    if pick:
        return _quote_from_row(pick, "snapshot_close_t15", start)
    pick = _latest(rows)
    if pick:
        return _quote_from_row(pick, "snapshot_close_early", start)
    cb = canonical_book(book)
    for r in con.execute("SELECT * FROM closing_lines WHERE sport=? AND event_id=?", (sport, event_id)).fetchall():
        if canonical_book(r["book"]) == cb:
            cap = _utc(r["captured_at"])
            if cap is not None and cap <= start and (entry_dt is None or cap > entry_dt):
                return _quote_from_row(dict(r) | {"_cap": cap}, "closing_lines", start)
    if core_lookup is not None:
        q = core_lookup(sport, event_id, book)
        if q:
            return q | {"clv_source": "espn_core_close_proxy"}
    return {"clv_source": "missing"}


def _quote_from_row(r: dict, source: str, start: datetime) -> dict:
    return {
        "clv_source": source, "close_book": canonical_book(r.get("book")),
        "close_captured_at": r.get("captured_at"),
        "close_age_min": round((start - r["_cap"]).total_seconds() / 60.0, 1) if r.get("_cap") else None,
        "spread_home": r.get("spread_home"), "spread_home_price": r.get("spread_home_price"),
        "spread_away_price": r.get("spread_away_price"), "total": r.get("total"),
        "over_price": r.get("over_price"), "under_price": r.get("under_price"),
        "ml_home": r.get("ml_home"), "ml_away": r.get("ml_away"),
    }


def _core_american(x):
    if x is None:
        return None
    s = str(x).strip().upper()
    if s in ("EVEN", "EV"):
        return 100
    try:
        return int(round(float(s.replace("+", ""))))
    except ValueError:
        return None


def _core_line(x):
    if x is None:
        return None
    s = str(x).strip().lower().replace("+", "")
    if s in ("pk", "even"):
        return 0.0
    try:
        return float(s)
    except ValueError:
        return None


def espn_core_close(sport: str, event_id: str, book: str, fetcher=None) -> dict | None:
    """ESPN Core odds close proxy with the v2_data_research.md validation traps."""
    get = fetcher or (lambda url, params=None: http.get(url, params=params, cache_seconds=3600))
    path = config.SPORTS[sport].espn_path
    try:
        j = get(f"{ESPN_CORE}/{path}/events/{event_id}/competitions/{event_id}/odds", None)
    except Exception:
        return None
    items = (j or {}).get("items") or []
    cb = canonical_book(book)
    chosen = None
    for it in items:
        pb = canonical_book((it.get("provider") or {}).get("name"))
        if pb == cb:
            chosen = it
            break
    if chosen is None:
        dk = [it for it in items if canonical_book((it.get("provider") or {}).get("name")) == "draftkings"]
        chosen = dk[0] if dk else (items[0] if items else None)
    if chosen is None:
        return None
    hto, ato = chosen.get("homeTeamOdds") or {}, chosen.get("awayTeamOdds") or {}

    def close_or_current(side_obj, key):
        c = (side_obj.get("close") or {}).get(key) or {}
        cur = (side_obj.get("current") or {}).get(key) or {}
        return c, cur

    c, cur = close_or_current(hto, "pointSpread")
    spread = _core_line(c.get("american"))
    if spread is None or abs(spread) >= 100 or (sport == "mlb" and abs(spread) != 1.5) or (sport == "mlb" and spread == 0):
        spread = _core_line(cur.get("american"))
        if spread is None:
            spread = _core_line(chosen.get("spread"))
            if spread is not None and hto.get("favorite") is False and spread > 0:
                spread = -spread
    if spread is not None and (abs(spread) >= 100 or (sport == "mlb" and abs(spread) != 1.5)):
        spread = None
    shp_c, shp_cur = close_or_current(hto, "spread")
    sap_c, sap_cur = close_or_current(ato, "spread")
    mlh_c, mlh_cur = close_or_current(hto, "moneyLine")
    mla_c, mla_cur = close_or_current(ato, "moneyLine")
    tot_close = (chosen.get("close") or {}).get("total") or {}
    tot_cur = (chosen.get("current") or {}).get("total") or {}
    total = _core_line(tot_close.get("american"))
    if total is None or total < 1:
        total = _core_line(tot_cur.get("american")) or _core_line(chosen.get("overUnder"))
    ov_c = (chosen.get("close") or {}).get("over") or {}
    un_c = (chosen.get("close") or {}).get("under") or {}
    return {
        "close_book": canonical_book((chosen.get("provider") or {}).get("name")),
        "close_captured_at": None, "close_age_min": None,
        "spread_home": spread,
        "spread_home_price": _core_american(shp_c.get("american")) or _core_american(shp_cur.get("american")),
        "spread_away_price": _core_american(sap_c.get("american")) or _core_american(sap_cur.get("american")),
        "total": total,
        "over_price": _core_american(ov_c.get("american")) or _core_american(chosen.get("overOdds")),
        "under_price": _core_american(un_c.get("american")) or _core_american(chosen.get("underOdds")),
        "ml_home": _core_american(mlh_c.get("american")) or _core_american(mlh_cur.get("american")) or _core_american(hto.get("moneyLine")),
        "ml_away": _core_american(mla_c.get("american")) or _core_american(mla_cur.get("american")) or _core_american(ato.get("moneyLine")),
    }


def side_close_values(q: dict, market: str, side: str, home_abbr: str) -> tuple[float | None, int | None, int | None]:
    """Return (close_line_side, close_price_side, close_price_other) for the bet side."""
    is_home = side == home_abbr or side.lower() == "home"
    if market == "moneyline":
        return (None, q.get("ml_home"), q.get("ml_away")) if is_home else (None, q.get("ml_away"), q.get("ml_home"))
    if market == "spread":
        sh = q.get("spread_home")
        if sh is None:
            return None, None, None
        if is_home:
            return float(sh), q.get("spread_home_price"), q.get("spread_away_price")
        return -float(sh), q.get("spread_away_price"), q.get("spread_home_price")
    if market == "total":
        t = q.get("total")
        if side.lower() == "over":
            return t, q.get("over_price"), q.get("under_price")
        return t, q.get("under_price"), q.get("over_price")
    return None, None, None


def compute_bet_clv(market: str, side: str, bet_line: float | None, bet_price: int | None,
                    close_line_side: float | None, close_price: int | None, close_other: int | None) -> dict:
    out = {"clv_points": None, "clv_cents": None, "clv_prob": None, "clv_ev": None}
    if market == "spread" and bet_line is not None and close_line_side is not None:
        out["clv_points"] = round(float(bet_line) - float(close_line_side), 2)
    elif market == "total" and bet_line is not None and close_line_side is not None:
        out["clv_points"] = round((float(close_line_side) - float(bet_line)) if side.lower() == "over"
                                  else (float(bet_line) - float(close_line_side)), 2)
    if bet_price is None or close_price is None:
        return out
    if market == "moneyline":
        out["clv_cents"] = round(100.0 * (american_to_prob(close_price) - american_to_prob(bet_price)), 3)
    p_close = None
    if close_other is not None:
        try:
            p_close = devig_with_crosscheck(close_price, close_other)["p_a"]
        except Exception:
            p_close = None
    if p_close is None:
        p_close = american_to_prob(close_price)
    # line moved: probability CLV is only comparable at the same line for spread/total
    if market in ("spread", "total") and out["clv_points"] not in (None, 0.0):
        return out
    c = M.compute_clv(M.american_to_decimal(bet_price), float(p_close))
    out["clv_prob"] = _r(c["clv_prob"], 5)
    out["clv_ev"] = _r(c["clv_ev"], 5)
    return out


def _logit_mean(ps):
    ps = [min(max(float(p), 1e-6), 1 - 1e-6) for p in ps if p is not None]
    if not ps:
        return None
    return float(D.expit(sum(D.logit(p) for p in ps) / len(ps)))


def closing_consensus_probs(con, sport, event_id, start_utc, lines_fallback=None) -> dict:
    """Devigged closing consensus probability of the reference side per market, plus consensus lines."""
    start = _utc(start_utc)
    per_book: dict[str, dict] = {}
    if start is not None:
        for r in con.execute("SELECT * FROM market_snapshots WHERE sport=? AND event_id=? ORDER BY captured_at",
                             (sport, event_id)).fetchall():
            cap = _utc(r["captured_at"])
            if cap is None or not (cap < start):
                continue
            b = canonical_book(r["book"])
            if b == "espn_draftkings":
                b = "draftkings"
            per_book[b] = dict(r)
    if not per_book:
        for r in con.execute("SELECT * FROM closing_lines WHERE sport=? AND event_id=?", (sport, event_id)).fetchall():
            per_book[canonical_book(r["book"])] = dict(r)
    out = {"moneyline": None, "spread": None, "total": None, "spread_line": None, "total_line": None, "n_books": len(per_book)}
    ml, sh, ov = [], [], []
    for r in per_book.values():
        if r.get("ml_home") is not None and r.get("ml_away") is not None:
            ml.append(devig_with_crosscheck(r["ml_home"], r["ml_away"])["p_a"])
        if r.get("spread_home") is not None:
            sh.append(r["spread_home"])
            if r.get("spread_home_price") is not None and r.get("spread_away_price") is not None:
                out.setdefault("_sp", []).append((r["spread_home"], devig_with_crosscheck(r["spread_home_price"], r["spread_away_price"])["p_a"]))
        if r.get("total") is not None:
            ov.append(r["total"])
            if r.get("over_price") is not None and r.get("under_price") is not None:
                out.setdefault("_to", []).append((r["total"], devig_with_crosscheck(r["over_price"], r["under_price"])["p_a"]))
    if ml:
        out["moneyline"] = _logit_mean(ml)
    out["spread_line"] = _median(sh)
    out["total_line"] = _median(ov)
    sp = [p for l, p in out.pop("_sp", []) if l == out["spread_line"]]
    to = [p for l, p in out.pop("_to", []) if l == out["total_line"]]
    if sp:
        out["spread"] = _logit_mean(sp)
    if to:
        out["total"] = _logit_mean(to)
    return out


# ---------------------------------------------------------------------------
# 5. Rolling metrics
# ---------------------------------------------------------------------------

def _perf_block(preds: list[dict], bets: list[dict], games_meta: dict) -> dict:
    """preds: graded_predictions rows (+ start_utc, proj values); bets: graded_bets rows."""
    decided_p = [p for p in preds if p["result"] in ("win", "loss") and p["outcome"] is not None]
    n_games = len({(p["sport"], p["event_id"]) for p in preds})
    rec = {"w": 0, "l": 0, "p": 0, "v": 0}
    for b in bets:
        rec[{"win": "w", "loss": "l", "push": "p", "void": "v"}[b["result"]]] += 1
    decided_b = [b for b in bets if b["result"] in ("win", "loss")]
    flat = [float(b["pnl_flat_units"] or 0.0) for b in decided_b]
    roi_flat = sum(flat) / len(decided_b) if decided_b else None
    placed = [b for b in bets if b["result"] != "void"]
    roi_flat_placed = (sum(float(b["pnl_flat_units"] or 0.0) for b in placed) / len(placed)) if placed else None
    kr = sum(0.0 if b["tier"] == "suspect" else float(b["stake_fraction"] or 0.0) * 100.0 for b in placed)
    roi_kelly = (sum(float(b["pnl_kelly_units"] or 0.0) for b in placed) / kr) if kr > 0 else None
    mdd = None
    if placed:
        seq = sorted(placed, key=lambda b: (b.get("start_utc") or "", b["id"] if "id" in b else 0))
        eq = M.equity_and_drawdown([float(b["pnl_flat_units"] or 0.0) for b in seq], flat_units=True)
        mdd = eq.get("max_drawdown")
    clv_bets = [b for b in bets if b["result"] != "void"]
    with_clv = [b for b in clv_bets if b.get("clv_prob") is not None or b.get("clv_points") is not None]
    cp = [float(b["clv_prob"]) for b in clv_bets if b.get("clv_prob") is not None]
    cpts = [float(b["clv_points"]) for b in clv_bets if b.get("clv_points") is not None]
    coverage = (len(with_clv) / len(clv_bets)) if clv_bets else None
    beat = (sum(1 for b in with_clv if (b.get("clv_prob") if b.get("clv_prob") is not None else b.get("clv_points")) > 0)
            / len(with_clv)) if with_clv else None

    probs = [float(p["p_model"]) for p in decided_p]
    ys = [int(p["outcome"]) for p in decided_p]
    brier = M.brier_score(probs, ys) if ys else None
    ll = M.log_loss(probs, ys) if ys else None
    mk = [p for p in decided_p if p.get("p_market_close") is not None]
    brier_m = M.brier_score([float(p["p_market_close"]) for p in mk], [int(p["outcome"]) for p in mk]) if mk else None
    ll_m = M.log_loss([float(p["p_market_close"]) for p in mk], [int(p["outcome"]) for p in mk]) if mk else None
    brier_model_same = M.brier_score([float(p["p_model"]) for p in mk], [int(p["outcome"]) for p in mk]) if mk else None
    bss = M.brier_skill_score(brier_model_same, brier_m) if mk else None
    ece = slope = intercept = None
    bins = []
    if ys:
        er = M.ece_and_reliability(probs, ys)
        ece = er.get("ece") if len(ys) >= 50 else None
        slope, intercept = er.get("cal_slope"), er.get("cal_intercept")
        for i, b in enumerate(er.get("bins") or []):
            bins.append({"bin_lo": i / 10, "bin_hi": (i + 1) / 10, "n": b["n"], "mean_p": b["conf"],
                         "obs_rate": b["acc"], "ci_low": b["wilson_lo"], "ci_high": b["wilson_hi"]})
    # scoring errors (one row per game x model_version)
    seen = set()
    pm_, am_, pt_, at_ = [], [], [], []
    for p in preds:
        k = (p["snapshot_id"])
        g = games_meta.get(k)
        if k in seen or not g:
            continue
        seen.add(k)
        if g.get("proj_margin_home") is not None:
            pm_.append(g["proj_margin_home"]); am_.append(g["actual_margin"])
        if g.get("proj_total") is not None:
            pt_.append(g["proj_total"]); at_.append(g["actual_total"])
    scoring = M.scoring_errors(pm_, am_, pt_, at_) if pm_ or pt_ else {}
    return {
        "n_games": n_games, "n_forecasts": len(decided_p), "n_bets": len(bets), "record": rec,
        "win_rate": _r(rec["w"] / (rec["w"] + rec["l"])) if rec["w"] + rec["l"] else None,
        "roi_flat": _r(roi_flat), "roi_flat_per_bet_placed": _r(roi_flat_placed), "roi_kelly": _r(roi_kelly),
        "max_drawdown_units": _r(mdd, 3),
        "mean_clv_prob": _r(sum(cp) / len(cp), 5) if cp else None,
        "mean_clv_points": _r(sum(cpts) / len(cpts), 3) if cpts else None,
        "clv_beat_rate": _r(beat), "clv_coverage": _r(coverage),
        "brier": _r(brier), "brier_market": _r(brier_m), "brier_skill": _r(bss),
        "log_loss": _r(ll), "log_loss_market": _r(ll_m),
        "ece": _r(ece), "ece_status": "ok" if len(ys) >= 50 else "insufficient",
        "cal_slope": _r(slope), "cal_intercept": _r(intercept),
        "reliability": bins, "scoring": scoring,
        "insufficient": len(ys) < 50,
    }


def _window_filter(rows: list[dict], start: date, end: date) -> list[dict]:
    out = []
    for r in rows:
        d = et_date(r.get("start_utc"))
        if d is not None and start <= d <= end:
            out.append(r)
    return out


def rolling_metrics(preds: list[dict], bets: list[dict], games_meta: dict, sports: list[str], ref: date) -> dict:
    res: dict[str, Any] = {"windows": {}, "by_sport": {}, "by_tier": {}, "by_market": {}, "by_version": []}
    windows = {}
    for w in ("7d", "30d"):
        n = 7 if w == "7d" else 30
        windows[w] = (ref - timedelta(days=n - 1), ref)
    season_starts = [season_start(s, ref) for s in sports] or [ref]
    windows["season"] = (min(season_starts), ref)
    for w, (a, b) in windows.items():
        res["windows"][w] = _perf_block(_window_filter(preds, a, b), _window_filter(bets, a, b), games_meta)
        res["windows"][w]["date_from"] = a.isoformat()
        res["windows"][w]["date_to"] = b.isoformat()
    for s in sports:
        ss = season_start(s, ref)
        res["by_sport"][s] = {}
        for w in ("7d", "30d", "season"):
            a, b = windows[w]
            if w == "season":
                a = ss
            ps = [p for p in _window_filter(preds, a, b) if p["sport"] == s]
            bs = [x for x in _window_filter(bets, a, b) if x["sport"] == s]
            blk = _perf_block(ps, bs, games_meta)
            blk["by_market"] = {m: _perf_block([p for p in ps if p["market"] == m],
                                               [x for x in bs if x["market"] == m], games_meta)
                                for m in MARKETS}
            res["by_sport"][s][w] = blk
    a, b = windows["season"]
    ps_season = _window_filter(preds, a, b)
    bs_season = _window_filter(bets, a, b)
    for t in ("watch", "actionable", "strong", "suspect"):
        res["by_tier"][t] = _perf_block([], [x for x in bs_season if x["tier"] == t], games_meta)
    for m in MARKETS:
        res["by_market"][m] = _perf_block([p for p in ps_season if p["market"] == m],
                                          [x for x in bs_season if x["market"] == m], games_meta)
    versions = sorted({(p["sport"], p["model_version"]) for p in preds})
    for s, mv in versions:
        blk = _perf_block([p for p in ps_season if p["sport"] == s and p["model_version"] == mv],
                          [x for x in bs_season if x["sport"] == s and x["model_version"] == mv], games_meta)
        res["by_version"].append({"sport": s, "model_version": mv, "n": blk["n_forecasts"], "brier": blk["brier"],
                                  "log_loss": blk["log_loss"], "ece": blk["ece"]})
    # cumulative flat / kelly units by ET date
    cum, cf, ck = [], 0.0, 0.0
    by_day: dict[str, list[dict]] = {}
    for x in sorted(bets, key=lambda b: b.get("start_utc") or ""):
        d = et_date(x.get("start_utc"))
        if d:
            by_day.setdefault(d.isoformat(), []).append(x)
    peak = 0.0
    for d in sorted(by_day):
        cf += sum(float(x["pnl_flat_units"] or 0.0) for x in by_day[d] if x["result"] != "void")
        ck += sum(float(x["pnl_kelly_units"] or 0.0) for x in by_day[d] if x["result"] != "void")
        peak = max(peak, cf)
        cum.append({"date": d, "flat_units": round(cf, 3), "kelly_units": round(ck, 3),
                    "drawdown_units": round(peak - cf, 3)})
    res["cumulative"] = cum
    return res


# ---------------------------------------------------------------------------
# 6. Drift
# ---------------------------------------------------------------------------

def load_baseline() -> dict:
    p = ROOT / "output" / "backtest_v21_report.json"
    out: dict = {}
    try:
        d = json.loads(p.read_text())
        for s, v in (d.get("sports") or {}).items():
            out[s] = {m: {"log_loss": mm.get("logloss_model"), "brier": mm.get("brier_model")}
                      for m, mm in (v.get("markets") or {}).items()}
    except Exception:
        pass
    return out


_MKEY = {"moneyline": "ml", "spread": "spread", "total": "total"}


def drift_candidates(sport: str, model_version: str, preds30: list[dict], bets30: list[dict],
                     preds_season: list[dict], bets_season: list[dict], baseline: dict) -> dict:
    """Evaluate drift rules. Returns {status, window, candidates:[...]} without persistence logic."""
    def decided(ps):
        return [p for p in ps if p["result"] in ("win", "loss") and p["outcome"] is not None]
    window = "30d"
    ps, bs = decided(preds30), bets30
    if len({p["event_id"] for p in ps}) < 50:
        window = "season"
        ps, bs = decided(preds_season), bets_season
    n_games = len({p["event_id"] for p in ps})
    if n_games < 50:
        return {"status": "insufficient", "window": window, "n_games": n_games, "candidates": []}
    cands = []
    clv = [float(b["clv_prob"]) for b in bs if b.get("clv_prob") is not None and b["result"] != "void"]
    if len(clv) >= 50:
        v = sum(clv) / len(clv)
        sev = "CRITICAL" if v < -0.015 else "WARN" if v < -0.005 else None
        if sev:
            cands.append({"rule": "clv_negative", "market": None, "value": v, "threshold": -0.015 if sev == "CRITICAL" else -0.005,
                          "n": len(clv), "severity": sev, "immediate": v < -0.03})
    scopes = [(None, ps)] + [(m, [p for p in ps if p["market"] == m]) for m in MARKETS]
    for m, sub in scopes:
        if len(sub) < (50 if m is None else 50):
            continue
        mk = [p for p in sub if p.get("p_market_close") is not None]
        if len(mk) >= 50:
            diff = (M.brier_score([p["p_model"] for p in mk], [p["outcome"] for p in mk])
                    - M.brier_score([p["p_market_close"] for p in mk], [p["outcome"] for p in mk]))
            sev = "CRITICAL" if diff > 0.015 else "WARN" if diff > 0.010 else None
            if sev:
                cands.append({"rule": "brier_vs_market", "market": m, "value": diff,
                              "threshold": 0.015 if sev == "CRITICAL" else 0.010, "n": len(mk), "severity": sev})
        er = M.ece_and_reliability([p["p_model"] for p in sub], [p["outcome"] for p in sub])
        if len(sub) >= 100 and er.get("ece") is not None:
            e = er["ece"]
            sev = "CRITICAL" if e > 0.06 else "WARN" if e > 0.05 else None
            if sev:
                cands.append({"rule": "ece_high", "market": m, "value": e,
                              "threshold": 0.06 if sev == "CRITICAL" else 0.05, "n": len(sub), "severity": sev})
        slope = er.get("cal_slope")
        if slope is not None:
            sev = None
            if slope < 0.50:
                sev = "CRITICAL"
            elif slope < 0.80 or slope > 1.25:
                sev = "WARN"
            if sev:
                cands.append({"rule": "slope_low", "market": m, "value": slope,
                              "threshold": 0.50 if sev == "CRITICAL" else 0.80, "n": len(sub), "severity": sev})
        if m is not None:
            base = ((baseline.get(sport) or {}).get(_MKEY[m]) or {}).get("log_loss")
            if base is not None:
                ll = M.log_loss([p["p_model"] for p in sub], [p["outcome"] for p in sub])
                worse = ll - base
                sev = None
                if worse > 0.03:
                    diffs = []
                    for p in sub:
                        pp = min(max(p["p_model"], 1e-6), 1 - 1e-6)
                        diffs.append(-(p["outcome"] * math.log(pp) + (1 - p["outcome"]) * math.log(1 - pp)) - base)
                    try:
                        bt = M.paired_cluster_bootstrap(diffs, [str(et_date(p.get("start_utc"))) for p in sub],
                                                        n_boot=2000, alternative="greater")
                        pv = bt.get("p_value", 1.0)
                    except Exception:
                        pv = 1.0
                    sev = "CRITICAL" if pv < 0.05 else "WARN"
                elif worse > 0.02:
                    sev = "WARN"
                if sev:
                    cands.append({"rule": "ll_degraded", "market": m, "value": worse,
                                  "threshold": 0.03 if sev == "CRITICAL" else 0.02, "n": len(sub), "severity": sev})
    return {"status": "evaluated", "window": window, "n_games": n_games, "candidates": cands}


def apply_persistence(cands: list[dict], prev_candidates: list[dict]) -> list[dict]:
    """WARN and CRITICAL need 2 consecutive runs, except CLV < -3% which raises immediately."""
    prev_keys = {(c["rule"], c.get("market")) for c in prev_candidates}
    raised = []
    for c in cands:
        if c.get("immediate") or (c["rule"], c.get("market")) in prev_keys:
            raised.append(c)
    return raised


# ---------------------------------------------------------------------------
# 7. Champion vs challenger
# ---------------------------------------------------------------------------

def _ll_each(p):
    pp = min(max(float(p["p_model"]), 1e-6), 1 - 1e-6)
    y = p["outcome"]
    return -(y * math.log(pp) + (1 - y) * math.log(1 - pp))


def champion_challenger(con, sport: str, preds: list[dict], bets: list[dict]) -> list[dict]:
    reg = {r["model_version"]: r["role"] for r in con.execute(
        "SELECT model_version, role FROM model_registry WHERE sport=?", (sport,)).fetchall()}
    champs = [mv for mv, role in reg.items() if role == "champion"]
    if not champs:
        return []
    champ = champs[0]
    out = []
    versions = sorted({p["model_version"] for p in preds if p["sport"] == sport})
    for chal in versions:
        if chal == champ:
            continue
        role = reg.get(chal, "unregistered")
        dec = [p for p in preds if p["sport"] == sport and p["result"] in ("win", "loss")]
        a = {(p["event_id"], p["market"]): p for p in dec if p["model_version"] == champ}
        b = {(p["event_id"], p["market"]): p for p in dec if p["model_version"] == chal}
        keys = sorted(set(a) & set(b))
        n_paired = len({k[0] for k in keys})
        res = {"sport": sport, "champion": champ, "challenger": chal, "challenger_role": role,
               "n_paired_games": n_paired, "min_paired_games": MIN_PAIRED[sport], "promote": False, "gates": {}}
        if n_paired < MIN_PAIRED[sport]:
            res["decision"] = "insufficient_paired_games"
            out.append(res)
            continue
        clusters = [str(et_date(a[k].get("start_utc"))) for k in keys]
        dll = [_ll_each(b[k]) - _ll_each(a[k]) for k in keys]
        dbr = [(b[k]["p_model"] - b[k]["outcome"]) ** 2 - (a[k]["p_model"] - a[k]["outcome"]) ** 2 for k in keys]
        bl = M.paired_cluster_bootstrap(dll, clusters, alternative="less")
        bb = M.paired_cluster_bootstrap(dbr, clusters, alternative="two-sided")
        pvals, idx = [], []
        for m in MARKETS:
            km = [k for k in keys if k[1] == m]
            if len(km) >= 10:
                bm = M.paired_cluster_bootstrap([_ll_each(b[k]) - _ll_each(a[k]) for k in km],
                                                [str(et_date(a[k].get("start_utc"))) for k in km], alternative="less")
                pvals.append(bm.get("p_value", 1.0)); idx.append(m)
        holm = M.holm_correction(pvals) if pvals else []
        g1 = bl.get("ci_high", 1.0) < 0
        g2 = bb.get("theta_hat", 1.0) <= 0 and not (bb.get("ci_low", 0.0) > 0)
        g3 = bool(holm) and all(h < 0.05 for h in holm)
        ca = [x["clv_prob"] for x in bets if x["sport"] == sport and x["model_version"] == champ and x.get("clv_prob") is not None]
        cb = [x["clv_prob"] for x in bets if x["sport"] == sport and x["model_version"] == chal and x.get("clv_prob") is not None]
        na = len([x for x in bets if x["sport"] == sport and x["model_version"] == champ])
        cov = (len(cb) / max(1, len([x for x in bets if x["sport"] == sport and x["model_version"] == chal])))
        if cov < 0.70 or not ca or not cb:
            g4, g4note = True, "waived_low_clv_coverage"
        else:
            g4, g4note = (sum(cb) / len(cb) - sum(ca) / len(ca)) >= 0, "tested"
        ea = M.ece_and_reliability([a[k]["p_model"] for k in keys], [a[k]["outcome"] for k in keys])["ece"]
        eb = M.ece_and_reliability([b[k]["p_model"] for k in keys], [b[k]["outcome"] for k in keys])["ece"]
        g5 = eb <= max(ea + 0.005, 0.05)
        crit = con.execute("""SELECT COUNT(*) FROM drift_alerts WHERE sport=? AND model_version=? AND severity='CRITICAL'
                              AND resolved_at IS NULL""", (sport, chal)).fetchone()[0]
        g6 = crit == 0
        res["gates"] = {"log_loss": g1, "brier": g2, "holm": g3, "clv": g4, "clv_note": g4note, "ece": g5,
                        "no_critical_drift": g6, "delta_ll": _r(bl.get("theta_hat")), "delta_brier": _r(bb.get("theta_hat"))}
        res["promote"] = all([g1, g2, g3, g4, g5, g6])
        res["decision"] = "eligible_pending_manual_promotion" if res["promote"] else "retain_champion"
        out.append(res)
    return out


# ---------------------------------------------------------------------------
# 8. Orchestration
# ---------------------------------------------------------------------------

def _snapshot_payloads(snap: dict) -> tuple[dict, list, list, dict, dict]:
    g = json.loads(snap["game_json"] or "{}")
    lines = json.loads(snap["lines_json"] or "[]")
    ctx = json.loads(snap["context_json"] or "{}")
    proj = json.loads(snap["projection_json"] or "{}")
    alerts = json.loads(snap["alerts_json"] or "[]")
    return g, lines, alerts, proj, ctx


def _upsert_result(con, r: dict) -> None:
    con.execute("""INSERT INTO game_results (sport, event_id, source, source_game_id, status_name, status_detail,
                   result_state, home_score, away_score, end_type, periods, home_reg_score, away_reg_score, start_utc, fetched_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(sport, event_id) DO UPDATE SET source=excluded.source, source_game_id=excluded.source_game_id,
                   status_name=excluded.status_name, status_detail=excluded.status_detail, result_state=excluded.result_state,
                   home_score=excluded.home_score, away_score=excluded.away_score, end_type=excluded.end_type,
                   periods=excluded.periods, home_reg_score=excluded.home_reg_score, away_reg_score=excluded.away_reg_score,
                   start_utc=COALESCE(excluded.start_utc, game_results.start_utc), fetched_at=excluded.fetched_at""",
                (r["sport"], r["event_id"], r["source"], r.get("source_game_id"), r.get("status_name"),
                 r.get("status_detail"), r["result_state"], r.get("home_score"), r.get("away_score"), r.get("end_type"),
                 r.get("periods"), r.get("home_reg_score"), r.get("away_reg_score"), r.get("start_utc"), db.now_iso()))


def record_closing_lines_started(con) -> int:
    """Latest pregame snapshot per canonical book for games whose start_utc has passed."""
    now = datetime.now(timezone.utc)
    n = 0
    for g in con.execute("SELECT sport, event_id, start_utc FROM games").fetchall():
        st = _utc(g["start_utc"])
        if st is None or st > now:
            continue
        if con.execute("SELECT 1 FROM closing_lines WHERE sport=? AND event_id=? LIMIT 1", (g["sport"], g["event_id"])).fetchone():
            continue
        rows = _book_rows_before_start_all(con, g["sport"], g["event_id"], st)
        for b, r in rows.items():
            con.execute("""INSERT OR REPLACE INTO closing_lines (sport, event_id, book, captured_at, spread_home,
                           spread_home_price, spread_away_price, total, over_price, under_price, ml_home, ml_away)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (g["sport"], g["event_id"], b, r["captured_at"], r["spread_home"], r["spread_home_price"],
                         r["spread_away_price"], r["total"], r["over_price"], r["under_price"], r["ml_home"], r["ml_away"]))
            n += 1
    return n


def _book_rows_before_start_all(con, sport, event_id, start) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for r in con.execute("SELECT * FROM market_snapshots WHERE sport=? AND event_id=? ORDER BY captured_at",
                         (sport, event_id)).fetchall():
        cap = _utc(r["captured_at"])
        if cap is None or cap > start:
            continue
        b = canonical_book(r["book"])
        if b == "espn_draftkings":
            b = "draftkings"
        prev = out.get(b)
        if prev is None or cap >= _utc(prev["captured_at"]):
            if prev is not None and prev["book"] != "espn_draftkings" and r["book"] == "espn_draftkings" and cap == _utc(prev["captured_at"]):
                continue
            out[b] = dict(r)
    return out


def run_evaluation(sports: list[str] | None = None, date_to: str | None = None, days: int = 3,
                   store: bool = True, con=None, fetcher=None, use_core: bool = True,
                   now: datetime | None = None) -> dict:
    sports = [s for s in (sports or list(ALL_SPORTS)) if s in ALL_SPORTS]
    now = now or datetime.now(timezone.utc)
    today_et = now.astimezone(ET).date()
    end = date.fromisoformat(date_to) if date_to else today_et - timedelta(days=1)
    days = max(1, int(days or 3))
    start_d = end - timedelta(days=days - 1)
    own = con is None
    con = con or db.connect()
    db.migrate_schema(con)
    run_id = f"eval_{now.strftime('%Y%m%dT%H%M%S')}_{uuid.uuid4().hex[:6]}"
    started = db.now_iso()

    snap_before = con.execute("SELECT COUNT(*), COALESCE(SUM(LENGTH(projection_json)+LENGTH(alerts_json)),0) FROM prediction_snapshots").fetchone()

    # candidate games: stored games whose ET date is in range
    games = []
    for g in con.execute("SELECT * FROM games").fetchall():
        d = et_date(g["start_utc"])
        if g["sport"] in sports and d is not None and start_d <= d <= end:
            games.append(dict(g) | {"_et": d})

    results: dict[tuple[str, str], dict] = {}
    notes: list[str] = []
    fetch_errors: list[str] = []
    by_day: dict[tuple[str, date], list[dict]] = {}
    for g in games:
        by_day.setdefault((g["sport"], g["_et"]), []).append(g)
    # ESPN slates are keyed by US date; also query the UTC date for late games
    cache: dict[tuple[str, date], dict] = {}
    for (sport, d), gs in by_day.items():
        for qd in (d, d + timedelta(days=1)):
            if (sport, qd) not in cache:
                try:
                    cache[(sport, qd)] = fetch_espn_results(sport, qd, fetcher)
                except Exception as e:  # pragma: no cover
                    cache[(sport, qd)] = {}
                    fetch_errors.append(f"{sport} {qd}: {e!r}")
        merged: dict[str, dict] = {}
        for qd in (d, d + timedelta(days=1)):
            merged.update(cache[(sport, qd)])
        if sport in ("nhl", "mlb"):
            for gg in gs:
                r = merged.get(gg["event_id"])
                if r is not None:
                    r["home_name"], r["away_name"] = gg.get("home_name"), gg.get("away_name")
            try:
                notes += apply_crosschecks(sport, merged, d, fetcher)
            except Exception as e:
                fetch_errors.append(f"{sport} crosscheck {d}: {e!r}")
        for gg in gs:
            r = merged.get(gg["event_id"])
            if r is None:
                r = fetch_espn_summary_result(sport, gg["event_id"], fetcher)
            if r is None:
                r = {"sport": sport, "event_id": gg["event_id"], "source": "espn_scoreboard", "result_state": "pending",
                     "status_name": None, "status_detail": "not found on ESPN scoreboard", "start_utc": gg["start_utc"]}
                fetch_errors.append(f"{sport} {gg['event_id']}: result not found")
            if not r.get("start_utc"):
                r["start_utc"] = gg["start_utc"]
            # postponed for > 7 days -> void
            if r["result_state"] == "postponed":
                st = _utc(gg["start_utc"])
                if st and (now - st) > timedelta(days=7):
                    r["result_state"] = "void"
            results[(sport, gg["event_id"])] = r

    if store:
        for r in results.values():
            _upsert_result(con, r)
        try:
            db.update_closing_lines(con)
        except Exception as e:
            fetch_errors.append(f"update_closing_lines: {e!r}")
        record_closing_lines_started(con)
        con.commit()

    counts = {"games_in_range": len(games), "final": 0, "pending": 0, "postponed": 0, "void": 0,
              "graded_games": 0, "graded_snapshots": 0, "final_without_pregame_snapshot": 0,
              "post_start_snapshots_ignored": 0}
    graded_detail = []
    core_cache: dict = {}

    def core_lookup(sport, event_id, book):
        if not use_core:
            return None
        key = (sport, event_id, canonical_book(book))
        if key not in core_cache:
            core_cache[key] = espn_core_close(sport, event_id, book, fetcher)
        return core_cache[key]

    for g in games:
        r = results[(g["sport"], g["event_id"])]
        state = r["result_state"]
        if state == "final":
            counts["final"] += 1
        elif state in ("canceled", "void"):
            counts["void"] += 1
        elif state == "postponed":
            counts["postponed"] += 1
            continue
        elif state == "suspended":
            counts["pending"] += 1
            continue
        else:
            counts["pending"] += 1
            continue
        start_utc = r.get("start_utc") or g["start_utc"]
        snaps = pick_graded_snapshots(con, g["sport"], g["event_id"], start_utc)
        all_snaps = con.execute("SELECT COUNT(*) FROM prediction_snapshots WHERE sport=? AND event_id=?",
                                (g["sport"], g["event_id"])).fetchone()[0]
        if not snaps:
            if state == "final":
                counts["final_without_pregame_snapshot"] += 1
            continue
        counts["post_start_snapshots_ignored"] += max(0, all_snaps - len(snaps))
        game_graded = False
        for snap in snaps:
            gj, lines, alerts, proj, ctx = _snapshot_payloads(snap)
            home_abbr = (gj.get("home") or {}).get("abbr") or g["home_abbr"]
            away_abbr = (gj.get("away") or {}).get("abbr") or g["away_abbr"]
            void = state in ("canceled", "void")
            hs, as_ = r.get("home_score"), r.get("away_score")
            graded_at = db.now_iso()
            # Load exact stored evaluated_markets for this snapshot (V2.5 Priority 6)
            stored_em = [dict(x) for x in con.execute(
                "SELECT * FROM evaluated_markets WHERE snapshot_id=?", (snap["snapshot_id"],)
            ).fetchall()] if _table_exists(con, "evaluated_markets") else []
            em_by_mkt = {em["market"]: em for em in stored_em}
            # forecasts
            for m in MARKETS:
                em_row = em_by_mkt.get(m)
                if em_row is not None:
                    line = em_row.get("reference_line")
                else:
                    line = None if m == "moneyline" else consensus_line_at_snapshot(lines, alerts, m)
                p = forecast_prob(g["sport"], proj, m, line, evaluated_markets=stored_em if stored_em else None)
                if p is None:
                    continue
                side_ref = "over" if m == "total" else home_abbr
                if void:
                    res, outcome = "void", None
                else:
                    res = settle_reference(g["sport"], m, line, hs, as_, home_abbr)
                    outcome = 1 if res == "win" else 0 if res == "loss" else None
                pmc = None
                if not void:
                    cc = closing_consensus_probs(con, g["sport"], g["event_id"], start_utc)
                    if m == "moneyline":
                        pmc = cc["moneyline"]
                    elif m == "spread" and cc["spread_line"] is not None and line is not None and abs(cc["spread_line"] - line) < 1e-9:
                        pmc = cc["spread"]
                    elif m == "total" and cc["total_line"] is not None and line is not None and abs(cc["total_line"] - line) < 1e-9:
                        pmc = cc["total"]
                if store:
                    # Prevent duplicate evaluation records when a newer snapshot exists for (sport, event_id, model_version)
                    existing = con.execute(
                        """SELECT snapshot_id FROM graded_predictions
                           WHERE sport=? AND event_id=? AND model_version=? AND market=? AND side=?""",
                        (g["sport"], g["event_id"], snap["model_version"], m, side_ref),
                    ).fetchone()
                    if existing is None:
                        con.execute(
                            """INSERT OR IGNORE INTO graded_predictions
                               (snapshot_id, sport, event_id, model_version, market, side,
                                line, p_model, p_market_close, outcome, result, graded_at)
                               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (snap["snapshot_id"], g["sport"], g["event_id"], snap["model_version"], m,
                             side_ref, line, p, pmc, outcome, res, graded_at),
                        )
            # bets: grade immutable paper_positions when recorded, else legacy alerts_json
            pos_rows = [dict(x) for x in con.execute(
                "SELECT * FROM paper_positions WHERE snapshot_id=?", (snap["snapshot_id"],)
            ).fetchall()] if _table_exists(con, "paper_positions") else []
            bet_items = []
            if pos_rows:
                for pr in pos_rows:
                    bet_items.append({
                        "market": pr["market"], "side": pr["side"], "book": pr["book"],
                        "line": pr["line"], "price": pr["price"], "tier": pr["tier"],
                        "model_prob": pr["market_informed_prob"] if pr["market_informed_prob"] is not None else pr["win_prob"],
                        "market_prob": pr["market_prob"], "ev": pr["ev"],
                        "stake_fraction": pr["stake_fraction"],
                        "entry_captured_at": pr["created_at"],
                    })
            else:
                for a in alerts:
                    m = a.get("market")
                    bet_items.append({
                        "market": m, "side": a.get("side"), "book": a.get("book"),
                        "line": a.get("market_value") if m in ("spread", "total") else None,
                        "price": a.get("price"), "tier": a.get("tier") or "watch",
                        "model_prob": a.get("model_prob"), "market_prob": a.get("market_prob"),
                        "ev": a.get("ev"), "stake_fraction": a.get("stake_fraction"),
                        "entry_captured_at": snap["captured_at"],
                    })
            seen_bets = set()
            for a in bet_items:
                m = a.get("market")
                side = a.get("side")
                book = canonical_book(a.get("book"))
                if m not in MARKETS or (book, m, side) in seen_bets:
                    continue
                seen_bets.add((book, m, side))
                line = a.get("line")
                price = a.get("price")
                tier = a.get("tier") or "watch"
                res = "void" if void else settle_bet(g["sport"], m, side, line, home_abbr, away_abbr, hs, as_)
                pf = pnl_flat(res, price)
                pk = pnl_kelly(res, price, a.get("stake_fraction"), tier)
                q = find_closing_quote(
                    con, g["sport"], g["event_id"], a.get("book"), start_utc, core_lookup,
                    entry_captured_at=a.get("entry_captured_at"),
                )
                clv = {"clv_points": None, "clv_cents": None, "clv_prob": None, "clv_ev": None}
                cl_side = cp_side = None
                if q.get("clv_source") != "missing":
                    cl_side, cp_side, cp_other = side_close_values(q, m, side, home_abbr)
                    clv = compute_bet_clv(m, side, line, price, cl_side, cp_side, cp_other)
                    if m == "moneyline":
                        cl_side = None
                if store:
                    existing_bet = con.execute(
                        """SELECT snapshot_id FROM graded_bets
                           WHERE sport=? AND event_id=? AND model_version=? AND book=? AND market=? AND side=?""",
                        (g["sport"], g["event_id"], snap["model_version"], book, m, side),
                    ).fetchone()
                    if existing_bet is None:
                        con.execute(
                            """INSERT OR IGNORE INTO graded_bets (snapshot_id, sport, event_id, model_version, book, market, side, tier,
                               line, price, model_prob, market_prob, ev, stake_fraction, result, pnl_flat_units, pnl_kelly_units,
                               close_book, close_line, close_price, close_captured_at, clv_source, clv_points, clv_cents,
                               clv_prob, clv_ev, graded_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (snap["snapshot_id"], g["sport"], g["event_id"], snap["model_version"], book, m, side, tier,
                             line, price, a.get("model_prob"), a.get("market_prob"), a.get("ev"), a.get("stake_fraction"),
                             res, pf, pk, q.get("close_book"), cl_side if m != "moneyline" else None, cp_side,
                             q.get("close_captured_at"), q.get("clv_source", "missing"), clv["clv_points"],
                             clv["clv_cents"], clv["clv_prob"], clv["clv_ev"], graded_at),
                        )
                graded_detail.append({"sport": g["sport"], "event_id": g["event_id"], "snapshot_id": snap["snapshot_id"],
                                      "model_version": snap["model_version"], "market": m, "side": side, "book": book,
                                      "tier": tier, "result": res, "clv_source": q.get("clv_source", "missing")})
            counts["graded_snapshots"] += 1
            game_graded = True
        if game_graded and state == "final":
            counts["graded_games"] += 1
    if store:
        con.commit()

    # rolling metrics over all stored graded rows (or in-memory if not stored: read what is stored)
    preds, bets, games_meta = load_graded(con)
    perf = rolling_metrics(preds, bets, games_meta, sports, end)

    # drift
    baseline = load_baseline()
    drift = {"status": "insufficient", "sports": {}, "raised": []}
    prev_raw = _previous_drift_candidates(con)
    champs = {r["sport"]: r["model_version"] for r in con.execute(
        "SELECT sport, model_version FROM model_registry WHERE role='champion'").fetchall()}
    raw_now: dict[str, list] = {}
    any_eval = False
    for s in sports:
        champ = champs.get(s)
        ss = season_start(s, end)
        p_s = [p for p in preds if p["sport"] == s and p["model_version"] == champ]
        b_s = [b for b in bets if b["sport"] == s and b["model_version"] == champ]
        p30 = _window_filter(p_s, end - timedelta(days=29), end)
        b30 = _window_filter(b_s, end - timedelta(days=29), end)
        pse = _window_filter(p_s, ss, end)
        bse = _window_filter(b_s, ss, end)
        dc = drift_candidates(s, champ or "", p30, b30, pse, bse, baseline)
        dc["champion"] = champ
        raised = apply_persistence(dc["candidates"], prev_raw.get(s, []))
        dc["raised"] = raised
        raw_now[s] = dc["candidates"]
        drift["sports"][s] = dc
        if dc["status"] == "evaluated":
            any_eval = True
        if store:
            for c in raised:
                action = "downgrade_tier" if c["severity"] == "CRITICAL" else "flag_recalibration"
                exists = con.execute("""SELECT id FROM drift_alerts WHERE sport=? AND model_version=? AND rule=?
                                        AND COALESCE(market,'')=COALESCE(?, '') AND resolved_at IS NULL""",
                                     (s, champ, c["rule"], c.get("market"))).fetchone()
                if exists is None:
                    con.execute("""INSERT INTO drift_alerts (run_id, detected_at, sport, model_version, market, window, rule,
                                   value, threshold, n, severity, action) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                                (run_id, db.now_iso(), s, champ, c.get("market"), dc["window"], c["rule"],
                                 _r(c["value"], 5), c["threshold"], c["n"], c["severity"], action))
            # resolve after 2 consecutive clean runs
            if dc["status"] == "evaluated" and not dc["candidates"]:
                prev_clean = _previous_clean(con, s)
                if prev_clean:
                    con.execute("""UPDATE drift_alerts SET resolved_at=? WHERE sport=? AND model_version=? AND resolved_at IS NULL""",
                                (db.now_iso(), s, champ))
        for c in raised:
            drift["raised"].append({"sport": s, **c})
    drift["raw_candidates"] = raw_now
    drift["status"] = ("critical" if any(c["severity"] == "CRITICAL" for c in drift["raised"]) else
                       "warn" if drift["raised"] else "ok" if any_eval else "insufficient")

    cc = []
    for s in sports:
        cc += champion_challenger(con, s, preds, bets)

    clv_sources: dict[str, int] = {}
    for b in bets:
        clv_sources[b.get("clv_source") or "missing"] = clv_sources.get(b.get("clv_source") or "missing", 0) + 1
    pushes = sum(1 for b in bets if b["result"] == "push")
    voids = sum(1 for b in bets if b["result"] == "void")
    summary = {
        "run_id": run_id, "date_from": start_d.isoformat(), "date_to": end.isoformat(), "sports": sports,
        "stored": store, "counts": counts,
        "results": [{"sport": k[0], "event_id": k[1], "state": v["result_state"], "status": v.get("status_name"),
                     "detail": v.get("status_detail"), "away_score": v.get("away_score"), "home_score": v.get("home_score"),
                     "end_type": v.get("end_type"), "source": v.get("source")} for k, v in sorted(results.items())],
        "graded_bets_this_run": graded_detail,
        "totals_stored": {"graded_predictions": len(preds), "graded_bets": len(bets),
                          "bet_pushes": pushes, "bet_voids": voids, "clv_sources": clv_sources},
        "performance": perf, "drift": drift, "champion_challenger": cc,
        "crosscheck_notes": notes, "fetch_errors": fetch_errors,
        "paper_tracking": True,
    }
    snap_after = con.execute("SELECT COUNT(*), COALESCE(SUM(LENGTH(projection_json)+LENGTH(alerts_json)),0) FROM prediction_snapshots").fetchone()
    summary["prediction_snapshots_unchanged"] = tuple(snap_before) == tuple(snap_after)
    if store:
        con.execute("""INSERT INTO evaluation_runs (run_id, started_at, finished_at, sports, date_from, date_to, n_final,
                       n_graded, n_pending, n_void, summary_json) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (run_id, started, db.now_iso(), ",".join(sports), start_d.isoformat(), end.isoformat(),
                     counts["final"], counts["graded_games"], counts["pending"] + counts["postponed"], counts["void"],
                     json.dumps(summary, default=str)))
        con.commit()
    if own:
        con.close()
    return summary


def load_graded(con) -> tuple[list[dict], list[dict], dict]:
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    if "graded_predictions" not in tables:
        return [], [], {}
    starts = {}
    for r in con.execute("SELECT sport, event_id, start_utc FROM games").fetchall():
        starts[(r["sport"], r["event_id"])] = r["start_utc"]
    for r in con.execute("SELECT sport, event_id, start_utc, home_score, away_score, result_state FROM game_results").fetchall():
        if r["start_utc"]:
            starts[(r["sport"], r["event_id"])] = r["start_utc"]
    results = {(r["sport"], r["event_id"]): dict(r) for r in con.execute("SELECT * FROM game_results").fetchall()}
    snap_proj = {}
    for r in con.execute("SELECT snapshot_id, projection_json FROM prediction_snapshots").fetchall():
        try:
            snap_proj[r["snapshot_id"]] = json.loads(r["projection_json"])
        except Exception:
            pass
    preds = []
    games_meta = {}
    for r in con.execute("SELECT * FROM graded_predictions").fetchall():
        d = dict(r)
        d["start_utc"] = starts.get((d["sport"], d["event_id"]))
        preds.append(d)
        gr = results.get((d["sport"], d["event_id"]))
        pj = snap_proj.get(d["snapshot_id"], {})
        if gr and gr.get("result_state") == "final" and gr.get("home_score") is not None:
            games_meta[d["snapshot_id"]] = {
                "proj_margin_home": pj.get("proj_margin_home"), "proj_total": pj.get("proj_total"),
                "actual_margin": gr["home_score"] - gr["away_score"], "actual_total": gr["home_score"] + gr["away_score"]}
    bets = []
    for r in con.execute("SELECT * FROM graded_bets").fetchall():
        d = dict(r)
        d["start_utc"] = starts.get((d["sport"], d["event_id"]))
        bets.append(d)
    return preds, bets, games_meta


def _previous_drift_candidates(con) -> dict[str, list]:
    row = con.execute("SELECT summary_json FROM evaluation_runs ORDER BY started_at DESC, rowid DESC LIMIT 1").fetchone()
    if not row:
        return {}
    try:
        return (json.loads(row[0]).get("drift") or {}).get("raw_candidates") or {}
    except Exception:
        return {}


def _previous_clean(con, sport: str) -> bool:
    row = con.execute("SELECT summary_json FROM evaluation_runs ORDER BY started_at DESC, rowid DESC LIMIT 1").fetchone()
    if not row:
        return False
    try:
        dc = ((json.loads(row[0]).get("drift") or {}).get("sports") or {}).get(sport) or {}
        return dc.get("status") == "evaluated" and not dc.get("candidates")
    except Exception:
        return False


def active_downgrades(con) -> dict[str, dict]:
    """Sports with an unresolved CRITICAL drift alert -> displayed tiers drop one level."""
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    if "drift_alerts" not in tables:
        return {}
    out = {}
    for r in con.execute("""SELECT sport, rule, severity, action, value, n FROM drift_alerts
                            WHERE resolved_at IS NULL AND severity='CRITICAL' AND action='downgrade_tier'""").fetchall():
        out[r["sport"]] = dict(r)
    return out


def format_summary(s: dict) -> str:
    c = s["counts"]
    lines = [f"Evaluation {s['run_id']}  ET dates {s['date_from']} .. {s['date_to']}  sports={','.join(s['sports'])}"
             + ("" if s["stored"] else "  (--no-store: nothing written)")]
    lines.append(f"games in range: {c['games_in_range']} | final: {c['final']} | pending: {c['pending']} | "
                 f"postponed: {c['postponed']} | void/canceled: {c['void']}")
    lines.append(f"graded games: {c['graded_games']} (snapshots graded: {c['graded_snapshots']}; "
                 f"final games without a pregame snapshot: {c['final_without_pregame_snapshot']})")
    for r in s["results"]:
        sc = f"{r['away_score']}-{r['home_score']}" if r["home_score"] is not None else "-"
        lines.append(f"  {r['sport']} {r['event_id']}: {r['state']} ({r['status'] or '?'} / {r['detail'] or '?'}) score away-home {sc}")
    t = s["totals_stored"]
    lines.append(f"stored graded_predictions: {t['graded_predictions']} | graded_bets: {t['graded_bets']} | "
                 f"bet pushes: {t['bet_pushes']} | bet voids: {t['bet_voids']} | CLV sources: {t['clv_sources'] or '{}'}")
    lines.append(f"drift status: {s['drift']['status']} | raised alerts: {len(s['drift']['raised'])}")
    if s["crosscheck_notes"]:
        lines.append("cross-check notes: " + "; ".join(s["crosscheck_notes"]))
    if s["fetch_errors"]:
        lines.append("fetch notes: " + "; ".join(s["fetch_errors"]))
    lines.append(f"prediction_snapshots unchanged: {s['prediction_snapshots_unchanged']}")
    return "\n".join(lines)
