"""Builds the daily email from what the site already published. It sends nothing and never sees an address: the sender fills in {{unsubscribe}} and {{address}}.

    python daily_email.py --data DIR --out DIR [--leaders leaders.json]
"""
from __future__ import annotations

import argparse
import html
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from price_watch import ET, dec, when

SITE = "https://russthebus417.github.io/sports-projections-model/"
NAMES = {"nfl": "NFL", "nba": "NBA", "nhl": "NHL", "mlb": "MLB", "ncaaf": "College football", "ncaab": "College basketball", "soccer": "Soccer", "ufc": "UFC"}
STATS = {"pts": "points", "reb": "rebounds", "ast": "assists", "pra": "points + rebounds + assists", "fg3m": "threes", "sog": "shots on goal"}
PICKS, GAMES, LEADERS = 5, 4, 5
WATCH = ("nfl", "nba", "nhl", "mlb", "ncaaf", "ncaab")


def day_of(v): t = when(v); return t.astimezone(ET).date() if t else None
def clock(v): return when(v).astimezone(ET).strftime("%I:%M %p").lstrip("0") + " ET"
def num(v): return f"{v:g}"
def signed(v): return f"+{num(v)}" if v > 0 else num(v)


def prop(t): return {"sport": t["sport"], "pick": f"{t['player']} {t['side']} {num(t['line'])} {STATS.get(t['stat'], t['stat'])}", "game": f"{t['away']} at {t['home']}", "price": t["price"], "book": t["book"], "start": t["start"], "kind": "Top 5"}


def bet(b):
    line = "to win" if b["market"] == "moneyline" else num(b["line"]) if b["market"] == "total" else signed(b["line"])
    return {"sport": b["sport"], "pick": f"{str(b['side']).title() if b['market'] == 'total' else b['side']} {line}", "game": b["matchup"].replace(" @ ", " at "), "price": b["price"], "book": b["book"], "start": b["start_utc"], "kind": "Better price"}


def picks(five: dict, ledger: dict, now: datetime) -> list[dict]:
    """Today's locked Top 5 picks first, then better prices still open. Nothing that has started, and nothing recorded out of sight."""
    today = now.astimezone(ET).date(); ahead = lambda x: when(x["start"]) and when(x["start"]) > now and day_of(x["start"]) == today
    top = [prop(t) for t in sorted(five.get("today") or [], key=lambda t: t.get("rank") or 9) if five.get("day") == today.isoformat() and not t.get("status")]
    price = [bet(b) for b in sorted(ledger.get("bets") or [], key=lambda b: -(b.get("ev") or 0)) if b.get("status") == "open" and not b.get("held") and (when(b.get("flagged_at")) or now) <= now]
    return [x for x in top + price if ahead(x)][:PICKS]


def share(record) -> float | None:
    """Part of games won. An overtime loss counts as a loss."""
    try: n = [int(x) for x in str(record).split("-")]
    except ValueError: return None
    return n[0] / sum(n) if len(n) >= 2 and sum(n) >= 5 else None


def best_games(slate: list, now: datetime) -> list[dict]:
    """Good teams in a game we expect to be close: half how much both have won, half how near our chances are to even. A viewing guide, not a pick."""
    out = []
    for c in slate:
        p, a, h = (c.get("proj") or {}).get("home_win_prob"), share(c["away"].get("record")), share(c["home"].get("record")); start = when(c.get("start_utc"))
        if c.get("sport") not in WATCH or p is None or a is None or h is None or c.get("result") or not start or start <= now or day_of(c["start_utc"]) != now.astimezone(ET).date(): continue
        if c["sport"] == "ncaab" and not (c["away"].get("rank") or c["home"].get("rank")): continue
        side = c["home"] if p >= .5 else c["away"]
        out.append({"sport": c["sport"], "score": (a + h) / 2 + 1 - 2 * abs(p - .5), "away": c["away"]["name"], "home": c["home"]["name"], "records": f"{c['away']['record']} vs {c['home']['record']}", "start": c["start_utc"], "say": "Toss-up" if abs(p - .5) < .02 else f"{side['abbr']} {max(p, 1 - p):.0%} to win"})
    return sorted(out, key=lambda x: -x["score"])[:GAMES]


def results(five: dict, ledger: dict, now: datetime) -> list[dict]:
    """Yesterday's games, wins and losses alike. One unit on each."""
    y = now.astimezone(ET).date() - timedelta(days=1); rows = []
    for name, got in (("Top 5 props", [(t.get("status"), t["price"]) for t in five.get("recent") or [] if day_of(t["start"]) == y]), ("Better prices", [(b.get("status"), b["price"]) for b in ledger.get("bets") or [] if day_of(b["start_utc"]) == y and not b.get("held")])):
        c = {k: sum(s == k for s, _ in got) for k in "WLP"}
        if sum(c.values()): rows.append({"name": name, "w": c["W"], "l": c["L"], "p": c["P"], "units": round(sum(dec(p) - 1 if s == "W" else -1 if s == "L" else 0 for s, p in got), 2)})
    return rows


def report(five: dict, ledger: dict, slate: list, leaders: list | None, now: datetime) -> dict:
    return {"day": now.astimezone(ET).strftime("%A, %B ") + str(now.astimezone(ET).day), "picks": picks(five, ledger, now), "games": best_games(slate, now), "results": results(five, ledger, now),
            "leaders": [{"name": r["username"], "record": f"{r['wins']}-{r['losses']}" + (f"-{r['pushes']}" if r.get("pushes") else ""), "units": float(r["net_units"])} for r in leaders or []][:LEADERS]}


