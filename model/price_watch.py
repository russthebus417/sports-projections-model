"""Log and grade every "price to watch" automatically, and keep a pregame price history.

Runs after the dashboard is generated. Reads and writes plain JSON on the model-data branch, so the record
survives cache loss. Rules (pw_v2) match priceWatch() and propPriceWatch() in app.js:

- Power vig removal (matching quant_defaults.json) with tightened overround cap (<= 1.09).
- Sharpness-weighted logit mean using BOOK_WEIGHTS from data/books.py (excluding synthetic Consensus).
- Main lines: >= 2 other books at the same line, or conservatively shifted from within +/-0.5 pts using
  sport distributions (0.65 peer weight; +0.5% EV haircut when no exact-line peer exists).
- Main-line thresholds: 1-5% better than fair (1.5-5% if interpolated-only), decimal odds up to 3.0.
- Player props (tracked separately in prop_bets): exact line only, >= 3 other books, 2-6% EV, decimal <= 2.6.
- The first flagged price is the one graded. It is never replaced by a later, better or worse one.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

_MODEL_DIR = Path(__file__).resolve().parent
if str(_MODEL_DIR) not in sys.path:
    sys.path.insert(0, str(_MODEL_DIR))

try:
    from data.books import book_weight as _book_weight, canonical_book as _canonical_book
except Exception:  # pragma: no cover - standalone fallback
    _FALLBACK_WEIGHTS = {
        "pinnacle": 3.0, "betonline": 2.0, "betonlineag": 2.0,
        "draftkings": 1.5, "fanduel": 1.5,
        "betmgm": 1.0, "caesars": 1.0, "williamhill_us": 1.0, "betrivers": 1.0,
    }

    def _canonical_book(name: str | None) -> str:
        return (name or "").strip().lower().replace(" (espn)", "")

    def _book_weight(key: str | None) -> float:
        return _FALLBACK_WEIGHTS.get(key or "", 1.0)

from functools import lru_cache

import clv_gate
import soccer_outcomes as sx

try:
    from models.distributions import conditional_win_prob, game_pmfs, settle_spread, settle_total
except Exception:  # pragma: no cover
    game_pmfs = None
    settle_spread = None
    settle_total = None
    conditional_win_prob = None

# Early NBA totals (research/early_lines.py): our total at least this far from the opening total, bet at the opening number.
# The edge was gone by the close, so a book must still offer the opening number, or up to a point better, at -115 or better.
EARLY_GAP, EARLY_BETTER, EARLY_PRICE = 3.65, 1.0, -115
EARLY_GAPS = {"nba": EARLY_GAP, "ncaab": 5.0}      # college (research/cbb_live.py): recorded only, until earned() says otherwise
# Stopped Dec 31, 2026: still recorded out of sight, never a play or an alert. The rule takes the books' earlier lines back out of our number, so its biggest gaps
# are often teams we already know we rate wrong. The opening lines study (early_record.py) uses the full number and decides what comes next.
RETIRED = {"early:nba"}
EARN = {"early:ncaab": 0.01}      # did well on past games: becomes a play once clv_gate has judged it (100 closed plays, 7 days) at this much value or more
# NFL unders in the wind (research/wind_check.py). With the forecast for kickoff at 10 mph or more, the under at the closing number won 60.5% of 266 games
# since 2021 (+16% at real prices). Measured wind says the same back to 2006: 54.9% of 709, then 57.8% of 379. A day-old forecast did worse (56.9% of 160),
# so it waits for the last six hours. It beats the closing line itself, so clv_gate can't judge it; it stops if it loses more than it wins over 60 games.
WIND_MPH, WIND_HOURS, WIND_PRICE, WIND_TRIAL = 10.0, 6, -115, 60
RULE_VERSION = "pw_v2"
LEGACY_RULE_VERSION = "pw_v1"
MIN_EV, MAX_EV, MAX_DEC, MIN_OTHERS = 0.01, 0.05, 3.0, 2
MAX_OVERROUND = 1.09
INTERP_MAX_DIFF = 0.5
INTERP_WEIGHT = 0.65
INTERP_ONLY_HAIRCUT = 0.005

PROP_MIN_EV, PROP_MAX_EV, PROP_MAX_DEC, PROP_MIN_OTHERS = 0.02, 0.06, 2.6, 3
PROP_MAX_OVERROUND = 1.09

# Sports supported for conservative +/-0.5 line comparison via models/distributions.py
INTERP_SPORTS: dict[str, tuple[float, float, float, float]] = {
    # sport: (margin_lo, margin_hi, total_lo, total_hi)
    "nfl": (-30.0, 30.0, 24.0, 72.0),
    "nba": (-30.0, 30.0, 175.0, 275.0),
    "nhl": (-3.0, 3.0, 3.5, 9.5),
    "mlb": (-3.5, 3.5, 5.0, 14.5),
}
SPORT_SD: dict[str, tuple[float, float]] = {
    "nfl": (13.5, 13.5),
    "nba": (14.5, 19.5),
    "nhl": (2.4, 2.1),
    "mlb": (3.1, 3.2),
}

# Recorded and graded in the open, but not shown as plays: college was too rare and unproven (research/college_prices.py), and soccer and UFC were never tested.
NO_PLAYS = ("ncaaf", "ncaab", "soccer", "ufc")
RESTORED = Path(__file__).with_name("restored_flags.json")      # soccer flags dropped by mistake on Dec 27, 2026, put back as first recorded
VOID_AFTER_DAYS = 9          # results are published for 10 days
ET = ZoneInfo("America/New_York")


def dec(price):
    if not isinstance(price, (int, float)) or isinstance(price, bool) or abs(price) < 100:
        return None
    return 1 + (price / 100 if price > 0 else 100 / -price)


def when(ts):
    try:
        t = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def finite(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def book_weight_for(name: str | None) -> float:
    return float(_book_weight(_canonical_book(name)))


def is_synthetic_book(name: str | None) -> bool:
    return (name or "").strip().lower() in ("consensus", "market consensus", "fair")


def devig_power_2way(dec_a: float, dec_b: float, tol: float = 1e-10) -> tuple[float, float]:
    """Power vig removal matching quant_defaults.json: find k so p_a**k + p_b**k = 1."""
    pa, pb = 1.0 / dec_a, 1.0 / dec_b
    if pa <= 0 or pb <= 0 or pa >= 1 or pb >= 1:
        s = pa + pb
        return (pa / s, pb / s) if s > 0 else (0.5, 0.5)
    if pa + pb <= 1.0 + 1e-12:
        s = pa + pb
        return pa / s, pb / s
    lo, hi = 0.01, 100.0
    for _ in range(80):
        k = 0.5 * (lo + hi)
        s = (pa ** k) + (pb ** k)
        if abs(s - 1.0) < tol:
            break
        if s > 1.0:
            lo = k
        else:
            hi = k
    k = 0.5 * (lo + hi)
    qa, qb = pa ** k, pb ** k
    s = qa + qb
    return qa / s, qb / s


def _norm_cdf(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def _norm_ppf(p: float) -> float:
    p = min(1.0 - 1e-9, max(1e-9, p))
    lo, hi = -6.0, 6.0
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        if _norm_cdf(mid) < p:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _dist_side_a_prob(sport: str, market: str, mu: float, line: float) -> float:
    """Conditional no-push side-a probability from the sport's discrete distribution."""
    if market == "spread":
        ref_tot = {"nfl": 45.0, "nba": 225.0, "nhl": 6.0, "mlb": 8.5}[sport]
        pmf = game_pmfs(sport, mu, ref_tot)["margin_pmf"]
        w_home, _push, l_home = settle_spread(pmf, line)
        # Side a (away) covers when home loses the spread
        return float(conditional_win_prob(l_home, w_home))
    pmf = game_pmfs(sport, 0.0, mu)["total_pmf"]
    w_over, _push, l_over = settle_total(pmf, line)
    return float(conditional_win_prob(w_over, l_over))


