"""Log and grade every "price to watch" automatically, and keep a pregame price history.

Runs after the dashboard is generated. Reads and writes plain JSON on the model-data branch, so the record
survives cache loss. Rules match priceWatch() in app.js:

- At least two other books at the same line, fair price = logit mean of their no-vig prices.
- One side per game and market, the biggest gap. 1-5% better than fair, decimal odds up to 3.
- The first flagged price is the one graded. It is never replaced by a later, better or worse one.
"""
from __future__ import annotations

import argparse
import json
import math
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

# Early NBA totals (research/early_lines.py): our total at least this far from the opening total, bet at the opening number.
# The edge was gone by the close, so a book must still offer the opening number, or up to a point better, at -115 or better.
EARLY_GAP, EARLY_BETTER, EARLY_PRICE = 3.65, 1.0, -115
MIN_EV, MAX_EV, MAX_DEC, MIN_OTHERS = 0.01, 0.05, 3.0, 2
NO_PLAYS = ("ncaaf", "ncaab", "soccer", "ufc")   # no price plays here: college was too rare and unproven (research/college_prices.py), and soccer and UFC were never tested
VOID_AFTER_DAYS = 9          # results are published for 10 days
ET = ZoneInfo("America/New_York")


def dec(price):
    if not isinstance(price, (int, float)) or abs(price) < 100:
        return None
    return 1 + (price / 100 if price > 0 else 100 / -price)


def when(ts):
    try:
        t = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def rows(market):
    """Usable two-sided quotes: (book, b-side line, no-vig a-side probability, quote)."""
    out = []
    for q in market.get("books") or []:
        a, b = dec((q.get("a") or {}).get("price")), dec((q.get("b") or {}).get("price"))
        if not a or not b or q.get("stale"):
            continue
        total = 1 / a + 1 / b
        if 1 <= total <= 1.12:
            out.append((q["book"], 0 if market["market"] == "moneyline" else q["b"]["line"], 1 / a / total, q))
    return out


def logit_mean(ps):
    z = sum(math.log(p / (1 - p)) for p in ps) / len(ps)
    return 1 / (1 + math.exp(-z))


def pregame(game, now):
    start = when(game.get("start_utc"))
    return bool(start and start > now and not game.get("carried_snapshot") and not game.get("result")
                and not any(x in str(game.get("status", "")).upper() for x in ("CANCEL", "POSTPON", "FINAL", "SUSPEND", "IN_PROGRESS")))


def find(game):
    out = []
    if game.get("sport") in NO_PLAYS:
        return out
    for m in game.get("markets") or []:
        rs, best = rows(m), None
        for r in rs:
            others = [x[2] for x in rs if x is not r and x[1] == r[1]]
            if len(others) < MIN_OTHERS:
                continue
            pa = logit_mean(others)
            for k, p in (("a", pa), ("b", 1 - pa)):
                quote = r[3][k]
                ev = p * dec(quote["price"]) - 1
                if best is None or ev > best["ev"]:
                    best = {"market": m["market"], "side": m["side_labels"][k], "k": k, "price": quote["price"], "ev": ev,
                            "line": None if m["market"] == "moneyline" else quote["line"], "book": r[0], "p": p, "others": len(others)}
        if best and MIN_EV <= best["ev"] <= MAX_EV and dec(best["price"]) <= MAX_DEC:
            out.append(best)
    return out


def find_early(game):
    """At most one early total for an NBA game. Same rule as earlyTotal() in app.js."""
    opened, ours = (game.get("movement") or {}).get("total_open"), (game.get("proj") or {}).get("total")
    if game["sport"] != "nba" or not finite(opened) or not finite(ours) or abs(ours - opened) < EARLY_GAP or game.get("data_quality_badge") != "good":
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
            "book": book, "open": opened, "ours": round(ours, 1)}


