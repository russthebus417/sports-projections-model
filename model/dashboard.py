"""V2.4 mobile-friendly dashboard: dashboard.json (contract) + single-file dashboard.html.

python3 run.py dashboard [--date YYYY-MM-DD] [--sports nfl,nba,nhl,mlb] [--days N] [--out output/dashboard] [--json]

Reads the DB only (never fetches odds). Zero external CDNs, fonts or libraries.
"""
from __future__ import annotations

import html
import json
import statistics
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import config
import how
from models.distributions import load_quant_defaults
from data.books import canonical_book, display_book
from data.quality import parse_iso_utc, quote_age_minutes
from data.types import MarketLine
from markets import consensus as C
from markets.odds import devig_with_crosscheck
from models import distributions as D
from storage import db
import evaluate as E

ET = ZoneInfo(config.LOCAL_TZ)
ROOT = Path(__file__).resolve().parent
ALL_SPORTS = ("nfl", "nba", "nhl", "mlb")
TIER_RANK = {"none": 0, "watch": 1, "actionable": 2, "strong": 3, "suspect": -1}
SIZE_BUDGET = 150 * 1024


def _et(x) -> datetime | None:
    dt = parse_iso_utc(x)
    return dt.astimezone(ET) if dt else None


def _fmt_start(x) -> str:
    d = _et(x)
    return d.strftime("%a %b %d %I:%M %p ET") if d else ""


def _tables(con) -> set[str]:
    return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}


def _lines_from_json(lines: list[dict]) -> list[MarketLine]:
    out = []
    fields = set(MarketLine.__dataclass_fields__.keys())
    for ln in lines or []:
        kw = {k: v for k, v in ln.items() if k in fields}
        kw.setdefault("book", "unknown")
        if kw.get("captured_utc") is None:
            kw["captured_utc"] = ""
        try:
            out.append(MarketLine(**kw))
        except TypeError:
            continue
    return C.canonical_lines(out)


def _latest_snapshot(con, sport, event_id, start_utc, prefer: str | None):
    rows = con.execute("SELECT * FROM prediction_snapshots WHERE sport=? AND event_id=? ORDER BY captured_at",
                       (sport, event_id)).fetchall()
    start = parse_iso_utc(start_utc)
    pre = [dict(r) for r in rows if start is None or (parse_iso_utc(r["captured_at"]) or start) < start]
    # Do not present a post-start capture as a pregame prediction.
    pool = pre
    if not pool:
        return None
    pref = [r for r in pool if r["model_version"] == prefer]
    pool = pref or pool
    return max(pool, key=lambda r: parse_iso_utc(r["captured_at"]))


def _quantiles_from_pmf(pmf: dict) -> dict:
    items = sorted(pmf.items())
    total = sum(p for _, p in items) or 1.0
    def q(level):
        c = 0.0
        for k, p in items:
            c += p / total
            if c >= level - 1e-12:
                return float(k)
        return float(items[-1][0])
    return {"q05": q(0.05), "q25": q(0.25), "q50": q(0.50), "q75": q(0.75), "q95": q(0.95)}


def _uncertainty(sport: str, proj: dict) -> dict:
    u = proj.get("uncertainty")
    if isinstance(u, dict) and isinstance(u.get("margin_home"), dict) and isinstance(u.get("total"), dict):
        def pick(d):
            return {k: d.get(k, d.get("p" + k[1:])) for k in ("q05", "q25", "q50", "q75", "q95")}
        ci = u.get("home_win_prob_ci80")
        return {"source": u.get("source") or "v2_3_simulation", "margin_home": pick(u["margin_home"]),
                "total": pick(u["total"]), "home_win_prob_ci80": list(ci) if ci else None}
    if proj.get("proj_margin_home") is None or proj.get("proj_total") is None:
        return {"source": "sigma_prior", "margin_home": {k: None for k in ("q05", "q25", "q50", "q75", "q95")},
                "total": {k: None for k in ("q05", "q25", "q50", "q75", "q95")}, "home_win_prob_ci80": None}
    pm = D.game_pmfs(sport, float(proj["proj_margin_home"]), float(proj["proj_total"]),
                     proj_home_score=proj.get("proj_home_score"), proj_away_score=proj.get("proj_away_score"),
                     sigma_margin_mult=float(proj.get("sigma_margin_mult") or 1.0),
                     sigma_total_mult=float(proj.get("sigma_total_mult") or 1.0))
    return {"source": "sigma_prior", "margin_home": _quantiles_from_pmf(pm["margin_pmf"]),
            "total": _quantiles_from_pmf(pm["total_pmf"]), "home_win_prob_ci80": None}


def _scenarios(proj: dict) -> list[dict]:
    out = []
    for s in proj.get("scenarios") or []:
        if not isinstance(s, dict):
            continue
        plays = s.get("plays") or s.get("star_plays") or {}
        outp = s.get("out") or s.get("star_out") or {}
        def trio(d):
            return {"proj_margin_home": d.get("proj_margin_home"), "proj_total": d.get("proj_total"),
                    "home_win_prob": d.get("home_win_prob"), "best_edge": d.get("best_edge")}
        out.append({"player": s.get("player"), "team": s.get("team"), "status": s.get("status"),
                    "plays": trio(plays), "out": trio(outp), "p_out": s.get("p_out")})
    return out


def _model_probs(sport, proj, market, line):
    try:
        p = E.forecast_prob(sport, proj, market, line)
    except Exception:
        p = None
    return p


def _best_quotes(lines: list[MarketLine], market: str, side_a: str, side_b: str, home: str, away: str,
                 ref: datetime, max_age: float) -> list[dict]:
    best = {}
    for ln in lines:
        age, _ = quote_age_minutes(ln.last_update, ln.captured_utc or None, ref)
        for side in (side_a, side_b):
            if market == "moneyline":
                price = ln.ml_home if side == home else ln.ml_away
                line = None
            elif market == "spread":
                if ln.spread_home is None:
                    continue
                line = ln.spread_home if side == home else -ln.spread_home
                price = ln.spread_home_price if side == home else ln.spread_away_price
            else:
                line = ln.total
                price = ln.over_price if side == "over" else ln.under_price
            if price is None:
                continue
            key = (line, price)
            cur = best.get(side)
            def better(a, b):
                # higher line is better for spread/total side; then better price
                if b is None:
                    return True
                if market != "moneyline" and a[0] is not None and b[0] is not None and a[0] != b[0]:
                    return a[0] > b[0]
                return D_dec(a[1]) > D_dec(b[1])
            if better(key, cur["key"] if cur else None):
                best[side] = {"key": key, "side": side, "book": ln.book, "book_display": display_book(ln.book),
                              "line": line, "price": int(price), "ev": None, "edge": None,
                              "quote_age_min": round(age, 1), "stale": age > max_age}
    return [{k: v for k, v in q.items() if k != "key"} for q in best.values()]


def _book_quotes(lines: list[MarketLine], market: str, home: str, ref: datetime, max_age: float) -> list[dict]:
    """Every book's two-sided quote for one market, for line shopping. a=away/over, b=home/under."""
    out = []
    for ln in lines:
        if market == "moneyline":
            la = lb = None
            pa, pb = ln.ml_away, ln.ml_home
        elif market == "spread":
            if ln.spread_home is None:
                continue
            la, lb = -ln.spread_home, ln.spread_home
            pa, pb = ln.spread_away_price, ln.spread_home_price
        else:
            if ln.total is None:
                continue
            la = lb = ln.total
            pa, pb = ln.over_price, ln.under_price
        if pa is None and pb is None:
            continue
        age, _ = quote_age_minutes(ln.last_update, ln.captured_utc or None, ref)
        out.append({"book": display_book(ln.book),
                    "captured_at": ln.captured_utc, "updated_at": (ln.market_timestamps or {}).get(market) if ln.market_timestamps else ln.last_update,
                    "a": {"line": la, "price": int(pa) if pa is not None else None},
                    "b": {"line": lb, "price": int(pb) if pb is not None else None},
                    "stale": age > max_age})
    return sorted(out, key=lambda q: q["book"])


def D_dec(price):
    try:
        return (1 + price / 100.0) if price > 0 else (1 + 100.0 / abs(price))
    except Exception:
        return 0.0


def _alert_row(a: dict, downgrade: bool, lines_by_book: dict, ref: datetime, max_age: float) -> dict:
    tier = a.get("tier") or "watch"
    disp = E.TIER_DOWN.get(tier, tier) if downgrade and tier != "suspect" else tier
    ln = lines_by_book.get(canonical_book(a.get("book")))
    age = None
    if ln is not None:
        age = round(quote_age_minutes(ln.last_update, ln.captured_utc or None, ref)[0], 1)
    flags = []
    if a.get("nfl_key_cross"):
        flags.append("KEY_3/7")
    if a.get("low_consensus_quality"):
        flags.append("LOW_CONSENSUS")
    if a.get("method_sensitive"):
        flags.append("DEVIG_SENS")
    if age is not None and age > max_age:
        flags.append("STALE")
    def q(x):
        b = canonical_book(x.get("book"))
        return {"side": a.get("side"), "book": b, "book_display": display_book(b), "line": x.get("line"),
                "price": x.get("price"), "ev": x.get("ev"), "edge": None, "quote_age_min": None, "stale": False}
    market = a.get("market")
    return {
        "market": market, "side": a.get("side"), "tier": tier, "tier_displayed": disp,
        "book": canonical_book(a.get("book")), "book_display": display_book(canonical_book(a.get("book"))),
        "line": a.get("market_value") if market in ("spread", "total") else None, "price": a.get("price"),
        "quote_age_min": age, "captured_utc": ln.captured_utc if ln is not None else None,
        "timestamp_source": ln.timestamp_source if ln is not None else None,
        "raw_model_prob": a.get("raw_model_prob"), "model_prob": a.get("model_prob"), "market_prob": a.get("market_prob"),
        "consensus_fair_value": a.get("consensus_fair_value"), "ev": a.get("ev"),
        "conservative_ev": a.get("ev_conservative") if a.get("ev_conservative") is not None else a.get("conservative_ev"),
        "var_p_est": a.get("var_p_est"),
        "fair_american": a.get("fair_american"),
        "prob_edge": a.get("prob_edge") or 0.0, "p_push": a.get("p_push") or 0.0,
        "stake_fraction": a.get("stake_fraction") or 0.0,
        "model_agreement": a.get("agreement_score"),
        "data_quality_score": a.get("data_quality_score"),
        "flags": flags,
        "runners_up": [q(x) for x in (a.get("runners_up") or [])][:3],
        "all_quotes": [q(x) for x in (a.get("all_quotes") or [])],
        "reason": a.get("reason") or "", "quarantine_reason": a.get("quarantine_reason"),
        "stake_hold_reason": a.get("stake_hold_reason"),
        "historical_comparable": None,
        "uncertainty_kelly_stake": a.get("uncertainty_kelly_stake"),
    }