@lru_cache(maxsize=4096)
def _shift_prob_cached(sport: str, market: str, line_from: float, p_rounded: float, line_to: float) -> float | None:
    bounds = INTERP_SPORTS.get(sport)
    if not bounds:
        return None
    if game_pmfs is not None:
        lo, hi = (bounds[0], bounds[1]) if market == "spread" else (bounds[2], bounds[3])
        # Spread: side-a (away) prob decreases as mu_home increases.
        # Total: side-a (over) prob increases as mu_total increases.
        p_lo = _dist_side_a_prob(sport, market, lo, line_from)
        p_hi = _dist_side_a_prob(sport, market, hi, line_from)
        if not (min(p_lo, p_hi) <= p_rounded <= max(p_lo, p_hi)):
            return None
        for _ in range(26):
            mid = 0.5 * (lo + hi)
            p_mid = _dist_side_a_prob(sport, market, mid, line_from)
            if (market == "spread" and p_mid > p_rounded) or (market == "total" and p_mid < p_rounded):
                lo = mid
            else:
                hi = mid
        mu = 0.5 * (lo + hi)
        shifted = _dist_side_a_prob(sport, market, mu, line_to)
        return min(0.99, max(0.01, shifted))
    sds = SPORT_SD.get(sport)
    if not sds:
        return None
    sigma = sds[0] if market == "spread" else sds[1]
    z_to = _norm_ppf(p_rounded) - (line_to - line_from) / sigma
    return min(0.99, max(0.01, _norm_cdf(z_to)))


def shift_prob(sport: str, market: str, line_from: float, p_a_from: float, line_to: float) -> float | None:
    """Conservatively translate side-a fair prob from line_from to line_to within +/-0.5 using sport distributions."""
    sp = str(sport or "").lower()
    if market not in ("spread", "total") or sp not in INTERP_SPORTS:
        return None
    if not (finite(line_from) and finite(line_to) and finite(p_a_from)):
        return None
    diff = line_to - line_from
    if abs(diff) < 1e-9:
        return p_a_from
    if abs(diff) > INTERP_MAX_DIFF + 1e-9:
        return None
    if not (0.03 <= p_a_from <= 0.97):
        return None
    return _shift_prob_cached(sp, market, round(float(line_from), 2), round(float(p_a_from), 4), round(float(line_to), 2))


def rows(market, max_overround: float = MAX_OVERROUND):
    """Usable two-sided quotes: (book, b-side line, power-devigged a-side probability, quote)."""
    out = []
    if not market or market.get("three_way"):
        return out
    for q in market.get("books") or []:
        if is_synthetic_book(q.get("book")):
            continue
        a, b = dec((q.get("a") or {}).get("price")), dec((q.get("b") or {}).get("price"))
        if not a or not b or q.get("stale"):
            continue
        total = 1.0 / a + 1.0 / b
        if 1.0 <= total <= max_overround:
            pa, _ = devig_power_2way(a, b)
            line = 0 if market["market"] == "moneyline" else (q.get("b") or {}).get("line")
            if market["market"] != "moneyline" and not finite(line):
                continue
            out.append((q["book"], line, pa, q))
    return out