NONE = {"picks": "Nothing has met our rules yet today. More can lock at 5:30 and 8:30 PM ET.", "games": "No games to feature today.", "results": "Nothing was graded yesterday.", "leaders": "No one has 10 graded picks this week yet."}
def odds(p): return f"+{p}" if p > 0 else str(p)
def units(v): return f"{v:+.2f} units"
def record(r): return f"{r['w']}-{r['l']}" + (f"-{r['p']}" if r["p"] else "")


def rows(r: dict) -> list[tuple[str, str, list[tuple[str, str, str]]]]:
    """Section, its note, and (main, small, right) lines. Both versions of the email are made from this."""
    return [("Top picks", "Prices were live when we saved them. Check yours before you bet, and skip it if it's worse." if r["picks"] else NONE["picks"], [(x["pick"], f"{NAMES.get(x['sport'], x['sport'])} · {x['game']} · {clock(x['start'])} · {x['kind']}", f"{odds(x['price'])} {x['book']}") for x in r["picks"]]),
            ("Best games to watch", "Good teams in games we expect to be close." if r["games"] else NONE["games"], [(f"{x['away']} at {x['home']}", f"{NAMES[x['sport']]} · {x['records']} · {clock(x['start'])}", x["say"]) for x in r["games"]]),
            ("Yesterday's results", "One unit on each. A day is too short to prove anything." if r["results"] else NONE["results"], [(x["name"], record(x), units(x["units"])) for x in r["results"]]),
            ("Club leaderboard", "This week, with at least 10 graded picks." if r["leaders"] else NONE["leaders"], [(f"{i}. {x['name']}", x["record"], units(x["units"])) for i, x in enumerate(r["leaders"], 1)])]


FOOT = "For information only. 21+. If betting stops being fun, call or text 1-800-MY-RESET, free and open 24/7."
WHY = "You get this because you turned on the daily email in your Degenerate Sports Club account."


def as_text(r: dict) -> str:
    out = [f"Degenerate Sports Club: {r['day']}", ""]
    for name, note, items in rows(r): out += [name.upper(), note, *[f"- {a} ({c})\n  {b}" for a, b, c in items], ""]
    return "\n".join([*out, SITE, "", FOOT, WHY, "Stop these emails: {{unsubscribe}}", "{{address}}"]) + "\n"


def as_html(r: dict) -> str:
    e = html.escape; font = "font-family:Arial,Helvetica,sans-serif;"; body = ""
    for name, note, items in rows(r):
        body += f'<tr><td style="padding:22px 20px 0;{font}"><h2 style="margin:0 0 4px;font-size:18px;color:#0c1530">{e(name)}</h2><p style="margin:0 0 6px;font-size:14px;line-height:20px;color:#55607a">{e(note)}</p>'
        if items: body += '<table role="presentation" width="100%" cellpadding="0" cellspacing="0">' + "".join(f'<tr><td style="padding:10px 8px 10px 0;border-top:1px solid #dfe4ee;{font}font-size:16px;line-height:21px;color:#0c1530"><b>{e(a)}</b><br><span style="font-size:13px;color:#55607a">{e(b)}</span></td><td align="right" valign="top" style="padding:10px 0;border-top:1px solid #dfe4ee;{font}font-size:14px;line-height:21px;color:#0c1530;white-space:nowrap">{e(c)}</td></tr>' for a, b, c in items) + "</table>"
        body += "</td></tr>"
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{e(subject(r))}</title></head><body style="margin:0;background:#eef1f6"><table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr><td align="center" style="padding:16px 8px">'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:600px;background:#ffffff"><tr><td style="padding:20px;background:#0c1530;{font}color:#ffffff"><b style="font-size:20px">Degenerate Sports Club</b><br><span style="font-size:14px;color:#c9d2e6">{e(r["day"])}</span></td></tr>{body}'
            f'<tr><td style="padding:24px 20px;{font}"><a href="{SITE}" style="display:inline-block;padding:12px 18px;background:#1f5fd0;color:#ffffff;text-decoration:none;font-size:16px;font-weight:bold">Open today\'s board</a></td></tr>'
            f'<tr><td style="padding:16px 20px 22px;border-top:1px solid #dfe4ee;{font}font-size:12px;line-height:18px;color:#55607a">{e(FOOT)}<br>{e(WHY)}<br><a href="{{{{unsubscribe}}}}" style="color:#1f5fd0">Stop these emails</a><br>{{{{address}}}}</td></tr></table></td></tr></table></body></html>\n')


def subject(r: dict) -> str:
    n = len(r["picks"]); return f"{r['day']}: " + (f"{n} pick{'s' if n != 1 else ''}" if n else "today's board") + (f" and {len(r['games'])} game{'s' if len(r['games']) != 1 else ''} to watch" if r["games"] else "")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(); ap.add_argument("--data", type=Path, required=True); ap.add_argument("--out", type=Path, required=True); ap.add_argument("--leaders", type=Path); ap.add_argument("--at", help="build it as of this time")
    a = ap.parse_args(argv); read = lambda n: json.loads((a.data / n).read_text()); now = when(a.at) if a.at else datetime.now(timezone.utc)
    r = report(read("daily_five.json"), read("price_watch.json"), read("dashboard.json").get("slate") or [], json.loads(a.leaders.read_text()) if a.leaders else None, now)
    a.out.mkdir(parents=True, exist_ok=True); (a.out / "daily_email.html").write_text(as_html(r)); (a.out / "daily_email.txt").write_text(as_text(r)); print(subject(r))


if __name__ == "__main__": main()