def _live_player_inputs(sport, adj, home, away):
    """Only inputs from the production component, not speculative point estimates."""
    if sport == "nhl" and adj.get("goalies"):
        return {"kind": "goalies", "teams": adj["goalies"]}
    if sport == "mlb" and adj.get("pitching"):
        return {"kind": "pitchers", "teams": adj["pitching"]}
    if sport not in ("nfl", "nba"):
        return None
    teams = {}
    for side, tm in (("home", home), ("away", away)):
        rows = adj.get(f"{side}_injury_details") or []
        q = ((adj.get("internal_weight_research") or {}).get("qb_inputs") or {}).get(tm)
        inputs = []
        for r in rows:
            if not r.get("player"):
                continue
            # QB effects are handled jointly in the updated NFL rating, not summed per injury.
            pts = r.get("applied_pts")
            separate = not (sport == "nfl" and q and r.get("position") == "QB")
            inputs.append({"player": r["player"], "position": r.get("position"), "status": r.get("status"),
                           "source": r.get("source") or ("Position and snap-use estimate" if sport == "nfl" else None),
                           "component_points": pts if separate and isinstance(pts, (int, float)) and pts > 0 else None})
        if inputs or q:
            teams[tm] = {"players": inputs, "qb": q}
    return {"kind": "availability", "teams": teams} if teams else None


def _injury_report(ctx: dict) -> list[dict] | None:
    """Publish the actual injury entries from the projection snapshot, not inferred statuses.

    None means the snapshot did not contain a report; an empty list is not a
    confirmation that everyone is available.
    """
    injuries = (ctx or {}).get("injuries")
    if not isinstance(injuries, dict):
        return None
    rows = []
    for team, items in injuries.items():
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict) or not item.get("player"):
                continue
            row = {"team": str(team), "player": str(item["player"])}
            for key in ("status", "position", "detail", "date", "source", "report_timestamp", "source_url"):
                if isinstance(item.get(key), (str, int, float)):
                    row[key] = str(item[key])
            rows.append(row)
    return rows


def _chips(sport, ctx, lines, proj) -> list[dict]:
    chips = []
    inj = (ctx or {}).get("injuries") or {}
    for team, items in inj.items():
        for it in items or []:
            st = (it.get("status") or "")
            if st.lower() in ("questionable", "doubtful", "day-to-day", "game time decision", "gtd"):
                chips.append({"kind": "injury", "text": f"{team} {it.get('player')} ({st})", "tone": "warn"})
    n_out = sum(1 for items in inj.values() for it in (items or []) if (it.get("status") or "").lower() in ("out", "injured reserve", "ir"))
    if n_out:
        chips.append({"kind": "injury", "text": f"{n_out} listed Out/IR", "tone": "neutral"})
    w = (ctx or {}).get("weather")
    if isinstance(w, dict) and w:
        parts = []
        if w.get("temperature_f") is not None or w.get("temp_f") is not None:
            parts.append(f"{w.get('temperature_f', w.get('temp_f'))}F")
        wind = w.get("wind_mph", w.get("wind_speed_mph"))
        if wind is not None:
            parts.append(f"wind {wind} mph")
        if parts:
            chips.append({"kind": "weather", "text": " ".join(parts), "tone": "warn" if (wind or 0) >= 15 else "neutral"})
    extra = (ctx or {}).get("extra") or {}
    if sport == "mlb":
        for k, lab in (("away_pitcher_name", "SP"), ("home_pitcher_name", "SP")):
            if extra.get(k):
                chips.append({"kind": "pitcher", "text": f"{lab} {extra[k]}", "tone": "neutral"})
    if sport == "nhl":
        for k, v in extra.items():
            if "goalie" in k.lower() and isinstance(v, str) and v:
                chips.append({"kind": "goalie", "text": f"{k.replace('_', ' ')}: {v}", "tone": "neutral"})
    adj = proj.get("adjustments") or {}
    rest = adj.get("rest")
    if isinstance(rest, dict):
        for team, rv in rest.items():
            if isinstance(rv, dict) and rv.get("b2b"):
                chips.append({"kind": "rest", "text": f"{team} back-to-back", "tone": "warn"})
    sp = [ln.get("spread_home") for ln in lines if ln.get("spread_home") is not None]
    so = [ln.get("open_spread_home") for ln in lines if ln.get("open_spread_home") is not None]
    if sp and so:
        mv = statistics.median(sp) - statistics.median(so)
        if abs(mv) >= 0.5:
            chips.append({"kind": "line_move", "text": f"spread moved {mv:+g} from open", "tone": "neutral"})
    tt = [ln.get("total") for ln in lines if ln.get("total") is not None]
    to = [ln.get("open_total") for ln in lines if ln.get("open_total") is not None]
    if tt and to:
        mv = statistics.median(tt) - statistics.median(to)
        if abs(mv) >= 0.5:
            chips.append({"kind": "line_move", "text": f"total moved {mv:+g} from open", "tone": "neutral"})
    return chips[:12]