def logit_mean(ps, weights=None):
    clipped = [min(1.0 - 1e-6, max(1e-6, float(p))) for p in ps]
    if weights is None:
        z = sum(math.log(p / (1.0 - p)) for p in clipped) / len(clipped)
    else:
        wsum = sum(weights)
        z = sum(w * math.log(p / (1.0 - p)) for p, w in zip(clipped, weights)) / wsum
    return 1.0 / (1.0 + math.exp(-z))


def pregame(game, now):
    start = when(game.get("start_utc"))
    return bool(start and start > now and not game.get("carried_snapshot") and not game.get("result")
                and not any(x in str(game.get("status", "")).upper() for x in ("CANCEL", "POSTPON", "FINAL", "SUSPEND", "IN_PROGRESS")))


def _peer_fair(sport: str, market_name: str, target_line, target_row, all_rows):
    """Return (p_a_fair, total_peers, exact_peers, interp_peers) or None."""
    ps, ws = [], []
    exact = 0
    interp = 0
    for x in all_rows:
        if x is target_row:
            continue
        w = book_weight_for(x[0])
        if x[1] == target_line:
            ps.append(x[2])
            ws.append(w)
            exact += 1
        elif market_name in ("spread", "total"):
            shifted = shift_prob(sport, market_name, x[1], x[2], target_line)
            if shifted is not None:
                ps.append(shifted)
                ws.append(w * INTERP_WEIGHT)
                interp += 1
    if len(ps) < MIN_OTHERS:
        return None
    return logit_mean(ps, ws), len(ps), exact, interp


def find(game):
    out = []
    sport = game.get("sport")
    for m in game.get("markets") or []:
        if sport == "ufc" and m["market"] != "moneyline":      # rounds can't be graded from the result we store
            continue
        rs, best = rows(m), None
        for r in rs:
            pf = _peer_fair(sport, m["market"], r[1], r, rs)
            if pf is None:
                continue
            pa, n_peers, exact_n, interp_n = pf
            min_ev = MIN_EV if exact_n > 0 else (MIN_EV + INTERP_ONLY_HAIRCUT)
            for k, p in (("a", pa), ("b", 1.0 - pa)):
                quote = r[3][k]
                d = dec(quote["price"])
                if not d:
                    continue
                ev = p * d - 1.0
                if best is None or ev > best["ev"]:
                    best = {
                        "market": m["market"], "side": m["side_labels"][k], "k": k,
                        "price": quote["price"], "ev": ev,
                        "line": None if m["market"] == "moneyline" else quote["line"],
                        "book": r[0], "p": p, "others": n_peers,
                        "exact_others": exact_n, "interp_others": interp_n,
                        "rule_version": RULE_VERSION, "_min_ev": min_ev,
                    }
        if best and best["_min_ev"] <= best["ev"] <= MAX_EV and dec(best["price"]) <= MAX_DEC:
            best.pop("_min_ev", None)
            out.append(best)
    return out


def earned(kinds: dict | None, kind: str) -> bool:
    """A recorded kind that has proved itself at the closing price. clv_gate can still pause it later."""
    k = (kinds or {}).get(kind) or {}
    return kind in EARN and k.get("status") == "on" and (k.get("avg") or 0) >= EARN[kind]


def unverified_early_hoops(game):
    # Preserve the observational college-total sample, without allowing a
    # forecast with unverified availability to become a play or alert.
    return (game.get("sport") == "ncaab" and game.get("data_quality_badge") == "degraded"
            and game.get("data_quality_reasons") == ["no verified player availability report"])


def find_early(game):
    """At most one early total for a basketball game. Same rule as earlyTotal() in app.js, which only shows the NBA's."""
    # The rule was tested on our number alone, so the part that came from the books' earlier lines is taken back out.
    opened, ours = (game.get("movement") or {}).get("total_open"), (game.get("proj") or {}).get("total")
    if finite(ours): ours -= (game.get("past_lines") or {}).get("total") or 0.
    if game["sport"] not in EARLY_GAPS or not finite(opened) or not finite(ours) or abs(ours - opened) < EARLY_GAPS[game["sport"]] or (game.get("data_quality_badge") != "good" and not unverified_early_hoops(game)):
        return None
    k, sign = ("a", -1) if ours > opened else ("b", 1)
    m = next((x for x in game.get("markets") or [] if x["market"] == "total"), None)
    found = []
    for r in rows(m) if m else []:
        q = r[3][k]
        if finite(q.get("line")) and 0 <= sign * (q["line"] - opened) <= EARLY_BETTER and dec(q["price"]) >= dec(EARLY_PRICE):
            found.append((sign * q["line"], dec(q["price"]), r[0], q))
    if not found:
        return None
    _, _, book, q = max(found, key=lambda x: x[:2])
    return {"kind": "early_total", "market": "total", "side": "over" if k == "a" else "under", "k": k, "price": q["price"], "line": q["line"],
            "book": book, "open": opened, "ours": round(ours, 1), "rule_version": RULE_VERSION}


def find_wind(game, now):
    """At most one under per NFL game: outdoors, windy, close to kickoff, at the best number that is no worse than the usual one. Same rule as windyUnder() in app.js."""
    w, start = (game.get("line_context") or {}).get("weather") or {}, when(game.get("start_utc"))
    if game["sport"] != "nfl" or w.get("indoor") is not False or w.get("roof") != "open" or not finite(w.get("wind_speed_10m")) or w["wind_speed_10m"] < WIND_MPH or not start or start - now > timedelta(hours=WIND_HOURS):
        return None
    m = next((x for x in game.get("markets") or [] if x["market"] == "total"), None); usual = ((m or {}).get("consensus") or {}).get("line")
    if not m or not finite(usual) or m["side_labels"].get("b") != "under":
        return None
    found = [(r[3]["b"]["line"], dec(r[3]["b"]["price"]), r[0], r[3]["b"]) for r in rows(m) if finite(r[3]["b"].get("line")) and r[3]["b"]["line"] >= usual and dec(r[3]["b"]["price"]) >= dec(WIND_PRICE)]
    if not found:
        return None
    line, _, book, q = max(found, key=lambda x: x[:2])
    return {"kind": "wind", "market": "total", "side": "under", "k": "b", "price": q["price"], "line": line, "book": book, "wind": round(w["wind_speed_10m"], 1), "rule_version": RULE_VERSION}


