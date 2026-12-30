"""Free, no-key multi-book odds from Action Network's public scoreboard JSON.

V2.5 hardened parser:
  * Main-line vs alternate-line identification (never overwrites main market with alt lines).
  * Same-event & same-line pairing (home spread == -away spread, over total == under total).
  * Valid American odds range & opposing-price consistency checks.
  * Cross-market ML vs spread consistency checks with market-level quarantine.
  * Explicit separation of source_updated_utc (sportsbook update time) vs captured_utc (retrieval time)
    and unknown_source_timestamp flags.
"""
from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

import config
from data.quality import parse_iso_utc
from data.types import MarketLine

BASE = "https://api.actionnetwork.com/web/v2/scoreboard"
DEFAULT_TTL = 600
CACHE_DIR = config.CACHE_DIR / "actionnetwork"

# Action Network book id -> canonical key. Caesars NJ preferred, Caesars NV fallback.
BOOK_IDS = {"68": "draftkings", "69": "fanduel", "75": "betmgm", "123": "williamhill_us", "49": "williamhill_us", "71": "betrivers"}
REQUEST_IDS = "15,30,68,69,75,123,49,71,1,3"
OPEN_ID = "30"

# Provider baseline reliability scores (adjusted downward if markets are quarantined)
PROVIDER_BASE_QUALITY = {
    "pinnacle": 1.00,
    "betonlineag": 0.96,
    "draftkings": 0.95,
    "fanduel": 0.95,
    "williamhill_us": 0.92,
    "betmgm": 0.85,
    "betrivers": 0.90,
    "espn_draftkings": 0.90,
}


def _cache_file(url: str) -> Path:
    return CACHE_DIR / (hashlib.sha1(url.encode()).hexdigest() + ".json")


def _get(url: str, *, fresh: bool, ttl: int) -> dict | None:
    cf = _cache_file(url)
    if not fresh and cf.exists() and time.time() - cf.stat().st_mtime < ttl:
        try:
            data = json.loads(cf.read_text())
            if isinstance(data, dict):
                data["_captured_utc"] = datetime.fromtimestamp(cf.stat().st_mtime, tz=timezone.utc).isoformat(timespec="seconds")
            return data
        except ValueError:
            pass
    try:
        r = requests.get(url, headers={"User-Agent": config.USER_AGENT, "Accept": "application/json"},
                         timeout=config.HTTP_TIMEOUT)
        if r.status_code != 200:
            return None
        data = r.json()
    except (requests.RequestException, ValueError):
        return None
    if not isinstance(data, dict) or "games" not in data:
        return None
    captured = datetime.now(timezone.utc).isoformat(timespec="seconds")
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cf.write_text(json.dumps(data))
    data["_captured_utc"] = captured
    return data


def _int(x):
    try:
        return int(round(float(x)))
    except (TypeError, ValueError):
        return None