def build_card(con, g: dict, snap: dict | None, downgrade: bool, results: dict) -> dict:
    sport = g["sport"]
    home, away = g["home_abbr"], g["away_abbr"]
    card = {
        "sport": sport, "event_id": g["event_id"], "snapshot_id": None, "model_version": None,
        "away": {"abbr": away, "name": g.get("away_name") or away, "record": None},
        "home": {"abbr": home, "name": g.get("home_name") or home, "record": None},
        "start_time_et": _fmt_start(g["start_utc"]), "start_utc": g["start_utc"],
        "status": g.get("status") or "", "result": None,
        "data_quality_badge": "missing_odds", "top_tier": "none",
        "markets": [], "alerts": [], "suspects": [],
        "uncertainty": _uncertainty(sport, {}), "scenarios": [], "context_chips": [], "drivers": [], "injury_report": None,
        "movement": {"spread_open": None, "spread_now": None, "total_open": None, "total_now": None},
    }
    res = results.get((sport, g["event_id"]))
    if res:
        card["status"] = res.get("status_name") or card["status"]
        if res.get("result_state") == "final":
            card["result"] = {"home_score": res["home_score"], "away_score": res["away_score"],
                              "end_type": res.get("end_type")}
    if snap is None:
        return card
    gj = json.loads(snap["game_json"] or "{}")
    lines_raw = json.loads(snap["lines_json"] or "[]")
    ctx = json.loads(snap["context_json"] or "{}")
    proj = json.loads(snap["projection_json"] or "{}")
    alerts = json.loads(snap["alerts_json"] or "[]")
    dq = json.loads(snap["data_quality_json"] or "{}")
    home = (gj.get("home") or {}).get("abbr") or home
    away = (gj.get("away") or {}).get("abbr") or away
    card["away"].update({"abbr": away, "record": (gj.get("away") or {}).get("record")})
    card["home"].update({"abbr": home, "record": (gj.get("home") or {}).get("record")})
    if gj.get("odds_check"):
        card["odds_check"] = gj["odds_check"]
    card["snapshot_id"] = snap["snapshot_id"]
    card["snapshot_captured_at"] = snap["captured_at"]
    card["model_version"] = snap["model_version"]
    if sport == "nba":
        card["pre_sim_win_prob"] = ((proj.get("adjustments") or {}).get("pre_sim_projection") or {}).get("home_win_prob")
    lines = _lines_from_json(lines_raw)
    ref = parse_iso_utc(snap["captured_at"]) or datetime.now(timezone.utc)
    start = parse_iso_utc(g["start_utc"])
    _, max_age = C._staleness_params(ref, start)
    lines_by_book = {ln.book: ln for ln in lines}
    if not lines:
        card["data_quality_badge"] = "missing_odds"
    elif dq.get("stale_feeds"):
        card["data_quality_badge"] = "stale"
    elif dq.get("degraded"):
        card["data_quality_badge"] = "degraded"
    else:
        card["data_quality_badge"] = "good"
    w = ((load_quant_defaults().get("weighting") or {}).get("market_anchor") or {}).get("model_weight_w", {}).get(str(card["sport"]).upper(), {})
    card["model_weight"] = {m: w.get(m, 0) for m in ("moneyline", "spread", "total")}
    card["data_quality_reasons"] = [str(r) for r in (dq.get("degraded_reasons") or [])][:8]

    cons = {}
    kept_by_market: dict = {}
    if lines:
        try:
            kept_by_market, _ = C.screen_lines(lines, sport, now_utc=ref, game_start_utc=start)
        except Exception:
            kept_by_market = {}
        try:
            cons, _ = C.build_consensus(lines, sport, proj_margin_home=proj.get("proj_margin_home"),
                                        proj_total=proj.get("proj_total"), now_utc=ref, game_start_utc=start)
        except Exception:
            cons = {}
    # A puck/run line is not an expected score margin. In low-scoring
    # sports the standard market inversion uses Russdex's other score
    # parameter as an anchor; for grading only, use book-only anchors and
    # take the actual final-score PMF mean (including OT/extra innings).
    if sport in ("nhl","mlb") and kept_by_market and start and ref < start and not card.get("result"):
        try:
            book_totals = [x.total for x in kept_by_market.get("total",[]) if x.total is not None]
            book_spreads = [x.spread_home for x in kept_by_market.get("spread",[]) if x.spread_home is not None]
            if len(book_totals)>=2 and len(book_spreads)>=2:
                ta, ma = statistics.median(book_totals), -statistics.median(book_spreads)
                book_cons,_ = C.build_consensus(lines,sport,proj_margin_home=ma,proj_total=ta,now_utc=ref,game_start_utc=start)
                for m, fn, anchor in (("spread",C.market_margin_pmf,ta),("total",C.market_total_pmf,ma)):
                    c=book_cons[m]
                    if c.fair_value is not None and c.n_books>=2:
                        pmf=fn(sport,c.fair_value,anchor)
                        card.setdefault("score_benchmark",{})[m]={"fair_value":round(sum(k*v for k,v in pmf.items()),4),"n_books":c.n_books}
        except Exception as exc:
            print(f"Score benchmark unavailable: {type(exc).__name__}")
    stored_em = ((proj.get("simulation") or {}).get("evaluated_markets")) or []
    em_by_mkt = {em["market"]: em for em in stored_em if isinstance(em, dict) and em.get("market")}
    pm = None
    if proj.get("proj_margin_home") is not None and proj.get("proj_total") is not None:
        pm = D.game_pmfs(sport, float(proj["proj_margin_home"]), float(proj["proj_total"]),
                         proj_home_score=proj.get("proj_home_score"), proj_away_score=proj.get("proj_away_score"),
                         sigma_margin_mult=float(proj.get("sigma_margin_mult") or 1.0),
                         sigma_total_mult=float(proj.get("sigma_total_mult") or 1.0))
    for m in ("moneyline", "spread", "total"):
        a_side, b_side = (away, home) if m != "total" else ("away", "home")
        labels = {"a": away, "b": home} if m != "total" else {"a": "over", "b": "under"}
        if m == "moneyline":
            line = None
            p_home = proj.get("home_win_prob")
            cons_line = None
            fair_home = cons["moneyline"].fair_value if "moneyline" in cons else None
        elif m == "spread":
            vals = [ln.spread_home for ln in lines if ln.spread_home is not None]
            line = statistics.median(vals) if vals else None
            cons_line = line
            p_home = None
            em_sp = em_by_mkt.get("spread")
            if em_sp and em_sp.get("market_independent_prob") is not None and (line is None or em_sp.get("reference_line") is None or abs(float(em_sp["reference_line"]) - float(line)) < 1e-6):
                p_home = float(em_sp["market_independent_prob"])
            elif pm is not None and line is not None:
                w, p, l = D.settle_spread(pm["margin_pmf"], float(line))
                p_home = D.conditional_win_prob(w, l)
            fair_home = None
            if line is not None and "spread" in cons and cons["spread"].fair_value is not None:
                try:
                    w, p, l = D.settle_spread(C.market_margin_pmf(sport, -float(cons["spread"].fair_value) if False else float(cons["spread"].fair_value), proj.get("proj_total") or 44.0), float(line))
                    fair_home = D.conditional_win_prob(w, l)
                except Exception:
                    fair_home = None
        else:
            vals = [ln.total for ln in lines if ln.total is not None]
            line = statistics.median(vals) if vals else None
            cons_line = line
            p_home = None
            em_tot = em_by_mkt.get("total")
            if em_tot and em_tot.get("market_independent_prob") is not None and (line is None or em_tot.get("reference_line") is None or abs(float(em_tot["reference_line"]) - float(line)) < 1e-6):
                p_home = float(em_tot["market_independent_prob"])
            elif pm is not None and line is not None:
                o, p, u = D.settle_total(pm["total_pmf"], float(line))
                p_home = D.conditional_win_prob(o, u)
            fair_home = None
            if line is not None and "total" in cons and cons["total"].fair_value is not None:
                try:
                    o, p, u = D.settle_total(C.market_total_pmf(sport, float(cons["total"].fair_value), proj.get("proj_margin_home") or 0.0), float(line))
                    fair_home = D.conditional_win_prob(o, u)
                except Exception:
                    fair_home = None
        informed = None
        for a in alerts:
            if a.get("market") == m and a.get("market_informed_prob") is not None:
                pi = float(a["market_informed_prob"])
                side = a.get("side")
                ref_side = "over" if m == "total" else home
                pi_ref = pi if side == ref_side else 1.0 - pi
                informed = {"line": line, "prob_a": round(1 - pi_ref, 4), "prob_b": round(pi_ref, 4)}
                break
        c = cons.get(m)
        model_line = (-float(proj["proj_margin_home"]) if m == "spread" and proj.get("proj_margin_home") is not None
                      else proj.get("proj_total") if m == "total" else None)
        card["markets"].append({
            "market": m, "side_labels": labels,
            "model": {"line": round(model_line, 2) if model_line is not None else None,
                      "prob_a": round(1 - p_home, 4) if p_home is not None else None,
                      "prob_b": round(p_home, 4) if p_home is not None else None,
                      "proj_value": proj.get("home_win_prob") if m == "moneyline" else
                      (proj.get("proj_margin_home") if m == "spread" else proj.get("proj_total"))},
            "market_informed": informed,
            "consensus": {"line": cons_line, "fair_prob_a": round(1 - fair_home, 4) if fair_home is not None else None,
                          "fair_prob_b": round(fair_home, 4) if fair_home is not None else None,
                          "fair_value": round(c.fair_value, 3) if c is not None and c.fair_value is not None else None,
                          "n_books": c.n_books if c is not None else 0,
                          "books": [display_book(b) for b in (c.books if c is not None else [])]},
            "best": _best_quotes(kept_by_market.get(m, lines) if kept_by_market else lines, m,
                                 labels["a"], labels["b"], home, away, ref, max_age),
            "books": _book_quotes(kept_by_market.get(m, lines) if kept_by_market else lines, m, home, ref, max_age),
        })
    rows = [_alert_row(a, downgrade, lines_by_book, ref, max_age) for a in alerts]
    card["alerts"] = [r for r in rows if r["tier"] != "suspect"]
    card["suspects"] = [r for r in rows if r["tier"] == "suspect"]
    active = [r["tier_displayed"] for r in card["alerts"] if r["tier_displayed"] != "none"]
    card["top_tier"] = max(active, key=lambda t: TIER_RANK.get(t, 0)) if active else ("suspect" if card["suspects"] else "none")
    card["uncertainty"] = _uncertainty(sport, proj)
    card["scenarios"] = _scenarios(proj)
    card["injury_report"] = _injury_report(ctx)
    if sport == "nba" and config.standalone_predictions():
        card["nba_official_availability"] = (ctx.get("extra") or {}).get("nba_official_availability") or {}
    candidate = (ctx.get("extra") or {}).get("opponent_score_research")
    if candidate:
        card["opponent_score_research"] = candidate
    # Read-only context for the separate line movement insights step.
    line_ctx = {}
    if isinstance(ctx.get("weather"), dict) and ctx.get("weather"):
        line_ctx["weather"] = {k: ctx["weather"].get(k) for k in (
            "indoor", "roof", "wind_speed_10m", "wind_mph", "precipitation_probability", "precipitation_4h", "temperature_2m", "temperature_f"
        ) if k in ctx["weather"]}
    if sport == "mlb":
        extra = ctx.get("extra") or {}
        line_ctx["starters"] = {
            tm: {"role": "pitcher", "name": extra.get(f"{side}_pitcher_name"),
                 "status": "probable" if extra.get(f"{side}_pitcher_name") else "unannounced"}
            for side, tm in (("home", home), ("away", away))
        }
    if line_ctx:
        card["line_context"] = line_ctx
    card["context_chips"] = _chips(sport, ctx, lines_raw, proj)
    card["drivers"] = [str(n) for n in (proj.get("notes") or [])][:8]
    if ((ctx or {}).get("extra") or {}).get("nba_lineups"): card["lineups"] = ctx["extra"]["nba_lineups"]
    adj = proj.get("adjustments") or {}
    live_inputs = _live_player_inputs(sport, adj, home, away)
    if live_inputs:
        card["player_inputs"] = live_inputs
        if sport == "nhl":
            card.setdefault("line_context", {})["starters"] = {
                t: {"role": "goalie", "name": v["name"] if v["name"] != "league_avg" else None,
                    "status": v["status"], "source": v.get("source"), "source_url": v.get("source_url"),
                    "reported_at": v.get("reported_at")}
                for t, v in live_inputs["teams"].items()}
        elif sport == "mlb":
            for v in (card.get("line_context") or {}).get("starters", {}).values():
                v["source"] = "MLB Stats API probable pitcher"
    if adj.get("model_A") and adj.get("model_B_elo") and adj.get("ensemble"):
        ensemble = adj["ensemble"]
        card["ensemble_inputs"] = {k: adj.get(k) for k in ("model_A", "model_B_elo", "mlb_park_research", "internal_weight_research")}
        card["ensemble_inputs"]["ensemble"] = {
            **{k: {p: (ensemble.get(k) or {}).get(p) for p in ("weights", "temperature", "mode")} for k in ("ml", "total")},
            "fallback_weights_used": ensemble.get("fallback_weights_used", False),
        }
    if adj.get("live_pilot"):
        card["live_pilot"] = adj["live_pilot"]
    if adj.get("past_lines"):
        card["past_lines"] = adj["past_lines"]
    if adj.get("matchup"):
        card["matchup"] = adj["matchup"]
    if (adj.get("how_final") or adj.get("how")) and isinstance(proj.get("proj_margin_home"), (int, float)):
        try:      # an explanation must never cost us the card
            mine = adj.get("how_final")
            if not mine:      # too few games for Elo, so our own model stands alone
                mine = how.finish(adj["how"]["pieces"], proj["proj_margin_home"], adj["how"].get("notes")); t = adj["how"].get("total")
                if t: mine["total"] = how.finish_total(t["start"], t["pieces"], proj["proj_total"])
            card["how"] = how.settle(mine, proj["proj_margin_home"], proj.get("proj_total"))
        except Exception as e:
            print(f"WARNING: no breakdown: {e!r}")
    if sport == "nfl":
        card["football_inputs"] = (proj.get("adjustments") or {}).get("football_research")
        card["football_venue"] = {"name": gj.get("venue_name"), "indoor": gj.get("venue_indoor"), "neutral": gj.get("neutral_site")}

    if sport == "nba":
        card["nba_inputs"] = (proj.get("adjustments") or {}).get("nba_research")
    if sport in ("nhl", "mlb"):
        card["ice_diamond_inputs"] = (proj.get("adjustments") or {}).get(sport + "_research")

    sp = [ln.get("spread_home") for ln in lines_raw if ln.get("spread_home") is not None]
    so = [ln.get("open_spread_home") for ln in lines_raw if ln.get("open_spread_home") is not None]
    tt = [ln.get("total") for ln in lines_raw if ln.get("total") is not None]
    to = [ln.get("open_total") for ln in lines_raw if ln.get("open_total") is not None]
    card["movement"] = {"spread_open": statistics.median(so) if so else None, "spread_now": statistics.median(sp) if sp else None,
                        "total_open": statistics.median(to) if to else None, "total_now": statistics.median(tt) if tt else None}
    hist_pts = []
    try:
        mrows = con.execute(
            """SELECT captured_at, spread_home, total FROM market_snapshots
               WHERE sport=? AND event_id=? ORDER BY captured_at DESC LIMIT 200""",
            (sport, g["event_id"]),
        ).fetchall()
        by_ts: dict[str, dict[str, list[float]]] = {}
        for mr in mrows:
            ts_k = str(mr["captured_at"])[:16]
            slot = by_ts.setdefault(ts_k, {"sp": [], "tot": []})
            if mr["spread_home"] is not None:
                slot["sp"].append(float(mr["spread_home"]))
            if mr["total"] is not None:
                slot["tot"].append(float(mr["total"]))
        for ts_k in sorted(by_ts.keys())[-12:]:
            sl = by_ts[ts_k]
            hist_pts.append({
                "t": ts_k,
                "spread": round(statistics.median(sl["sp"]), 2) if sl["sp"] else None,
                "total": round(statistics.median(sl["tot"]), 2) if sl["tot"] else None,
            })
    except Exception:
        hist_pts = []
    card["line_history"] = hist_pts
    card["proj"] = {"margin_home": proj.get("proj_margin_home"), "total": proj.get("proj_total"),
                    "home_win_prob": proj.get("home_win_prob"), "home_score": proj.get("proj_home_score"),
                    "away_score": proj.get("proj_away_score")}
    return card