def wind_stopped(bets) -> bool:
    done = [b["status"] for b in bets or [] if b["status"] in ("W", "L")]
    return len(done) >= WIND_TRIAL and done.count("W") <= done.count("L")


def prop_rows(stat_entry, max_overround: float = PROP_MAX_OVERROUND):
    """Usable two-sided prop quotes: (book, line, power-devigged over prob, raw_quote)."""
    out = []
    for q in (stat_entry or {}).get("books") or []:
        if is_synthetic_book(q.get("book")):
            continue
        do, du = dec(q.get("over")), dec(q.get("under"))
        line = q.get("line")
        if not do or not du or not finite(line):
            continue
        total = 1.0 / do + 1.0 / du
        if 1.0 <= total <= max_overround:
            po, _ = devig_power_2way(do, du)
            out.append((q["book"], float(line), po, q))
    return out


def find_props(props_board, dash, now):
    """Find conservative player-prop price flags from props.json (exact same line, >=3 other books, 2-6% EV)."""
    if not isinstance(props_board, dict) or not props_board.get("games"):
        return []
    slate = {f"{g['sport']}:{g['event_id']}": g for g in dash.get("slate") or [] if pregame(g, now)}
    out = []
    for game_key, players in (props_board.get("games") or {}).items():
        g = slate.get(game_key)
        if not g or not isinstance(players, dict):
            continue
        matchup = f"{g['away']['abbr']} @ {g['home']['abbr']}"
        for player_name, pdata in players.items():
            team = (pdata or {}).get("team") or ""
            for stat_key, stat_entry in ((pdata or {}).get("stats") or {}).items():
                rs = prop_rows(stat_entry)
                if len(rs) < PROP_MIN_OTHERS + 1:
                    continue
                best = None
                for r in rs:
                    peers = [x for x in rs if x is not r and x[1] == r[1]]
                    if len(peers) < PROP_MIN_OTHERS:
                        continue
                    po = logit_mean([x[2] for x in peers], [book_weight_for(x[0]) for x in peers])
                    for side, p, price in (("over", po, r[3]["over"]), ("under", 1.0 - po, r[3]["under"])):
                        d = dec(price)
                        if not d:
                            continue
                        ev = p * d - 1.0
                        if best is None or ev > best["ev"]:
                            best = {
                                "kind": "prop_price", "game": game_key, "sport": g["sport"],
                                "matchup": matchup, "start_utc": g["start_utc"],
                                "player": player_name, "team": team, "stat": stat_key,
                                "market": f"prop:{stat_key}", "side": side, "line": r[1],
                                "price": price, "book": r[0], "ev": ev, "p": p,
                                "others": len(peers), "rule_version": RULE_VERSION,
                            }
                if best and PROP_MIN_EV <= best["ev"] <= PROP_MAX_EV and dec(best["price"]) <= PROP_MAX_DEC:
                    out.append(best)
    return out


def latest_prop_fair(props_board, bet):
    """Current weighted fair over/under probability for a prop bet at its line (or most common line)."""
    players = ((props_board or {}).get("games") or {}).get(bet["game"]) or {}
    stat_entry = ((players.get(bet["player"]) or {}).get("stats") or {}).get(bet["stat"])
    rs = prop_rows(stat_entry)
    if len(rs) < 2:
        return None
    lines = [r[1] for r in rs]
    line = bet["line"] if lines.count(bet["line"]) >= 2 else max(set(lines), key=lines.count)
    same = [r for r in rs if r[1] == line]
    if len(same) < 2:
        return None
    po = logit_mean([r[2] for r in same], [book_weight_for(r[0]) for r in same])
    return {"line": line, "p": round(po if bet["side"] == "over" else 1.0 - po, 4), "books": len(same)}


def grade_prop(bet, prop_results):
    g = ((prop_results or {}).get("games") or {}).get(bet["game"]) or {}
    final = g.get("final")
    if not isinstance(final, dict):
        return None, None
    row = final.get(bet["player"])
    val = row.get(bet["stat"]) if isinstance(row, dict) else None
    if not finite(val):
        return "void", None
    diff = (float(val) - float(bet["line"])) * (1 if bet["side"] == "over" else -1)
    status = "W" if diff > 0 else "L" if diff < 0 else "P"
    return status, round(float(val), 2)


def beat_prop_close(bet):
    c = bet.get("close")
    if not c:
        return None
    if c["line"] != bet["line"]:
        return c["line"] > bet["line"] if bet["side"] == "over" else c["line"] < bet["line"]
    d = dec(bet["price"])
    return bool(d and c["p"] * d > 1.0)