def latest_fair(game, bet):
    """Current fair number for the bet's side: at the bet's own line if two books still offer it, else at the most common line."""
    m = next((x for x in game.get("markets") or [] if x["market"] == bet["market"]), None)
    rs = rows(m) if m else []
    if len(rs) < 2:
        return None
    side_line = lambda r: None if bet["market"] == "moneyline" else r[3][bet["k"]]["line"]
    lines = [side_line(r) for r in rs]
    line = bet["line"] if lines.count(bet["line"]) >= 2 else max(set(lines), key=lines.count)
    ps = [r[2] for r, ln in zip(rs, lines) if ln == line]
    if len(ps) < 2:
        return None
    pa = logit_mean(ps)
    return {"line": line, "p": round(pa if bet["k"] == "a" else 1 - pa, 4), "books": len(ps)}


def grade(bet, game):
    r = game.get("result") or {}
    h, a = r.get("home_score"), r.get("away_score")
    if h is None or a is None:
        return None
    if bet["market"] == "total":
        diff = (h + a - bet["line"]) * (1 if bet["k"] == "a" else -1)
    else:
        diff = (h - a) * (1 if bet["k"] == "b" else -1) + (bet["line"] or 0)
    return "W" if diff > 0 else "L" if diff < 0 else "P"


def beat_close(bet):
    c = bet.get("close")
    if not c:
        return None
    if bet["market"] != "moneyline" and c["line"] != bet["line"]:
        better = bet["line"] - c["line"]
        return better < 0 if bet["market"] == "total" and bet["k"] == "a" else better > 0
    return c["p"] * dec(bet["price"]) > 1


def update(ledger, dash, now):
    bets = ledger["bets"] = [b for b in ledger.get("bets") or [] if b["sport"] not in NO_PLAYS or b["status"] != "open"]
    slate = dash.get("slate") or []
    key = lambda g: f"{g['sport']}:{g['event_id']}"
    games = {key(g): g for g in [*(dash.get("recent") or []), *slate]}
    logged = {(b["game"], b["market"]) for b in bets}
    for g in slate:
        if not pregame(g, now):
            continue
        for f in find(g):
            if (key(g), f["market"]) in logged:
                continue
            bets.append({"game": key(g), "sport": g["sport"], "matchup": f"{g['away']['abbr']} @ {g['home']['abbr']}",
                         "start_utc": g["start_utc"], "flagged_at": now.isoformat(timespec="seconds"),
                         **{**f, "ev": round(f["ev"], 4), "p": round(f["p"], 4)}, "status": "open", "close": None})
    early = ledger.setdefault("early", [])       # kept apart, so each kind of play has its own record
    taken = {b["game"] for b in early}
    for g in slate:
        f = find_early(g) if pregame(g, now) and key(g) not in taken else None
        if f:
            early.append({"game": key(g), "sport": g["sport"], "matchup": f"{g['away']['abbr']} @ {g['home']['abbr']}", "start_utc": g["start_utc"],
                          "flagged_at": now.isoformat(timespec="seconds"), **f, "status": "open", "close": None})
    for b in [*bets, *early]:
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
    ledger["updated_at"] = now.isoformat(timespec="seconds")
    return ledger


def stats(bets):
    done = [b for b in bets if b["status"] in ("W", "L", "P")]
    risked = [b for b in done if b["status"] != "P"]
    profit = sum(dec(b["price"]) - 1 if b["status"] == "W" else -1 for b in risked)
    closes = [x for x in map(beat_close, done) if x is not None]
    return {"graded": len(done), "w": sum(b["status"] == "W" for b in done), "l": sum(b["status"] == "L" for b in done),
            "p": sum(b["status"] == "P" for b in done), "units": round(profit, 2), "roi": round(profit / len(risked), 4) if risked else None,
            "beat_close": sum(closes), "close_n": len(closes)}