def _load_historical_backtest_summary() -> dict | None:
    p = ROOT / "output" / "backtest_v25_report.json"
    if not p.exists():
        return None
    try:
        rep = json.loads(p.read_text())
    except Exception:
        return None
    sports_out = {}
    challengers_out = []
    for sp, sdata in (rep.get("sports") or {}).items():
        skey = "historical_holdout_not_prospective" if sp == "nfl" else "untouched_test"
        te = sdata.get(skey) or {}
        sports_out[sp] = {
            "split_label": skey,
            "n_games": te.get("n_games", 0),
            "ml_brier": (te.get("ml") or {}).get("brier_vs_close_model") or (te.get("ml") or {}).get("brier"),
            "ml_close": (te.get("ml") or {}).get("brier_close_proxy"),
            "spread_brier": (te.get("spread") or {}).get("brier_vs_close_model") or (te.get("spread") or {}).get("brier"),
            "spread_close": (te.get("spread") or {}).get("brier_close_proxy"),
            "total_brier": (te.get("total") or {}).get("brier_vs_close_model") or (te.get("total") or {}).get("brier"),
            "total_close": (te.get("total") or {}).get("brier_close_proxy"),
            "uk_return": ((te.get("portfolio") or {}).get("uncertainty_kelly_proportional") or {}).get("total_return"),
            "uk_staked": ((te.get("portfolio") or {}).get("uncertainty_kelly_proportional") or {}).get("n_staked_bets"),
            "watch_zeroed": ((te.get("portfolio") or {}).get("uncertainty_kelly_proportional") or {}).get("n_watch_zeroed"),
            "pit_50_margin": (((sdata.get("randomized_pit_untouched_test") or {}).get("margin") or {}).get("levels") or {}).get("50%", {}).get("randomized_pit_coverage"),
            "pit_80_margin": (((sdata.get("randomized_pit_untouched_test") or {}).get("margin") or {}).get("levels") or {}).get("80%", {}).get("randomized_pit_coverage"),
            "pit_50_total": (((sdata.get("randomized_pit_untouched_test") or {}).get("total") or {}).get("levels") or {}).get("50%", {}).get("randomized_pit_coverage"),
            "pit_80_total": (((sdata.get("randomized_pit_untouched_test") or {}).get("total") or {}).get("levels") or {}).get("80%", {}).get("randomized_pit_coverage"),
            "nba_inj_delta": (sdata.get("injury_join_ablation_dev") or {}).get("delta_brier"),
        }
        ch = sdata.get("challengers") or {}
        for cn in ("C1_l2_logistic", "C2_l2_ridge", "C3a_residual_ridge", "C3b_gbm_lite"):
            g = ch.get(cn)
            if isinstance(g, dict):
                challengers_out.append({
                    "sport": sp,
                    "challenger": cn,
                    "status": g.get("status", "shadow_only"),
                    "w_C": g.get("w_C", 0.0),
                    "brier_C": (g.get("challenger_standalone") or {}).get("brier"),
                    "brier_AB": (g.get("baseline_AB") or {}).get("brier"),
                    "delta_ll": g.get("delta_log_loss"),
                    "p_ll": g.get("p_one_sided_ll"),
                    "corr_CA": g.get("corr_error_CA"),
                })
    return {
        "version": rep.get("version"),
        "generated_utc": rep.get("generated_utc"),
        "note": "Strictly separate historical walk-forward audit (NOT live prospective performance).",
        "sports": sports_out,
        "challengers": challengers_out,
    }

def _feed_health() -> list[dict]:
    p = ROOT / "output" / "feed_audit.json"
    try:
        d = json.loads(p.read_text())
    except Exception:
        return []
    checked = d.get("checked_at")
    out = []
    for name, r in (d.get("results") or {}).items():
        out.append({"name": name, "ok": bool(r.get("ok")), "status": r.get("status"), "checked_at_et": checked})
    return out


def _empty_block():
    return {"n_games": 0, "n_bets": 0, "record": {"w": 0, "l": 0, "p": 0, "v": 0}, "roi_flat": None, "roi_kelly": None,
            "max_drawdown_units": None, "mean_clv_prob": None, "mean_clv_points": None, "clv_coverage": None,
            "brier": None, "brier_market": None, "brier_skill": None, "log_loss": None, "log_loss_market": None,
            "ece": None, "cal_slope": None, "cal_intercept": None, "reliability": [], "insufficient": True}


RECENT_DAYS = 10


def _recent_finals(con, sports: list[str], d0: date, reg: dict, results: dict) -> list[dict]:
    """Finished games from the last few days with the last pregame market we stored.

    Lets the site settle logged bets and compare them with the last pregame line.
    That line is our last snapshot before the start, not an official closing price.
    """
    out = []
    first = d0 - timedelta(days=RECENT_DAYS)
    for g in con.execute("SELECT * FROM games ORDER BY start_utc").fetchall():
        gd = E.et_date(g["start_utc"])
        res = results.get((g["sport"], g["event_id"]))
        if g["sport"] not in sports or gd is None or not first <= gd < d0:
            continue
        if not res or res.get("result_state") != "final":
            start = datetime.fromisoformat(str(g["start_utc"]).replace("Z", "+00:00"))
            if not timedelta(0) <= datetime.now(timezone.utc) - start < timedelta(hours=8):
                continue      # keep a late game that is still being played after midnight
        champ = reg.get(g["sport"], {}).get("champion")
        snap = _latest_snapshot(con, g["sport"], g["event_id"], g["start_utc"], champ)
        card = build_card(con, dict(g), snap, False, results)
        out.append({
            "sport": card["sport"], "event_id": card["event_id"],
            "status": "STATUS_FINAL" if res and res.get("result_state") == "final" else card.get("status"),
            "away": {k: card["away"].get(k) for k in ("abbr", "name")}, "home": {k: card["home"].get(k) for k in ("abbr", "name")},
            "proj": {k: (card.get("proj") or {}).get(k) for k in ("margin_home", "total", "home_win_prob")},
            "start_utc": card["start_utc"], "result": card["result"], "movement": card.get("movement"),
            "snapshot_captured_at": card.get("snapshot_captured_at"),
            "markets": [{"market": m["market"], "side_labels": m["side_labels"],
                         "consensus": {k: m["consensus"].get(k) for k in ("line", "fair_prob_a", "fair_prob_b")}}
                        for m in card["markets"]],
        })
    return out