def update_props(ledger, props_board, prop_results, dash, now):
    prop_bets = ledger.setdefault("prop_bets", [])
    logged = {(b["game"], b["player"], b["stat"]) for b in prop_bets}
    for f in find_props(props_board, dash, now):
        k = (f["game"], f["player"], f["stat"])
        if k in logged:
            continue
        logged.add(k)
        prop_bets.append({
            **f,
            "flagged_at": now.isoformat(timespec="seconds"),
            "ev": round(f["ev"], 4), "p": round(f["p"], 4),
            "status": "open", "close": None, "result": None,
            **({"held": True, "why": "paused"} if f"prop_price:{f['sport']}" in clv_gate.paused(ledger.get("kinds")) else {}),
        })
    slate_starts = {f"{g['sport']}:{g['event_id']}": g.get("start_utc") for g in [*(dash.get("recent") or []), *(dash.get("slate") or [])]}
    board_at = when((props_board or {}).get("generated_at")) or now
    for b in prop_bets:
        if b["status"] != "open":
            continue
        if b["game"] in slate_starts and when(slate_starts[b["game"]]):
            b["start_utc"] = slate_starts[b["game"]]
        start = when(b["start_utc"])
        if start and start > now and props_board:
            close = latest_prop_fair(props_board, b)
            if close and board_at <= now and board_at < start:
                prev_at = when((b.get("close") or {}).get("captured_at"))
                if not prev_at or board_at >= prev_at:
                    b["close"] = {**close, "captured_at": board_at.isoformat(timespec="seconds")}
        status, val = grade_prop(b, prop_results)
        if status:
            b["status"] = status
            b["result"] = val
        elif start and now - start > timedelta(days=VOID_AFTER_DAYS):
            b["status"] = "void"
    return ledger


def latest_fair(game, bet):
    """Current weighted fair number for the bet's side: at the bet's own line if two books still offer it, else at the most common line."""
    m = next((x for x in game.get("markets") or [] if x["market"] == bet["market"]), None)
    rs = rows(m) if m else []
    if len(rs) < 2:
        return None
    side_line = lambda r: None if bet["market"] == "moneyline" else r[3][bet["k"]]["line"]
    lines = [side_line(r) for r in rs]
    line = bet["line"] if lines.count(bet["line"]) >= 2 else max(set(lines), key=lines.count)
    same = [r for r, ln in zip(rs, lines) if ln == line]
    if len(same) < 2:
        return None
    pa = logit_mean([r[2] for r in same], [book_weight_for(r[0]) for r in same])
    return {"line": line, "p": round(pa if bet["k"] == "a" else 1.0 - pa, 4), "books": len(same)}


def grade(bet, game):
    r = game.get("result") or {}
    h, a = r.get("home_score"), r.get("away_score")
    if h is None or a is None:
        return None
    if bet["market"] == "moneyline" and game.get("sport", bet.get("sport")) == "soccer":
        actual = "b" if h > a else "a" if h < a else "d"
        return "W" if bet["k"] == actual else "L"
    if bet["market"] == "total":
        diff = (h + a - bet["line"]) * (1 if bet["k"] == "a" else -1)
    else:
        diff = (h - a) * (1 if bet["k"] == "b" else -1) + (bet["line"] or 0)
    return "W" if diff > 0 else "L" if diff < 0 else "P"


def beat_close(bet):
    if bet.get("kind") == "prop_price":
        return beat_prop_close(bet)
    c = bet.get("close")
    if not c:
        return None
    if bet["market"] != "moneyline" and c["line"] != bet["line"]:
        better = bet["line"] - c["line"]
        return better < 0 if bet["market"] == "total" and bet["k"] == "a" else better > 0
    return c["p"] * dec(bet["price"]) > 1


def restore(ledger):
    """Put back, once, the soccer flags that were dropped by mistake."""
    if not ledger.get("restored") and RESTORED.exists():
        have = {(b["game"], b["market"]) for b in ledger["bets"]}
        ledger["bets"] += [b for b in json.loads(RESTORED.read_text()) if (b["game"], b["market"]) not in have]
        ledger["restored"] = True


def update(ledger, dash, now, props_board=None, prop_results=None, ahead=None):
    bets = ledger.setdefault("bets", [])
    for b in bets:
        if b["sport"] in NO_PLAYS:
            b.update(held=True, why="untested")
    slate = dash.get("slate") or []
    key = lambda g: f"{g['sport']}:{g['event_id']}"
    games = {key(g): g for g in [*(dash.get("recent") or []), *slate]}
    logged = {(b["game"], b["market"]) for b in bets}
    off = clv_gate.paused(ledger.get("kinds")); held = lambda k: {"held": True, "why": "retired"} if k in RETIRED else {} if earned(ledger.get("kinds"), k) else {"held": True, "why": "untested"} if k.split(":")[1] in NO_PLAYS else {"held": True, "why": "paused"} if k in off else {}      # recorded, but never a play or an alert
    for g in slate:
        if not pregame(g, now):
            continue
        for f in find(g):
            if (key(g), f["market"]) in logged:
                continue
            bets.append({"game": key(g), "sport": g["sport"], "matchup": f"{g['away']['abbr']} @ {g['home']['abbr']}",
                         "start_utc": g["start_utc"], "flagged_at": now.isoformat(timespec="seconds"),
                         **{**f, "ev": round(f["ev"], 4), "p": round(f["p"], 4)}, "status": "open", "close": None, **held(f"price:{g['sport']}")})
    early = ledger.setdefault("early", [])       # kept apart, so each kind of play has its own record
    taken = {b["game"] for b in early}
    on_slate = {key(g) for g in slate}
    for g in [*slate, *(x for x in ahead or [] if key(x) not in on_slate)]:      # college totals are recorded days ahead, when books first post them
        f = find_early(g) if pregame(g, now) and key(g) not in taken else None
        if f:
            early.append({"game": key(g), "sport": g["sport"], "matchup": f"{g['away']['abbr']} @ {g['home']['abbr']}", "start_utc": g["start_utc"],
                          "flagged_at": now.isoformat(timespec="seconds"), **f, "status": "open", "close": None, **({"held": True, "why": "untested", "coverage_warning": "no verified player availability report"} if unverified_early_hoops(g) else held(f"early:{g['sport']}"))})
    windy = ledger.setdefault("wind", []); blown = {b["game"] for b in windy}; stop = {"held": True, "why": "paused"} if wind_stopped(windy) else {}
    for g in slate:
        f = find_wind(g, now) if pregame(g, now) and key(g) not in blown else None
        if f:
            windy.append({"game": key(g), "sport": g["sport"], "matchup": f"{g['away']['abbr']} @ {g['home']['abbr']}", "start_utc": g["start_utc"], "flagged_at": now.isoformat(timespec="seconds"), **f, "status": "open", "close": None, **stop})
    for b in [*bets, *early, *windy]:
        if b["status"] != "open":
            continue
        g, start = games.get(b["game"]), when(b["start_utc"])
        if g and when(g.get("start_utc")):
            b["start_utc"], start = g["start_utc"], when(g["start_utc"])   # postponed or moved
        if g and pregame(g, now):
            close = latest_fair(g, b)
            if close:
                captured = when(g.get("snapshot_captured_at")) or now
                if captured <= now and captured < start and (not b["close"] or not when(b["close"].get("captured_at")) or captured >= when(b["close"].get("captured_at"))):
                    b["close"] = {**close, "captured_at": captured.isoformat(timespec="seconds")}
        result = grade(b, g) if g else None
        if result:
            b["status"] = result
            b["score"] = f"{g['away']['abbr']} {g['result']['away_score']}, {g['home']['abbr']} {g['result']['home_score']}"
        elif start and now - start > timedelta(days=VOID_AFTER_DAYS):
            b["status"] = "void"
    if props_board is not None or prop_results is not None or ledger.get("prop_bets"):
        update_props(ledger, props_board, prop_results, dash, now)
    ledger["updated_at"] = now.isoformat(timespec="seconds")
    ledger["kinds"] = clv_gate.watch_kinds(ledger)
    return ledger