def finite(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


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
    return {"captured_at": captured.isoformat(), "margin": p["margin_home"], "total": p["total"],
            "win": win, "draw": (m.get("moneyline", {}).get("model") or {}).get("prob_draw"), "spread": consensus("spread").get("line"),
            "total_line": consensus("total").get("line"), "market_win": consensus("moneyline").get("fair_prob_b")}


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
        for metric, model, market, actual in (("spread", p["margin"], -p["spread"] if finite(p["spread"]) else None, margin),
                                               ("total", p["total"], p["total_line"], total),
                                               ("winner", p["win"], p["market_win"], int(margin > 0) if margin or finite(p.get("draw")) else None)):
            if not all(finite(x) for x in (model, market, actual)):
                continue
            r = out[metric]
            r["n"] += 1
            if metric == "winner":
                r["model_error"] += (model-actual)**2
                r["market_error"] += (market-actual)**2
                gap, truth = model-.5, actual-.5
                if finite(p.get("draw")):     # three-way: our pick is the likeliest of home, draw and away
                    pick = max((model, 1), (p["draw"], 0), (1-model-p["draw"], -1))[1]
                    gap, truth = 1, 1 if pick == (margin > 0) - (margin < 0) else -1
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
    return {"since": ledger.get("performance_since"), "updated_at": ledger["updated_at"],
            "sports": {s: {phase: game_metrics([g for g in games if g["sport"] == s], phase)
                            for phase in ("first", "last")} for s in sports},
            "clv": {s: closing_metrics([b for b in bets if s == "all" or b["sport"] == s])
                    for s in ["all", *sports]}}


def summary(ledger):
    bets = ledger["bets"]
    early = ledger.get("early") or []
    public = ("sport", "matchup", "start_utc", "market", "side", "line", "price", "book", "ev", "status", "score", "flagged_at", "close")
    return {"started_at": ledger.setdefault("started_at", ledger["updated_at"]), "open": sum(b["status"] == "open" for b in bets),
            "all": stats(bets), "by_sport": {s: stats([b for b in bets if b["sport"] == s]) for s in sorted({b["sport"] for b in bets})},
            "latest": [{**{k: b.get(k) for k in public}, "beat_close": beat_close(b) if b["status"] != "open" else None} for b in reversed(bets[-150:])],
            "early": {**stats(early), "open": sum(b["status"] == "open" for b in early),
                      "latest": [{**{k: b.get(k) for k in public if k != "ev"}, "open": b["open"], "ours": b["ours"], "beat_close": beat_close(b) if b["status"] != "open" else None} for b in reversed(early[-150:])]}}


def moment(game, now):
    """Fair prices, the model's view and injury news at one point in time. a=away/over, line is the home or total line."""
    fair = {}
    for m in game.get("markets") or []:
        rs = rows(m)
        if rs:
            lines = [r[1] for r in rs]
            line = max(sorted(set(lines)), key=lines.count)
            fair[m["market"]] = {"line": None if m["market"] == "moneyline" else line, "p_a": round(logit_mean([r[2] for r in rs if r[1] == line]), 4)}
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


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dashboard", type=Path, required=True)
    ap.add_argument("--data-dir", type=Path, required=True)
    ap.add_argument("--outbox", type=Path, help="where to leave new flags for alerts.py")
    args = ap.parse_args(argv)
    now = datetime.now(timezone.utc)
    dash = json.loads(args.dashboard.read_text())
    path = args.data_dir / "price_watch.json"
    ledger = json.loads(path.read_text()) if path.exists() else {"bets": []}   # a damaged ledger stops here, never overwritten
    before, early_before = len(ledger["bets"]), len(ledger.get("early") or [])
    dash["price_watch"] = summary(update(ledger, dash, now))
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
        write(args.outbox, {"flags": ledger["bets"][before:] + ledger["early"][early_before:], "welcome": welcome})
    s = dash["price_watch"]
    print(f"Price watch: {s['open']} open, {s['all']['graded']} graded")


if __name__ == "__main__":
    main()