def build_dashboard(date_str: str | None = None, sports: list[str] | None = None, days: int = 1, con=None) -> dict:
    sports = [s for s in (sports or list(ALL_SPORTS)) if s in ALL_SPORTS]
    now = datetime.now(timezone.utc)
    d0 = date.fromisoformat(date_str) if date_str else now.astimezone(ET).date()
    days = max(1, int(days or 1))
    d1 = d0 + timedelta(days=days - 1)
    own = con is None
    con = con or db.connect()
    tabs = _tables(con)
    reg = {}
    if "model_registry" in tabs:
        for r in con.execute("SELECT sport, model_version, role FROM model_registry").fetchall():
            reg.setdefault(r["sport"], {"champion": None, "challengers": []})
            if r["role"] == "champion":
                reg[r["sport"]]["champion"] = r["model_version"]
            elif r["role"] == "challenger":
                reg[r["sport"]]["challengers"].append(r["model_version"])
    for s in sports:
        reg.setdefault(s, {"champion": db.CHAMPION_VERSIONS.get(s), "challengers": []})
    downgrades = E.active_downgrades(con)
    results = {}
    if "game_results" in tabs:
        results = {(r["sport"], r["event_id"]): dict(r) for r in con.execute("SELECT * FROM game_results").fetchall()}

    games = []
    for g in con.execute("SELECT * FROM games ORDER BY start_utc").fetchall():
        gd = E.et_date(g["start_utc"])
        if g["sport"] in sports and gd is not None and d0 <= gd <= d1:
            games.append(dict(g))
    slate = []
    for g in games:
        champ = reg.get(g["sport"], {}).get("champion")
        snap = _latest_snapshot(con, g["sport"], g["event_id"], g["start_utc"], champ)
        slate.append(build_card(con, g, snap, g["sport"] in downgrades, results))

    upcoming = []
    for g in con.execute("SELECT * FROM games ORDER BY start_utc").fetchall():
        gd = E.et_date(g["start_utc"])
        if g["sport"] in sports and gd is not None and gd > d1 and sum(u["sport"] == g["sport"] for u in upcoming) < 16:
            upcoming.append({"sport": g["sport"], "event_id": g["event_id"],
                             "matchup": f"{g['away_abbr']} @ {g['home_abbr']}", "start_time_et": _fmt_start(g["start_utc"])})

    preds, bets, meta_g = E.load_graded(con) if "graded_predictions" in tabs else ([], [], {})
    n_runs = con.execute("SELECT COUNT(*) FROM evaluation_runs").fetchone()[0] if "evaluation_runs" in tabs else 0
    graded_games = len({(p["sport"], p["event_id"]) for p in preds})
    if preds or bets:
        perf = E.rolling_metrics(preds, bets, meta_g, sports, d1)
        performance = {"windows": perf["windows"], "by_sport": perf["by_sport"], "by_tier": perf["by_tier"],
                       "by_market": perf["by_market"], "versions": [], "cumulative": perf["cumulative"]}
        roles = {(r["sport"], r["model_version"]): r["role"] for r in con.execute("SELECT * FROM model_registry").fetchall()} \
            if "model_registry" in tabs else {}
        for v in perf["by_version"]:
            performance["versions"].append(v | {"role": roles.get((v["sport"], v["model_version"]), "unregistered")})
        performance["grading_status"] = "graded"
        performance["message"] = None
    else:
        performance = {
            "windows": {w: _empty_block() for w in ("7d", "30d", "season")},
            "by_sport": {s: {w: _empty_block() for w in ("7d", "30d", "season")} for s in sports},
            "by_tier": {t: _empty_block() for t in ("watch", "actionable", "strong", "suspect")},
            "by_market": {m: _empty_block() for m in ("moneyline", "spread", "total")},
            "versions": [], "cumulative": [],
            "grading_status": "not_run" if n_runs == 0 else "no_graded_games",
            "message": ("Grading has not run yet. No graded games, so no live performance numbers are shown."
                        if n_runs == 0 else
                        "Evaluation has run, but no completed games with pregame predictions have been graded yet."),
        }
    performance["graded_games"] = graded_games
    performance["evaluation_runs"] = n_runs

    drift_items = []
    if "drift_alerts" in tabs:
        for r in con.execute("""SELECT sport, rule, severity, action, value, n FROM drift_alerts
                                WHERE resolved_at IS NULL ORDER BY id""").fetchall():
            drift_items.append(dict(r))
    if any(i["severity"] == "CRITICAL" for i in drift_items):
        level = "critical"
    elif drift_items:
        level = "warn"
    else:
        level = "ok" if graded_games >= 50 else "insufficient"

    archive = []
    graded_res = {}
    for p in preds:
        graded_res.setdefault(p["snapshot_id"], []).append(f"{p['market']}:{p['result']}")
    for r in con.execute("""SELECT snapshot_id, sport, event_id, model_version, captured_at FROM prediction_snapshots
                            ORDER BY captured_at DESC LIMIT 50""").fetchall():
        row = dict(r)
        if row["snapshot_id"] in graded_res:
            row["result"] = ", ".join(graded_res[row["snapshot_id"]])
        archive.append(row)

    usage = None
    try:
        usage = db.latest_odds_api_usage(con)
    except Exception:
        usage = None
    dq_sum = {"games": len(slate),
              "degraded": sum(1 for c in slate if c["data_quality_badge"] == "degraded"),
              "stale_quotes": sum(1 for c in slate if c["data_quality_badge"] == "stale"),
              "missing_odds": sum(1 for c in slate if c["data_quality_badge"] == "missing_odds")}
    consolidated = []
    for c in slate:
        for a in c["alerts"]:
            consolidated.append({
                "sport": c["sport"], "event_id": c["event_id"],
                "matchup": f"{c['away']['abbr']} @ {c['home']['abbr']}",
                "start_time_et": c["start_time_et"],
                "market": a["market"], "side": a["side"], "line": a["line"],
                "book": a["book_display"], "price": a["price"], "fair_american": a.get("fair_american"),
                "tier": a["tier_displayed"],
                "p_indep": a.get("raw_model_prob"), "p_informed": a.get("model_prob"), "p_market": a.get("market_prob"),
                "prob_edge": a.get("prob_edge") or 0.0,
                "ev": a.get("ev") or 0.0,
                "ev_cons": a.get("conservative_ev"),
                "var_p": a.get("var_p_est"),
                "agreement": a.get("model_agreement"),
                "dq": c["data_quality_badge"],
                "age_min": a.get("quote_age_min"),
                "stake_fraction": a.get("stake_fraction") or 0.0,
                "stake_hold_reason": a.get("stake_hold_reason"),
            })
    consolidated.sort(key=lambda r: (TIER_RANK.get(r["tier"], 0), r["ev"] or 0.0), reverse=True)

    try:
        recent = _recent_finals(con, sports, d0, reg, results)
    except Exception:  # optional extra: never block today's slate
        recent = []

    paper_history = []
    if "paper_positions" in tabs:
        try:
            for pr in con.execute(
                """SELECT sport, event_id, market, side, book, line, price, tier, ev, stake_fraction, created_at
                   FROM paper_positions ORDER BY id DESC LIMIT 30"""
            ).fetchall():
                paper_history.append(dict(pr))
        except Exception:
            paper_history = []

    dash = {
        "meta": {
            "schema_version": "v2.4", "dashboard_revision": "v2.5-wave2",
            "generated_at_et": now.astimezone(ET).isoformat(timespec="seconds"),
            "date": d0.isoformat(), "date_to": d1.isoformat(), "sports": sports, "paper_tracking": True,
            "model_versions": {s: reg[s] for s in sports},
            "feed_health": _feed_health(),
            "data_quality": dq_sum,
            "drift_status": {"level": level, "items": drift_items, "downgraded_sports": sorted(downgrades)},
            "odds_api_usage": usage,
        },
        "performance": performance,
        "slate": slate,
        "consolidated_discrepancies": consolidated,
        "paper_positions_history": paper_history,
        "historical_backtest": _load_historical_backtest_summary(),
        "upcoming": upcoming,
        "recent": recent,
        "archive": archive,
    }
    if own:
        con.close()
    return dash