def stats(bets):
    done = [b for b in bets if b["status"] in ("W", "L", "P")]
    risked = [b for b in done if b["status"] != "P"]
    profit = sum(dec(b["price"]) - 1 if b["status"] == "W" else -1 for b in risked)
    closes = [x for x in map(beat_close, done) if x is not None]
    return {"graded": len(done), "w": sum(b["status"] == "W" for b in done), "l": sum(b["status"] == "L" for b in done),
            "p": sum(b["status"] == "P" for b in done), "units": round(profit, 2), "roi": round(profit / len(risked), 4) if risked else None,
            "beat_close": sum(closes), "close_n": len(closes)}


def capture_game(g, now):
    """Only use genuinely timestamped, pre-start model snapshots; no hindsight."""
    start, captured = when(g.get("start_utc")), when(g.get("snapshot_captured_at"))
    p = g.get("proj") or {}
    if not start or not captured or not captured < start or captured > now:
        return None
    if g.get("carried_snapshot") or not (finite(p.get("margin_home")) and finite(p.get("total"))):
        return None
    m = {x["market"]: x for x in g.get("markets") or []}
    consensus = lambda k: (m.get(k, {}).get("consensus") or {})
    win = (m.get("moneyline", {}).get("model") or {}).get("prob_b", p.get("home_win_prob"))
    snap = {"captured_at": captured.isoformat(), "margin": p["margin_home"], "total": p["total"],
            "win": win, "draw": (m.get("moneyline", {}).get("model") or {}).get("prob_draw"), "spread": consensus("spread").get("line"),
            "total_line": consensus("total").get("line"), "market_win": consensus("moneyline").get("fair_prob_b")}
    if g["sport"] == "soccer":
        snap["model3"], snap["market3"] = sx.game_triplets(g)
    return snap


def update_games(ledger, dash, now):
    games = ledger.setdefault("games", {})
    for g in [*(dash.get("recent") or []), *(dash.get("slate") or [])]:
        key = f"{g['sport']}:{g['event_id']}"
        snap = capture_game(g, now)
        item = games.get(key)
        if item is None and snap is not None:
            item = games[key] = {"sport": g["sport"], "start": g["start_utc"],
                                 "matchup": f"{g['away']['abbr']} @ {g['home']['abbr']}",
                                 "first": snap, "last": snap}
        if item is None:
            continue
        if snap and "result" not in item and when(snap["captured_at"]) > when(item["last"]["captured_at"]):
            item["last"] = snap
        result = g.get("result") or {}
        if finite(result.get("home_score")) and finite(result.get("away_score")):
            item["result"] = {"home": result["home_score"], "away": result["away_score"]}
    for key, item in games.items():
        if item["sport"] != "soccer":
            continue
        for phase in ("first", "last"):
            p = item[phase]
            if not p.get("model3") or not p.get("market3"):
                recovered = sx.recover(key, p.get("captured_at"), p.get("win"), p.get("market_win"))
                if recovered:
                    p["model3"], p["market3"] = recovered
    return games


