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

MIN_EV, MAX_EV, MAX_DEC, MIN_OTHERS = 0.01, 0.05, 3.0, 2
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
    return bool(start and start > now and not game.get("carried_snapshot") and not game.get("result"))


def find(game):
    out = []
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


def latest_fair(game, bet):
    """Current fair number for the bet's side: at the bet's own line if two books still offer it, else at the most common line."""
    m = next((x for x in game.get("markets") or [] if x["market"] == bet["market"]), None)
    rs = rows(m) if m else []
    if not rs:
        return None
    side_line = lambda r: None if bet["market"] == "moneyline" else r[3][bet["k"]]["line"]
    lines = [side_line(r) for r in rs]
    line = bet["line"] if lines.count(bet["line"]) >= 2 else max(set(lines), key=lines.count)
    pa = logit_mean([r[2] for r, ln in zip(rs, lines) if ln == line])
    return {"line": line, "p": round(pa if bet["k"] == "a" else 1 - pa, 4)}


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
    bets = ledger.setdefault("bets", [])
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
    for b in bets:
        if b["status"] != "open":
            continue
        g, start = games.get(b["game"]), when(b["start_utc"])
        if g and when(g.get("start_utc")):
            b["start_utc"], start = g["start_utc"], when(g["start_utc"])   # postponed or moved
        if g and pregame(g, now):
            b["close"] = latest_fair(g, b) or b["close"]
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


def summary(ledger):
    bets = ledger["bets"]
    public = ("sport", "matchup", "start_utc", "market", "side", "line", "price", "book", "ev", "status", "score")
    return {"started_at": ledger.setdefault("started_at", ledger["updated_at"]), "open": sum(b["status"] == "open" for b in bets),
            "all": stats(bets), "by_sport": {s: stats([b for b in bets if b["sport"] == s]) for s in sorted({b["sport"] for b in bets})},
            "latest": [{**{k: b.get(k) for k in public}, "beat_close": beat_close(b) if b["status"] != "open" else None} for b in reversed(bets[-30:])]}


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
        if pregame(g, now) and markets:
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
    before = len(ledger["bets"])
    dash["price_watch"] = summary(update(ledger, dash, now))
    alerts_on = os.environ.get("ALERTS_ON") == "true"
    welcome = alerts_on and not ledger.get("alerts_on")
    ledger["alerts_on"] = alerts_on
    save_prices(dash, args.data_dir / "prices", now)
    write(path, ledger)
    write(args.dashboard, dash, indent=2)
    if args.outbox:   # written last, so an alert is only sent for a flag that was saved
        write(args.outbox, {"flags": ledger["bets"][before:], "welcome": welcome})
    s = dash["price_watch"]
    print(f"Price watch: {s['open']} open, {s['all']['graded']} graded")


if __name__ == "__main__":
    main()