HTML_TEMPLATE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sports Model Dashboard</title>
<style>
:root{--bg:#f6f7f9;--card:#fff;--fg:#16181d;--mut:#5b6270;--line:#e1e4ea;--strong:#137a3a;--act:#1558c0;--watch:#9a6700;--sus:#6b7280;--warn:#b42318}
@media (prefers-color-scheme:dark){:root{--bg:#0f1115;--card:#181b22;--fg:#e8eaf0;--mut:#a3aab8;--line:#2a2f3a;--strong:#4ade80;--act:#7fb0ff;--watch:#f5c451;--sus:#9aa1ad;--warn:#ff8a80}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;font-variant-numeric:tabular-nums}
header{position:sticky;top:0;z-index:5;background:var(--card);border-bottom:1px solid var(--line);padding:8px 12px}
.bar{display:flex;flex-wrap:wrap;gap:6px;align-items:center}.bar h1{font-size:16px;margin:0 8px 0 0}
button.chip{min-height:44px;padding:6px 12px;border:1px solid var(--line);border-radius:22px;background:var(--bg);color:var(--fg);font:inherit;cursor:pointer}
button.chip[aria-pressed=true]{background:var(--act);color:#fff;border-color:var(--act)}
main{padding:10px;max-width:1400px;margin:auto}section{margin:0 0 16px}h2{font-size:15px;margin:12px 0 8px;color:var(--mut);text-transform:uppercase;letter-spacing:.04em}
.grid{display:grid;grid-template-columns:1fr;gap:10px}@media(min-width:900px){.grid{grid-template-columns:1fr 1fr}}@media(min-width:1280px){.grid{grid-template-columns:1fr 1fr 1fr}}
.card,.panel{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:10px 12px}
details>summary{cursor:pointer;list-style:none;min-height:44px}details>summary::-webkit-details-marker{display:none}
.row{display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap;align-items:center}
.tag{font-size:11px;font-weight:700;border:1px solid var(--line);border-radius:6px;padding:1px 6px;text-transform:uppercase}
.badge{font-size:12px;font-weight:700;border-radius:6px;padding:2px 7px;border:1px solid currentColor}
.t-strong{color:var(--strong)}.t-actionable{color:var(--act)}.t-watch{color:var(--watch)}.t-suspect,.t-none{color:var(--sus)}
.mut{color:var(--mut);font-size:13px}.pill{display:inline-block;border:1px solid var(--line);border-radius:14px;padding:2px 8px;margin:2px;font-size:12px}
.pill.stale{opacity:.6}.chip2{display:inline-block;border-radius:6px;padding:1px 6px;margin:2px;font-size:12px;background:var(--bg);border:1px solid var(--line)}
.chip2.warn{border-color:var(--watch);color:var(--watch)}
table{width:100%;border-collapse:collapse;font-size:13px;margin:6px 0}th,td{padding:4px 5px;border-bottom:1px solid var(--line);text-align:right}th:first-child,td:first-child{text-align:left}
.banner{border-radius:10px;padding:8px 12px;margin-bottom:10px;border:1px solid var(--watch);color:var(--watch)}.banner.critical{border-color:var(--warn);color:var(--warn)}
.kpis{display:grid;grid-template-columns:repeat(3,1fr);gap:6px}.kpi{background:var(--bg);border-radius:8px;padding:6px}.kpi b{display:block;font-size:16px}
.note{padding:10px;border:1px dashed var(--line);border-radius:10px}
svg{max-width:100%;height:auto}.held{opacity:.85}
ul{margin:4px 0;padding-left:18px}
@media print{header .bar button{display:none}details>*{display:block}}
</style></head><body>
<header><div class="bar"><h1>Sports Model</h1><span id="hdate" class="mut"></span></div>
<div class="bar" id="filters" style="margin-top:6px"></div></header>
<main id="app"></main>
<script type="application/json" id="data">__DATA__</script>
<script>
(function(){
var D=JSON.parse(document.getElementById('data').textContent);
var state={sport:'all',market:'all',alertsOnly:false,sortCol:'ev',sortDir:-1};
function esc(s){return String(s==null?'':s).replace(/[&<>"']/g,function(c){return{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];});}
function pct(x){return x==null?'–':(100*x).toFixed(1)+'%';}
function num(x,d){return x==null?'–':Number(x).toFixed(d==null?2:d);}
function sgn(x){return x==null?'–':(x>0?'+':'')+Number(x).toFixed(1);}
function price(x){return x==null?'–':(x>0?'+':'')+x;}
function tierBadge(t){return '<span class="badge t-'+esc(t)+'">'+esc((t||'none').toUpperCase())+'</span>';}
function el(h){var d=document.createElement('div');d.innerHTML=h;return d;}
document.getElementById('hdate').textContent=D.meta.date+(D.meta.date_to&&D.meta.date_to!==D.meta.date?' → '+D.meta.date_to:'')+' · generated '+D.meta.generated_at_et+(D.meta.paper_tracking?' · paper tracking':'');
var f=document.getElementById('filters');
['all'].concat(D.meta.sports).forEach(function(s){var b=document.createElement('button');b.className='chip';b.textContent=s.toUpperCase();b.setAttribute('aria-pressed',s==='all');b.onclick=function(){state.sport=s;[].forEach.call(f.querySelectorAll('.sport'),function(x){x.setAttribute('aria-pressed',x===b);});render();};b.classList.add('sport');f.appendChild(b);});
var ao=document.createElement('button');ao.className='chip';ao.textContent='Alerts only';ao.setAttribute('aria-pressed','false');ao.onclick=function(){state.alertsOnly=!state.alertsOnly;ao.setAttribute('aria-pressed',state.alertsOnly);render();};f.appendChild(ao);

function marketTable(c){
 var h='<table><tr><th>Market</th><th>Model</th><th>Mkt-inf</th><th>Consensus</th></tr>';
 c.markets.forEach(function(m){
  var L=m.side_labels, ml=m.market==='spread'?(' '+L.b+' '+sgn(m.model.line)):m.market==='total'?(' '+num(m.model.line,1)):'';
  var cl=m.market==='moneyline'?'':m.market==='spread'?(' '+L.b+' '+sgn(m.consensus.line)):' '+num(m.consensus.line,1);
  h+='<tr><td>'+esc(m.market)+ml+'</td><td>'+esc(L.a)+' '+pct(m.model.prob_a)+' / '+esc(L.b)+' '+pct(m.model.prob_b)+'</td><td>'+(m.market_informed?pct(m.market_informed.prob_b)+' '+esc(L.b):'–')+'</td><td>'+esc(cl)+' '+(m.consensus.fair_prob_b!=null?esc(L.b)+' '+pct(m.consensus.fair_prob_b):'')+' <span class="mut">'+m.consensus.n_books+' bk</span></td></tr>';
  if(m.best&&m.best.length){h+='<tr><td></td><td colspan="3" style="text-align:left">'+m.best.map(function(q){return '<span class="pill'+(q.stale?' stale':'')+'">'+esc(q.side)+': '+esc(q.book_display)+' '+(q.line!=null&&m.market!=='moneyline'?(m.market==='spread'?sgn(q.line):num(q.line,1))+' ':'')+'('+price(q.price)+')'+(q.stale?' stale '+Math.round(q.quote_age_min)+'m':'')+'</span>';}).join('')+'</td></tr>';}
 });
 return h+'</table>';
}
function alertList(list,held){
 if(!list.length)return '';
 var h='<div class="'+(held?'held':'')+'"><b>'+(held?'Held back (suspect)':'Alerts')+'</b><ul>';
 list.forEach(function(a){
  h+='<li>'+tierBadge(a.tier_displayed)+(a.tier_displayed!==a.tier?' <span class="mut">(was '+esc(a.tier)+', drift downgrade)</span>':'')+' '+esc(a.market)+' '+esc(a.side)+(a.line!=null?' '+(a.market==='spread'?sgn(a.line):num(a.line,1)):'')+' @ '+esc(a.book_display)+' ('+price(a.price)+') · EV '+pct(a.ev)+' · model '+pct(a.model_prob)+' vs mkt '+pct(a.market_prob)+' · stake '+pct(a.stake_fraction)+(a.flags.length?' · '+esc(a.flags.join(', ')):'')+'<div class="mut">'+esc(a.reason)+'</div></li>';
 });
 return h+'</ul></div>';
}

function distSVG(u,home){
 if(!u||!u.margin_home||u.margin_home.q05==null||u.margin_home.q95==null)return '';
 var q=u.margin_home,lo=q.q05,hi=q.q95,span=Math.max(1,hi-lo);
 function px(v){return (12+((v-lo)/span)*236).toFixed(1);}
 var z0=(lo<=0&&hi>=0)?'<line x1="'+px(0)+'" y1="4" x2="'+px(0)+'" y2="34" stroke="#888" stroke-dasharray="2,2"/>':'';
 return '<div class="mut">Score margin distribution ('+esc(home)+'):</div><svg viewBox="0 0 260 44" style="width:100%;max-width:300px;height:44px">'+
  '<line x1="12" y1="20" x2="248" y2="20" stroke="var(--line)" stroke-width="2"/>'+
  '<rect x="'+px(q.q25)+'" y="11" width="'+Math.max(4,px(q.q75)-px(q.q25)).toFixed(1)+'" height="18" fill="var(--act)" opacity="0.35" rx="3"/>'+
  '<circle cx="'+px(q.q50)+'" cy="20" r="4" fill="var(--act)"/>'+z0+
  '<text x="12" y="42" font-size="9" fill="var(--mut)">'+sgn(lo)+'</text>'+
  '<text x="'+px(q.q50)+'" y="42" font-size="9" text-anchor="middle" fill="var(--fg)">'+sgn(q.q50)+'</text>'+
  '<text x="248" y="42" font-size="9" text-anchor="end" fill="var(--mut)">'+sgn(hi)+'</text></svg>';
}
function moveSVG(hist){
 if(!hist||hist.length<2)return '';
 var pts=hist.filter(function(x){return x.spread!=null;});
 if(pts.length<2)return '';
 var ys=pts.map(function(x){return x.spread;}),mn=Math.min.apply(null,ys),mx=Math.max.apply(null,ys),sp=Math.max(0.5,mx-mn);
 var poly=pts.map(function(p,i){var x=(10+(i/(pts.length-1))*240).toFixed(1),y=(32-((p.spread-mn)/sp)*24).toFixed(1);return x+','+y;}).join(' ');
 return '<div class="mut">Market spread movement ('+pts.length+' snapshots): '+sgn(pts[0].spread)+' → '+sgn(pts[pts.length-1].spread)+'</div>'+
  '<svg viewBox="0 0 260 40" style="width:100%;max-width:300px;height:40px"><polyline fill="none" stroke="var(--strong)" stroke-width="2" points="'+poly+'"/></svg>';
}
function consolidatedTable(){
 var rows=(D.consolidated_discrepancies||[]).filter(function(r){
  return (state.sport==='all'||r.sport===state.sport)&&(state.market==='all'||r.market===state.market);
 });
 rows=rows.slice().sort(function(a,b){
  var va=a[state.sortCol],vb=b[state.sortCol];
  va=(va==null)?-999:va;vb=(vb==null)?-999:vb;
  return (va-vb)*state.sortDir;
 });
 var mbtns=['all','moneyline','spread','total'].map(function(m){return '<button class="btn'+(state.market===m?' on':'')+'" data-mkt="'+m+'">'+m.toUpperCase()+'</button>';}).join(' ');
 var h='<section><h2>Consolidated discrepancy ranking ('+rows.length+')</h2><div class="panel"><div class="bar" style="margin-bottom:8px">'+mbtns+'</div>';
 if(!rows.length){return h+'<div class="note">No discrepancies match the active sport/market filter.</div></div></section>';}
 function th(lbl,col){return '<th style="cursor:pointer" data-sort="'+col+'">'+lbl+(state.sortCol===col?(state.sortDir<0?' ▼':' ▲'):'')+'</th>';}
 h+='<div style="overflow-x:auto"><table><tr><th>Game</th><th>Mkt / Side / Line</th><th>Book (Odds / Fair)</th><th>Indep / Mkt-Inf</th>'+
  th('EV','ev')+th('Cons EV','ev_cons')+th('Stake','stake_fraction')+th('Age','age_min')+'<th>Tier / DQ</th></tr>';
 rows.forEach(function(r){
  var ln=r.line!=null?(r.market==='spread'?sgn(r.line):num(r.line,1)):'ML';
  h+='<tr><td><span class="tag">'+esc(r.sport)+'</span> '+esc(r.matchup)+'</td>'+
   '<td>'+esc(r.market)+' <b>'+esc(r.side)+' '+esc(ln)+'</b></td>'+
   '<td>'+esc(r.book)+' '+price(r.price)+' <span class="mut">(fair '+price(r.fair_american)+')</span></td>'+
   '<td>'+pct(r.p_indep)+' / '+pct(r.p_informed)+'</td>'+
   '<td><b>'+pct(r.ev)+'</b></td>'+
   '<td>'+pct(r.ev_cons)+'</td>'+
   '<td><b>'+(r.stake_fraction>0?(r.stake_fraction*100).toFixed(2)+'%':'0.00%')+'</b></td>'+
   '<td>'+(r.age_min!=null?num(r.age_min,0)+'m':'–')+'</td>'+
   '<td>'+tierBadge(r.tier)+' <span class="mut">'+esc(r.dq)+'</span></td></tr>';
 });
 return h+'</table></div></div></section>';
}
function backtestSection(){
 var B=D.historical_backtest;
 if(!B)return '';
 var h='<section><h2>Historical Backtest & Champion vs Challenger (Strictly Separate from Live)</h2><div class="panel">';
 h+='<div class="note">'+esc(B.note)+' · Version: '+esc(B.version||'')+'</div>';
 h+='<div style="overflow-x:auto"><table><tr><th>Sport</th><th>Split</th><th>N</th><th>ML Brier (Close)</th><th>Spread (Close)</th><th>Total (Close)</th><th>UK Return (Staked)</th><th>Watch Zeroed</th></tr>';
 Object.keys(B.sports||{}).forEach(function(sp){
  var s=B.sports[sp];
  h+='<tr><td><b>'+esc(sp.toUpperCase())+'</b></td><td class="mut">'+esc(s.split_label)+'</td><td>'+s.n_games+'</td>'+
   '<td>'+num(s.ml_brier,4)+' ('+num(s.ml_close,4)+')</td>'+
   '<td>'+num(s.spread_brier,4)+' ('+num(s.spread_close,4)+')</td>'+
   '<td>'+num(s.total_brier,4)+' ('+num(s.total_close,4)+')</td>'+
   '<td>'+pct(s.uk_return)+' ('+(s.uk_staked||0)+')</td><td>'+(s.watch_zeroed||0)+'</td></tr>';
 });
 h+='</table></div>';
 var nhl=B.sports&&B.sports.nhl;
 if(nhl&&nhl.pit_50_margin!=null){
  h+='<div class="mut" style="margin-top:6px">NHL Untouched Randomized-PIT coverage (target 50% / 80%): Margin <b>'+pct(nhl.pit_50_margin)+' / '+pct(nhl.pit_80_margin)+'</b> · Total <b>'+pct(nhl.pit_50_total)+' / '+pct(nhl.pit_80_total)+'</b></div>';
 }
 var ch=B.challengers||[];
 if(ch.length){
  h+='<details style="margin-top:8px"><summary><b>Champion vs Pure-NumPy ML Challengers ('+ch.length+' evaluated)</b></summary><div style="overflow-x:auto"><table><tr><th>Sport</th><th>Challenger</th><th>Status</th><th>w_C</th><th>Brier C</th><th>Brier AB</th><th>dLL</th><th>p(LL)</th><th>Err Corr</th></tr>';
  ch.forEach(function(x){
   h+='<tr><td>'+esc(x.sport.toUpperCase())+'</td><td>'+esc(x.challenger)+'</td><td>'+esc(x.status)+'</td><td>'+num(x.w_C,2)+'</td><td>'+num(x.brier_C,4)+'</td><td>'+num(x.brier_AB,4)+'</td><td>'+sgn(x.delta_ll)+'</td><td>'+num(x.p_ll,4)+'</td><td>'+num(x.corr_CA,3)+'</td></tr>';
  });
  h+='</table></div></details>';
 }
 return h+'</div></section>';
}
function card(c){
 var top=c.alerts.filter(function(a){return a.tier_displayed===c.top_tier;})[0];
 var h='<div class="card"><details><summary><div class="row"><span><span class="tag">'+esc(c.sport)+'</span> <b>'+esc(c.away.abbr)+' @ '+esc(c.home.abbr)+'</b></span>'+tierBadge(c.top_tier)+'</div>';
 h+='<div class="row mut"><span>'+esc(c.start_time_et)+' · '+esc(c.status)+(c.result?' · final '+c.result.away_score+'-'+c.result.home_score+' ('+esc(c.result.end_type||'')+')':'')+'</span><span>DQ: '+esc(c.data_quality_badge)+'</span></div>';
 if(c.proj){var sc=(c.proj.away_score!=null&&c.proj.home_score!=null)?('<b>Proj Score: '+esc(c.away.abbr)+' '+num(c.proj.away_score,1)+' – '+esc(c.home.abbr)+' '+num(c.proj.home_score,1)+'</b> · '):'';h+='<div>'+sc+'<span class="mut">Fair '+esc(c.home.abbr)+' '+sgn(c.proj.margin_home!=null?-c.proj.margin_home:null)+' · O/U '+num(c.proj.total,1)+' · '+esc(c.home.abbr)+' win '+pct(c.proj.home_win_prob)+'</span></div>';}
 if(top){h+='<div><span class="pill">'+esc(top.market)+' '+esc(top.side)+(top.line!=null?' '+(top.market==='spread'?sgn(top.line):num(top.line,1)):'')+' '+esc(top.book_display)+' ('+price(top.price)+') EV '+pct(top.ev)+'</span></div>';}
 if(!c.snapshot_id){h+='<div class="mut">No stored prediction snapshot.</div>';}
 h+='</summary>';
 if(c.snapshot_id){
  h+=marketTable(c);
  h+=alertList(c.alerts,false)+alertList(c.suspects,true);
  var u=c.uncertainty;
  h+='<div><b>Uncertainty</b> <span class="mut">('+esc(u.source)+')</span><table><tr><th></th><th>50% range</th><th>90% range</th><th>median</th></tr>'+
   '<tr><td>'+esc(c.home.abbr)+' margin</td><td>'+sgn(u.margin_home.q25)+' … '+sgn(u.margin_home.q75)+'</td><td>'+sgn(u.margin_home.q05)+' … '+sgn(u.margin_home.q95)+'</td><td>'+sgn(u.margin_home.q50)+'</td></tr>'+
   '<tr><td>Total</td><td>'+num(u.total.q25,1)+' … '+num(u.total.q75,1)+'</td><td>'+num(u.total.q05,1)+' … '+num(u.total.q95,1)+'</td><td>'+num(u.total.q50,1)+'</td></tr></table>'+
   (u.home_win_prob_ci80?'<div class="mut">'+esc(c.home.abbr)+' win prob 80% CI: '+pct(u.home_win_prob_ci80[0])+' – '+pct(u.home_win_prob_ci80[1])+'</div>':'')+distSVG(u,c.home.abbr)+moveSVG(c.line_history)+(c.drivers&&c.drivers.length?'<div class="mut"><b>Drivers:</b> '+c.drivers.map(esc).join(' · ')+'</div>':'')+'</div>';
  if(c.scenarios.length){h+='<div><b>Availability scenarios</b><table><tr><th>Player</th><th>Plays: margin / total / win</th><th>Out: margin / total / win</th><th>P(out)</th></tr>';
   c.scenarios.forEach(function(s){h+='<tr><td>'+esc(s.team)+' '+esc(s.player)+' <span class="mut">'+esc(s.status)+'</span></td><td>'+sgn(s.plays.proj_margin_home)+' / '+num(s.plays.proj_total,1)+' / '+pct(s.plays.home_win_prob)+'</td><td>'+sgn(s.out.proj_margin_home)+' / '+num(s.out.proj_total,1)+' / '+pct(s.out.home_win_prob)+'</td><td>'+pct(s.p_out)+'</td></tr>';});
   h+='</table></div>';}
  if(c.context_chips.length){h+='<div>'+c.context_chips.map(function(ch){return '<span class="chip2 '+esc(ch.tone)+'">'+esc(ch.text)+'</span>';}).join('')+'</div>';}
  var mv=c.movement;h+='<div class="mut">Spread open '+sgn(mv.spread_open)+' → now '+sgn(mv.spread_now)+' · total open '+num(mv.total_open,1)+' → now '+num(mv.total_now,1)+' · '+esc(c.model_version||'')+'</div>';
  if(c.drivers.length){h+='<details><summary class="mut">Drivers</summary><ul>'+c.drivers.map(function(d){return '<li>'+esc(d)+'</li>';}).join('')+'</ul></details>';}
 }
 return h+'</details></div>';
}
function reliabilitySVG(bins){
 if(!bins||!bins.length)return '';
 var W=260,H=200,P=26;
 function X(p){return P+p*(W-2*P);}function Y(p){return H-P-p*(H-2*P);}
 var s='<svg viewBox="0 0 '+W+' '+H+'" role="img" aria-label="Reliability plot"><line x1="'+X(0)+'" y1="'+Y(0)+'" x2="'+X(1)+'" y2="'+Y(1)+'" stroke="currentColor" stroke-dasharray="3 3" opacity=".5"/>';
 s+='<line x1="'+X(0)+'" y1="'+Y(0)+'" x2="'+X(1)+'" y2="'+Y(0)+'" stroke="currentColor" opacity=".4"/><line x1="'+X(0)+'" y1="'+Y(0)+'" x2="'+X(0)+'" y2="'+Y(1)+'" stroke="currentColor" opacity=".4"/>';
 bins.forEach(function(b){if(b.n>0&&b.mean_p!=null&&b.obs_rate!=null){s+='<line x1="'+X(b.mean_p)+'" y1="'+Y(b.ci_low)+'" x2="'+X(b.mean_p)+'" y2="'+Y(b.ci_high)+'" stroke="currentColor" opacity=".5"/><circle cx="'+X(b.mean_p)+'" cy="'+Y(b.obs_rate)+'" r="'+Math.min(7,2+Math.sqrt(b.n))+'" fill="currentColor" opacity=".8"/>';}});
 s+='<text x="'+(W/2)+'" y="'+(H-6)+'" font-size="10" text-anchor="middle" fill="currentColor">predicted</text><text x="8" y="'+(H/2)+'" font-size="10" fill="currentColor" transform="rotate(-90 8 '+(H/2)+')" text-anchor="middle">observed</text></svg>';
 return s;
}
function cumulativeSVG(cum){
 if(!cum||!cum.length)return '';
 var W=300,H=120,P=20,vals=cum.map(function(c){return c.flat_units;});
 var lo=Math.min(0,Math.min.apply(null,vals)),hi=Math.max(0,Math.max.apply(null,vals));if(hi===lo)hi=lo+1;
 var s='<svg viewBox="0 0 '+W+' '+H+'" role="img" aria-label="Cumulative flat units">';
 var pts=cum.map(function(c,i){var x=P+(cum.length===1?0:i*(W-2*P)/(cum.length-1));var y=H-P-(c.flat_units-lo)*(H-2*P)/(hi-lo);return x.toFixed(1)+','+y.toFixed(1);}).join(' ');
 s+='<polyline points="'+pts+'" fill="none" stroke="currentColor" stroke-width="2"/></svg>';
 return s;
}
function perfBlock(name,b){
 var r=b.record;
 return '<div class="panel"><b>'+esc(name)+'</b><div class="kpis">'+
  '<div class="kpi"><span class="mut">Games</span><b>'+b.n_games+'</b></div>'+
  '<div class="kpi"><span class="mut">Bets W-L-P</span><b>'+r.w+'-'+r.l+'-'+r.p+'</b></div>'+
  '<div class="kpi"><span class="mut">Flat ROI</span><b>'+pct(b.roi_flat)+'</b></div>'+
  '<div class="kpi"><span class="mut">Kelly ROI</span><b>'+pct(b.roi_kelly)+'</b></div>'+
  '<div class="kpi"><span class="mut">Mean CLV</span><b>'+pct(b.mean_clv_prob)+'</b></div>'+
  '<div class="kpi"><span class="mut">CLV coverage</span><b>'+pct(b.clv_coverage)+'</b></div>'+
  '<div class="kpi"><span class="mut">Brier</span><b>'+num(b.brier,4)+'</b></div>'+
  '<div class="kpi"><span class="mut">Brier market</span><b>'+num(b.brier_market,4)+'</b></div>'+
  '<div class="kpi"><span class="mut">Log-loss</span><b>'+num(b.log_loss,4)+'</b></div>'+
  '<div class="kpi"><span class="mut">ECE</span><b>'+(b.ece==null?(b.n_forecasts?'insufficient':'–'):num(b.ece,3))+'</b></div>'+
  '<div class="kpi"><span class="mut">Cal. slope</span><b>'+num(b.cal_slope,2)+'</b></div>'+
  '<div class="kpi"><span class="mut">Max DD (u)</span><b>'+num(b.max_drawdown_units,2)+'</b></div>'+
  '</div>'+(b.insufficient&&b.n_forecasts?'<div class="mut">Small sample (n&lt;50): not evidence of skill.</div>':'')+reliabilitySVG(b.reliability)+'</div>';
}
function render(){
 var app=document.getElementById('app');var h='';
 var ds=D.meta.drift_status;
 if(ds.level==='warn'||ds.level==='critical'){h+='<div class="banner '+ds.level+'"><b>Model drift: '+esc(ds.level.toUpperCase())+'</b> '+ds.items.map(function(i){return esc(i.sport.toUpperCase()+' '+i.rule+' ('+i.severity+', '+i.action+')');}).join('; ')+'</div>';}
 var sl=D.slate.filter(function(c){return (state.sport==='all'||c.sport===state.sport)&&(!state.alertsOnly||c.alerts.some(function(a){return a.tier_displayed!=='none';}));});
 var tc={strong:0,actionable:0,watch:0,suspect:0};
 D.slate.forEach(function(c){c.alerts.forEach(function(a){if(tc[a.tier_displayed]!=null)tc[a.tier_displayed]++;});tc.suspect+=c.suspects.length;});
 var fh=D.meta.feed_health, okf=fh.filter(function(x){return x.ok;}).length;
 h+='<section><h2>Daily overview</h2><div class="panel"><div class="kpis">'+
  '<div class="kpi"><span class="mut">Games</span><b>'+D.slate.length+'</b></div>'+
  '<div class="kpi"><span class="mut">Strong / Actionable / Watch</span><b>'+tc.strong+' / '+tc.actionable+' / '+tc.watch+'</b></div>'+
  '<div class="kpi"><span class="mut">Suspect held</span><b>'+tc.suspect+'</b></div>'+
  '<div class="kpi"><span class="mut">Feeds OK</span><b>'+(fh.length?okf+'/'+fh.length:'–')+'</b></div>'+
  '<div class="kpi"><span class="mut">Degraded / stale / no odds</span><b>'+D.meta.data_quality.degraded+' / '+D.meta.data_quality.stale_quotes+' / '+D.meta.data_quality.missing_odds+'</b></div>'+
  '<div class="kpi"><span class="mut">Drift</span><b>'+esc(ds.level)+'</b></div></div>'+
  '<div class="mut">Paper tracking only. Model versions: '+D.meta.sports.map(function(s){return s.toUpperCase()+' '+esc((D.meta.model_versions[s]||{}).champion||'?');}).join(' · ')+'</div></div></section>';
 if(D.meta.data_quality.degraded>0||D.meta.data_quality.stale_quotes>0){h+='<div class="banner warn"><b>Data quality warning:</b> '+D.meta.data_quality.degraded+' degraded game(s), '+D.meta.data_quality.stale_quotes+' stale quote game(s). Last refreshed: '+esc(D.meta.generated_at_et)+'</div>';}
 h+=consolidatedTable();
 h+='<section><h2>Slate ('+sl.length+')</h2>'+(sl.length?'<div class="grid">'+sl.map(card).join('')+'</div>':'<div class="note">No stored games for this date and filter.</div>')+'</section>';
 var P=D.performance;
 h+='<section><h2>Performance (paper-tracked, graded)</h2>';
 if(P.grading_status!=='graded'){h+='<div class="note">'+esc(P.message||'No graded games yet.')+' Evaluation runs recorded: '+P.evaluation_runs+'.</div>';}
 else{h+='<div class="grid">'+['7d','30d','season'].map(function(w){return perfBlock(w,P.windows[w]);}).join('')+'</div>'+cumulativeSVG(P.cumulative);
  h+='<details><summary>By sport / tier / market</summary><table><tr><th>Group</th><th>Forecasts</th><th>Brier</th><th>Log-loss</th><th>Bets W-L-P</th><th>Flat ROI</th></tr>';
  Object.keys(P.by_sport).forEach(function(s){var b=P.by_sport[s].season;h+='<tr><td>'+esc(s.toUpperCase())+' season</td><td>'+(b.n_forecasts||0)+'</td><td>'+num(b.brier,4)+'</td><td>'+num(b.log_loss,4)+'</td><td>'+b.record.w+'-'+b.record.l+'-'+b.record.p+'</td><td>'+pct(b.roi_flat)+'</td></tr>';});
  Object.keys(P.by_tier).forEach(function(t){var b=P.by_tier[t];h+='<tr><td>tier '+esc(t)+'</td><td>–</td><td>–</td><td>–</td><td>'+b.record.w+'-'+b.record.l+'-'+b.record.p+'</td><td>'+pct(b.roi_flat)+'</td></tr>';});
  h+='</table></details>';}
 h+='</section>';
 h+='<section><h2>Upcoming</h2><div class="panel">'+(D.upcoming.length?'<ul>'+D.upcoming.map(function(u){return '<li><span class="tag">'+esc(u.sport)+'</span> '+esc(u.matchup)+' · '+esc(u.start_time_et)+'</li>';}).join('')+'</ul>':'<span class="mut">None stored.</span>')+'</div></section>';
 h+='<section><h2>Diagnostics</h2><div class="panel"><div>Drift status: <b>'+esc(ds.level)+'</b>'+(ds.downgraded_sports&&ds.downgraded_sports.length?' · displayed tiers downgraded for '+esc(ds.downgraded_sports.join(', ')):'')+'</div>';
 if(fh.length){h+='<details><summary class="mut">Feed health ('+esc(fh[0].checked_at_et||'')+')</summary><ul>'+fh.map(function(x){return '<li>'+(x.ok?'OK':'FAIL')+' '+esc(x.name)+' ('+esc(x.status)+')</li>';}).join('')+'</ul></details>';}
 h+='</div></section>';
 h+='<section><h2>Prediction archive</h2><div class="panel"><details><summary class="mut">Last '+D.archive.length+' snapshots (immutable)</summary><table><tr><th>Snapshot</th><th>Version</th><th>Captured (UTC)</th><th>Graded</th></tr>'+D.archive.slice(0,20).map(function(a){return '<tr><td>'+esc(a.snapshot_id)+'</td><td>'+esc(a.model_version)+'</td><td>'+esc(a.captured_at)+'</td><td>'+esc(a.result||'–')+'</td></tr>';}).join('')+'</table></details></div></section>';
 app.innerHTML=h;
 app.querySelectorAll('[data-mkt]').forEach(function(b){b.onclick=function(){state.market=b.getAttribute('data-mkt');render();};});
 app.querySelectorAll('[data-sort]').forEach(function(th){th.onclick=function(){var col=th.getAttribute('data-sort');if(state.sortCol===col){state.sortDir*=-1;}else{state.sortCol=col;state.sortDir=-1;}render();};});
}
render();
})();
</script></body></html>
"""


def render_html(dash: dict) -> str:
    data = json.dumps(dash, default=str, separators=(",", ":")).replace("</", "<\\/")
    return HTML_TEMPLATE.replace("__DATA__", data)


def write_dashboard(dash: dict, out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    jp = out_dir / "dashboard.json"
    hp = out_dir / "dashboard.html"
    jp.write_text(json.dumps(dash, indent=1, default=str))
    h = render_html(dash)
    if len(h.encode()) >= SIZE_BUDGET:
        slim = json.loads(json.dumps(dash, default=str))
        slim["archive"] = slim["archive"][:20]
        for c in slim["slate"]:
            for a in c["alerts"] + c["suspects"]:
                a["all_quotes"] = a["all_quotes"][:4]
        h = render_html(slim)
    hp.write_text(h)
    return jp, hp