def game_metrics(games, phase):
    out = {"games": len(games), "pending": sum("result" not in g for g in games), "graded": 0}
    for metric in ("spread", "total", "winner"):
        out[metric] = {"w": 0, "l": 0, "n": 0, "model_error": 0., "market_error": 0.}
    for g in games:
        if "result" not in g:
            continue
        out["graded"] += 1
        h, a, p = g["result"]["home"], g["result"]["away"], g[phase]
        margin, total = h-a, h+a
        soccer = g["sport"] == "soccer"
        if soccer and p.get("model3") and p.get("market3"):
            r = out["winner"]
            y = sx.outcome(h, a)
            r["n"] += 1
            r["model_error"] += sx.loss(p["model3"], y)
            r["market_error"] += sx.loss(p["market3"], y)
            pick = sx.pick(p["model3"])
            if pick is not None:
                r["w" if pick == y else "l"] += 1
        for metric, model, market, actual in (("spread", p["margin"], -p["spread"] if finite(p["spread"]) else None, margin),
                                               ("total", p["total"], p["total_line"], total),
                                               ("winner", p["win"], p["market_win"], int(margin > 0) if margin else None)):
            if (soccer and metric == "winner") or not all(finite(x) for x in (model, market, actual)):
                continue
            r = out[metric]
            r["n"] += 1
            if metric == "winner":
                r["model_error"] += (model-actual)**2
                r["market_error"] += (market-actual)**2
                gap, truth = model-.5, actual-.5
            else:
                r["model_error"] += abs(model-actual)
                r["market_error"] += abs(market-actual)
                gap, truth = model-market, actual-market
            if gap and truth:
                r["w" if gap*truth > 0 else "l"] += 1
    for metric in ("spread", "total", "winner"):
        r = out[metric]
        for field in ("model_error", "market_error"):
            r[field] = round(r[field]/r["n"], 4) if r["n"] else None
    return out


def closing_metrics(bets):
    """A comparable later quote within 60 minutes of start, never the entry quote."""
    same, moves = [], []
    for b in bets:
        if b["status"] not in ("W", "L", "P"):
            continue
        c = b.get("close") or {}
        t, start, entry = when(c.get("captured_at")), when(b.get("start_utc")), when(b.get("flagged_at"))
        if not t or not start or not entry or not entry < t < start or start-t > timedelta(minutes=60):
            continue
        if c.get("books", 0) < 2:
            continue
        if c["line"] == b["line"]:
            same.append(c["p"] * dec(b["price"]) - 1)
        else:
            moves.append(beat_close(b))
    return {"n": len(same), "positive": sum(v > 0 for v in same),
            "mean": round(sum(same)/len(same), 4) if same else None,
            "moved_n": len(moves), "moved_positive": sum(moves)}


def performance(ledger):
    games, bets = list(ledger.get("games", {}).values()), ledger["bets"]
    sports = sorted({g["sport"] for g in games} | {b["sport"] for b in bets})
    return {"since": ledger.get("performance_since"), "updated_at": ledger["updated_at"], "soccer_winner_scoring": "three_way_brier_half",
            "sports": {s: {phase: game_metrics([g for g in games if g["sport"] == s], phase)
                            for phase in ("first", "last")} for s in sports},
            "clv": {s: closing_metrics([b for b in bets if s == "all" or b["sport"] == s])
                    for s in ["all", *sports]}}


def summary(ledger):
    aside = [(name, b) for k, name in (("bets", "price"), ("early", "early"), ("wind", "wind"), ("prop_bets", "prop_price")) for b in ledger.get(k) or [] if b.get("held")]
    windy = [b for b in ledger.get("wind") or [] if not b.get("held")]
    bets, early, prop_bets = ([b for b in ledger.get(k) or [] if not b.get("held")] for k in ("bets", "early", "prop_bets"))
    public = ("sport", "matchup", "start_utc", "market", "side", "line", "price", "book", "ev", "status", "score", "flagged_at", "close", "rule_version", "exact_others", "interp_others")
    prop_public = ("sport", "matchup", "start_utc", "player", "team", "stat", "side", "line", "price", "book", "ev", "status", "result", "flagged_at", "close", "rule_version", "others")
    versions = sorted({b.get("rule_version") or LEGACY_RULE_VERSION for b in bets})
    return {
        "rule_version": RULE_VERSION,
        "kinds": {**(ledger.get("kinds") or {}), **{k: {**((ledger.get("kinds") or {}).get(k) or {}), "status": "retired"} for k in sorted(RETIRED)}},
        "aside": {"by_kind": {k: {**stats(x), "open": sum(b["status"] == "open" for b in x), "why": x[-1].get("why") or "paused"}
                              for k in sorted({f"{n}:{b['sport']}" for n, b in aside}) for x in [[b for n, b in aside if f"{n}:{b['sport']}" == k]]},
                  "latest": [{**{f: b.get(f) for f in dict.fromkeys(public + prop_public + ("why", "open", "ours"))}, "kind": n, "beat_close": beat_close(b) if b["status"] != "open" else None} for n, b in reversed(aside[-500:])]},
        "started_at": ledger.setdefault("started_at", ledger["updated_at"]),
        "open": sum(b["status"] == "open" for b in bets),
        "all": stats(bets),
        "by_sport": {s: stats([b for b in bets if b["sport"] == s]) for s in sorted({b["sport"] for b in bets})},
        "by_version": {v: stats([b for b in bets if (b.get("rule_version") or LEGACY_RULE_VERSION) == v]) for v in versions},
        "latest": [{**{k: b.get(k) for k in public}, "rule_version": b.get("rule_version") or LEGACY_RULE_VERSION,
                    "beat_close": beat_close(b) if b["status"] != "open" else None} for b in reversed(bets[-500:])],
        "early": {**stats(early), "open": sum(b["status"] == "open" for b in early),
                  "latest": [{**{k: b.get(k) for k in public if k not in ("ev", "exact_others", "interp_others")},
                              "open": b["open"], "ours": b["ours"],
                              "beat_close": beat_close(b) if b["status"] != "open" else None} for b in reversed(early[-500:])]},
        "wind": {**stats(windy), "open": sum(b["status"] == "open" for b in windy), "stopped": wind_stopped(ledger.get("wind")),
                 "latest": [{**{k: b.get(k) for k in public if k not in ("ev", "exact_others", "interp_others")}, "wind": b["wind"], "beat_close": beat_close(b) if b["status"] != "open" else None} for b in reversed(windy[-500:])]},
        "props": {
            "open": sum(b["status"] == "open" for b in prop_bets),
            "all": stats(prop_bets),
            "by_sport": {s: stats([b for b in prop_bets if b["sport"] == s]) for s in sorted({b["sport"] for b in prop_bets})},
            "latest": [{**{k: b.get(k) for k in prop_public}, "beat_close": beat_prop_close(b) if b["status"] != "open" else None} for b in reversed(prop_bets[-500:])],
        },
    }