def _float(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def is_valid_american_odds(price: int | float | None) -> bool:
    if price is None:
        return False
    try:
        v = float(price)
    except (TypeError, ValueError):
        return False
    return 100.0 <= abs(v) <= 50000.0


def _implied_prob_raw(price: int | float) -> float:
    p = float(price)
    return (-p / (-p + 100.0)) if p < 0 else (100.0 / (p + 100.0))


def opposing_prices_consistent(p_a: int | None, p_b: int | None) -> bool:
    """Check both prices are valid American odds and overround is in a sane range [0.95, 1.25]."""
    if not (is_valid_american_odds(p_a) and is_valid_american_odds(p_b)):
        return False
    s = _implied_prob_raw(p_a) + _implied_prob_raw(p_b)
    return 0.95 <= s <= 1.25


def _is_alt_outcome(o: dict) -> bool:
    if o.get("is_live") or o.get("is_alt_market") or o.get("is_alternate"):
        return True
    if o.get("period", "event") != "event":
        return True
    otype = str(o.get("type") or o.get("bet_type") or "").lower()
    if "alt" in otype or "alternate" in otype:
        return True
    return False


def _outcome_timestamp(o: dict) -> str | None:
    for k in ("updated_at", "last_update", "inserted", "timestamp"):
        v = o.get(k)
        if v:
            dt = parse_iso_utc(str(v))
            if dt is not None:
                return dt.isoformat(timespec="seconds")
    return None


def _balance_score(p_a: int, p_b: int) -> float:
    """Closer to balanced two-way juice (-110/-110) scores higher (used to pick main vs alt line)."""
    pa, pb = _implied_prob_raw(p_a), _implied_prob_raw(p_b)
    return -abs(pa - pb)


def _select_main_spread(outcomes: list[dict], home_id, away_id, event_id=None) -> tuple[float | None, int | None, int | None, str | None, list[str]]:
    """Pair home and away spread outcomes strictly on the same event and opposite line values."""
    warnings: list[str] = []
    home_by_val: dict[float, list[dict]] = {}
    away_by_val: dict[float, list[dict]] = {}
    for o in outcomes:
        if _is_alt_outcome(o):
            continue
        if event_id is not None and o.get("event_id") is not None and str(o.get("event_id")) != str(event_id):
            warnings.append("spread_event_id_mismatch")
            continue
        val = _float(o.get("value"))
        odds = _int(o.get("odds"))
        if val is None or not is_valid_american_odds(odds):
            continue
        is_h = (o.get("side") == "home") or (home_id is not None and o.get("team_id") == home_id)
        is_a = (o.get("side") == "away") or (away_id is not None and o.get("team_id") == away_id)
        if is_h and not is_a:
            home_by_val.setdefault(round(val, 3), []).append(o)
        elif is_a and not is_h:
            away_by_val.setdefault(round(val, 3), []).append(o)

    pairs = []
    for h_val, h_list in home_by_val.items():
        a_list = away_by_val.get(round(-h_val, 3))
        if not a_list:
            continue
        for ho in h_list:
            for ao in a_list:
                hp, ap = _int(ho.get("odds")), _int(ao.get("odds"))
                if not opposing_prices_consistent(hp, ap):
                    continue
                is_main = 1 if (ho.get("is_main") or ao.get("is_main")) else 0
                ts = max([t for t in (_outcome_timestamp(ho), _outcome_timestamp(ao)) if t] or [None])
                pairs.append((is_main, _balance_score(hp, ap), h_val, hp, ap, ts))

    if not pairs:
        if home_by_val or away_by_val:
            warnings.append("spread_unpaired_or_inconsistent_sides")
        return None, None, None, None, warnings

    pairs.sort(key=lambda x: (x[0], x[1]), reverse=True)
    _, _, h_val, hp, ap, ts = pairs[0]
    return h_val, hp, ap, ts, warnings


def _select_main_total(outcomes: list[dict], event_id=None) -> tuple[float | None, int | None, int | None, str | None, list[str]]:
    """Pair over and under total outcomes strictly on the same event and identical line value."""
    warnings: list[str] = []
    over_by_val: dict[float, list[dict]] = {}
    under_by_val: dict[float, list[dict]] = {}
    for o in outcomes:
        if _is_alt_outcome(o):
            continue
        if event_id is not None and o.get("event_id") is not None and str(o.get("event_id")) != str(event_id):
            warnings.append("total_event_id_mismatch")
            continue
        val = _float(o.get("value"))
        odds = _int(o.get("odds"))
        if val is None or val <= 0 or not is_valid_american_odds(odds):
            continue
        side = str(o.get("side") or "").lower()
        if side == "over":
            over_by_val.setdefault(round(val, 3), []).append(o)
        elif side == "under":
            under_by_val.setdefault(round(val, 3), []).append(o)

    pairs = []
    for t_val, o_list in over_by_val.items():
        u_list = under_by_val.get(t_val)
        if not u_list:
            continue
        for oo in o_list:
            for uo in u_list:
                op, up = _int(oo.get("odds")), _int(uo.get("odds"))
                if not opposing_prices_consistent(op, up):
                    continue
                is_main = 1 if (oo.get("is_main") or uo.get("is_main")) else 0
                ts = max([t for t in (_outcome_timestamp(oo), _outcome_timestamp(uo)) if t] or [None])
                pairs.append((is_main, _balance_score(op, up), t_val, op, up, ts))

    if not pairs:
        if over_by_val or under_by_val:
            warnings.append("total_unpaired_or_inconsistent_sides")
        return None, None, None, None, warnings

    pairs.sort(key=lambda x: (x[0], x[1]), reverse=True)
    _, _, t_val, op, up, ts = pairs[0]
    return t_val, op, up, ts, warnings


def _select_moneyline(outcomes: list[dict], home_id, away_id, event_id=None) -> tuple[int | None, int | None, str | None, list[str]]:
    warnings: list[str] = []
    h_cands, a_cands = [], []
    for o in outcomes:
        if _is_alt_outcome(o):
            continue
        if event_id is not None and o.get("event_id") is not None and str(o.get("event_id")) != str(event_id):
            warnings.append("ml_event_id_mismatch")
            continue
        odds = _int(o.get("odds"))
        if not is_valid_american_odds(odds):
            continue
        is_h = (o.get("side") == "home") or (home_id is not None and o.get("team_id") == home_id)
        is_a = (o.get("side") == "away") or (away_id is not None and o.get("team_id") == away_id)
        if is_h and not is_a:
            h_cands.append((1 if o.get("is_main") else 0, odds, _outcome_timestamp(o)))
        elif is_a and not is_h:
            a_cands.append((1 if o.get("is_main") else 0, odds, _outcome_timestamp(o)))

    if not h_cands or not a_cands:
        if h_cands or a_cands:
            warnings.append("ml_incomplete_two_way_quote")
        return None, None, None, warnings

    h_cands.sort(key=lambda x: x[0], reverse=True)
    a_cands.sort(key=lambda x: x[0], reverse=True)
    hp, hts = h_cands[0][1], h_cands[0][2]
    ap, ats = a_cands[0][1], a_cands[0][2]
    if not opposing_prices_consistent(hp, ap):
        warnings.append("ml_inconsistent_opposing_prices")
        return None, None, None, warnings
    ts = max([t for t in (hts, ats) if t] or [None])
    return hp, ap, ts, warnings


def _cross_market_consistent(spread_home: float | None, ml_home: int | None, ml_away: int | None, sport: str = "") -> bool:
    """Check whether spread and moneyline agree on a clear favorite."""
    if spread_home is None or ml_home is None or ml_away is None:
        return True
    sp = sport.lower()
    # Threshold beyond which favorite sign must agree with ML
    thr = 1.5 if sp in ("nhl", "mlb") else 2.5
    p_h = _implied_prob_raw(ml_home)
    p_a = _implied_prob_raw(ml_away)
    p_h_norm = p_h / (p_h + p_a)
    if spread_home <= -thr and p_h_norm < 0.45:
        return False
    if spread_home >= thr and p_h_norm > 0.55:
        return False
    return True


def _parse_book(
    ev: dict,
    book: str,
    home_id,
    away_id,
    captured_utc: str | None = None,
    *,
    event_id=None,
    sport: str = "",
) -> MarketLine | None:
    cap = captured_utc or datetime.now(timezone.utc).isoformat(timespec="seconds")
    sp_val, sp_hp, sp_ap, sp_ts, sp_w = _select_main_spread(ev.get("spread") or [], home_id, away_id, event_id=event_id)
    tot_val, o_p, u_p, tot_ts, tot_w = _select_main_total(ev.get("total") or [], event_id=event_id)
    ml_h, ml_a, ml_ts, ml_w = _select_moneyline(ev.get("moneyline") or [], home_id, away_id, event_id=event_id)

    warnings = list(sp_w) + list(tot_w) + list(ml_w)
    quarantined: list[str] = []
    if sp_w and sp_val is None:
        quarantined.append("spread")
    if tot_w and tot_val is None:
        quarantined.append("total")
    if ml_w and ml_h is None:
        quarantined.append("moneyline")

    # Cross-market ML vs spread consistency check: quarantine inconsistent markets
    if not _cross_market_consistent(sp_val, ml_h, ml_a, sport=sport):
        warnings.append("cross_market_ml_spread_contradiction")
        # Quarantine both spread and moneyline on this book rather than trusting one blindly
        sp_val = sp_hp = sp_ap = None
        ml_h = ml_a = None
        for m in ("spread", "moneyline"):
            if m not in quarantined:
                quarantined.append(m)

    if all(v is None for v in (sp_val, tot_val, ml_h, ml_a)):
        return None

    mkt_ts = {"spread": sp_ts, "total": tot_ts, "moneyline": ml_ts}
    valid_ts = [t for t in mkt_ts.values() if t]
    src_ts = max(valid_ts) if valid_ts else None
    unknown_ts = src_ts is None
    base_q = PROVIDER_BASE_QUALITY.get(book, 0.90)
    qual = round(max(0.30, base_q - 0.15 * len(quarantined) - (0.05 if unknown_ts else 0.0)), 3)

    return MarketLine(
        book=book,
        spread_home=sp_val,
        spread_home_price=sp_hp,
        spread_away_price=sp_ap,
        total=tot_val,
        over_price=o_p,
        under_price=u_p,
        ml_home=ml_h,
        ml_away=ml_a,
        source="actionnetwork",
        last_update=src_ts,
        captured_utc=cap,
        timestamp_source="source_timestamp" if src_ts else "retrieval_fallback",
        source_updated_utc=src_ts,
        unknown_source_timestamp=unknown_ts,
        market_timestamps=mkt_ts,
        quarantined_markets=quarantined,
        validation_warnings=warnings,
        provider_quality_score=qual,
    )


def parse_games(data: dict, *, sport: str = "") -> list[dict]:
    out = []
    captured_utc = data.get("_captured_utc") or datetime.now(timezone.utc).isoformat(timespec="seconds")
    for g in data.get("games") or []:
        teams = {t.get("id"): t for t in g.get("teams") or []}
        home = teams.get(g.get("home_team_id")) or {}
        away = teams.get(g.get("away_team_id")) or {}
        try:
            start = datetime.fromisoformat(str(g.get("start_time")).replace("Z", "+00:00")).astimezone(timezone.utc)
        except ValueError:
            continue
        markets = g.get("markets") or {}
        lines: dict[str, MarketLine] = {}
        gid = g.get("id")
        # iterate so Caesars NJ (123) wins over Caesars NV (49)
        for bid in ("68", "69", "75", "49", "123"):
            m = markets.get(bid)
            if not m:
                continue
            ln = _parse_book(
                m.get("event") or {}, BOOK_IDS[bid], g.get("home_team_id"), g.get("away_team_id"),
                captured_utc=captured_utc, event_id=gid, sport=sport,
            )
            if ln is not None:
                lines[ln.book] = ln
        # A book with no spread of its own is checked against the other books' spread.
        spreads = sorted(ln.spread_home for ln in lines.values() if ln.spread_home is not None)
        if spreads:
            for ln in lines.values():
                if ln.ml_home is not None and not _cross_market_consistent(spreads[len(spreads) // 2], ln.ml_home, ln.ml_away, sport=sport):
                    ln.ml_home = ln.ml_away = None
                    ln.quarantined_markets.append("moneyline"); ln.validation_warnings.append("ml_contradicts_other_books_spread")
        opens = {}
        om = markets.get(OPEN_ID)
        if om:
            oev = om.get("event") or {}
            for o in oev.get("spread") or []:
                if not _is_alt_outcome(o) and (o.get("side") == "home" or o.get("team_id") == g.get("home_team_id")):
                    opens["open_spread_home"] = _float(o.get("value"))
                    break
            for o in oev.get("total") or []:
                if not _is_alt_outcome(o) and str(o.get("side") or "").lower() == "over":
                    opens["open_total"] = _float(o.get("value"))
                    break
            for o in oev.get("moneyline") or []:
                if not _is_alt_outcome(o):
                    if o.get("side") == "home" or o.get("team_id") == g.get("home_team_id"):
                        opens["open_ml_home"] = _int(o.get("odds"))
                    elif o.get("side") == "away" or o.get("team_id") == g.get("away_team_id"):
                        opens["open_ml_away"] = _int(o.get("odds"))
        for ln in lines.values():
            for k, v in opens.items():
                setattr(ln, k, v)
        out.append({
            "id": gid,
            "home_team": home.get("full_name"), "away_team": away.get("full_name"),
            "home_abbr": home.get("abbr"), "away_abbr": away.get("abbr"),
            "commence_time": start, "status": g.get("status"),
            "lines": list(lines.values()),
            # An explicitly listed event can have no prices yet. Never infer
            # absence from failed parsing, a missing event or a bad response.
            "odds_check": {
                "at": captured_utc, "id": gid,
                "empty": [market for market in ("spread", "total")
                          if not any((book.get("event") or {}).get(market)
                                     for book in markets.values() if isinstance(book, dict)
                                     and isinstance(book.get("event"), dict))],
            } if isinstance(g.get("markets"), dict) and gid is not None else None,
        })
    return out


def sport_lines(sport: str, day: str | None = None, *, fresh: bool = False, ttl: int = DEFAULT_TTL) -> tuple[list[dict] | None, dict]:
    """Normalized multi-book events for a sport. day: YYYY-MM-DD (optional)."""
    meta = {"provider": "actionnetwork", "sport": sport}
    if sport not in ("nfl", "nba", "nhl", "mlb"):
        meta["error"] = "unsupported sport"
        return None, meta
    url = f"{BASE}/{sport}?bookIds={REQUEST_IDS}&period=game"
    if day:
        url += f"&date={day.replace('-', '')}"
    data = _get(url, fresh=fresh, ttl=ttl)
    if data is None and day:
        data = _get(f"{BASE}/{sport}?bookIds={REQUEST_IDS}&period=game", fresh=fresh, ttl=ttl)
    if data is None:
        meta["error"] = "fetch failed"
        return None, meta
    games = parse_games(data, sport=sport)
    meta["events"] = len(games)
    meta["books"] = sorted({ln.book for g in games for ln in g["lines"]})
    return games, meta