def moment(game, now):
    """Fair prices, the model's view and injury news at one point in time. a=away/over, line is the home or total line."""
    fair = {}
    for m in game.get("markets") or []:
        rs = rows(m)
        if rs:
            lines = [r[1] for r in rs]
            line = max(sorted(set(lines)), key=lines.count)
            same = [r for r in rs if r[1] == line]
            fair[m["market"]] = {"line": None if m["market"] == "moneyline" else line,
                                 "p_a": round(logit_mean([r[2] for r in same], [book_weight_for(r[0]) for r in same]), 4)}
    p = game.get("proj") or {}
    news = [c["text"] for c in game.get("context_chips") or [] if c.get("kind") in ("injury", "goalie", "pitcher")] + [str(x) for x in game.get("drivers") or [] if str(x).startswith(("OUT", "Q:", "G:", "SP:"))]
    return {"t": now.isoformat(timespec="seconds"), "fair": fair, "news": news, "data": game.get("data_quality_badge"),
            "model": {k: round(p[k], 3) for k in ("margin_home", "total", "home_win_prob") if isinstance(p.get(k), (int, float))}}


def save_prices(dash, folder, now):
    """Pregame prices, one file per game day: every book's latest quotes, plus a history of each change.

    The history is what lets us test the model against earlier lines and see how fast prices react to news.
    """
    days = {}
    for g in dash.get("slate") or []:
        markets = {m["market"]: m["books"] for m in g.get("markets") or [] if m.get("books")}
        if g["sport"] != "ncaab" and pregame(g, now) and markets:      # over a hundred basketball games a day would bloat the history
            days.setdefault(when(g["start_utc"]).astimezone(ET).date().isoformat(), {})[f"{g['sport']}:{g['event_id']}"] = {
                "away": g["away"]["abbr"], "home": g["home"]["abbr"], "start_utc": g["start_utc"],
                "captured_at": now.isoformat(timespec="seconds"), "markets": markets, "now": moment(g, now)}
    for day, found in days.items():
        path = folder / f"{day}.json"
        old = json.loads(path.read_text()) if path.exists() else {}
        for key, game in found.items():
            history = (old.get(key) or {}).get("history") or []
            if game["now"]["fair"] and (not history or any(history[-1][k] != game["now"][k] for k in ("fair", "model", "news"))):
                history = history + [game["now"]]
            game["history"] = history
            del game["now"]
        write(path, {**old, **found}, indent=None)


def write(path, value, indent=1):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=indent) + "\n")
    os.replace(tmp, path)


def _load_optional_json(path: Path | None):
    if path and path.exists():
        try:
            return json.loads(path.read_text())
        except ValueError:
            return None
    return None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dashboard", type=Path, required=True)
    ap.add_argument("--data-dir", type=Path, required=True)
    ap.add_argument("--props", type=Path, help="optional props.json for player-prop price watch")
    ap.add_argument("--prop-results", type=Path, help="optional prop_results.json for grading prop price flags")
    ap.add_argument("--outbox", type=Path, help="where to leave new flags for alerts.py")
    args = ap.parse_args(argv)
    now = datetime.now(timezone.utc)
    dash = json.loads(args.dashboard.read_text())
    path = args.data_dir / "price_watch.json"
    ledger = json.loads(path.read_text()) if path.exists() else {"bets": []}   # a damaged ledger stops here, never overwritten
    restore(ledger)
    props_board = _load_optional_json(args.props or (args.data_dir / "props.json"))
    prop_results = _load_optional_json(args.prop_results or (args.data_dir / "prop_results.json"))
    ahead = _load_optional_json(args.data_dir / "college_ahead.json") or {}
    fresh = when(ahead.get("checked_at")) and now - when(ahead["checked_at"]) < timedelta(minutes=20)      # only at prices we have just seen
    before, early_before, wind_before = len(ledger["bets"]), len(ledger.get("early") or []), len(ledger.get("wind") or [])
    dash["price_watch"] = summary(update(ledger, dash, now, props_board=props_board, prop_results=prop_results, ahead=ahead.get("games") if fresh else None))
    ledger.setdefault("performance_since", now.isoformat(timespec="seconds"))
    update_games(ledger, dash, now)
    dash["performance"] = performance(ledger)
    alerts_on = os.environ.get("ALERTS_ON") == "true"
    welcome = alerts_on and not ledger.get("alerts_on")
    ledger["alerts_on"] = alerts_on
    save_prices(dash, args.data_dir / "prices", now)
    write(path, ledger)
    write(args.dashboard, dash, indent=2)
    if args.outbox:   # written last, so an alert is only sent for a flag that was saved
        write(args.outbox, {"flags": [b for b in ledger["bets"][before:] + ledger["early"][early_before:] + ledger["wind"][wind_before:] if not b.get("held")], "welcome": welcome})
    s = dash["price_watch"]
    ps = s.get("props") or {}
    print(f"Price watch ({RULE_VERSION}): {s['open']} open, {s['all']['graded']} graded | props: {ps.get('open', 0)} open, {(ps.get('all') or {}).get('graded', 0)} graded")


if __name__ == "__main__":
    main()
