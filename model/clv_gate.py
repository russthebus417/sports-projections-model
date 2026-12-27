"""Judge each kind of play by what it was worth at the closing price, and pause the kinds that keep losing.

Value = our posted price against the last fair price before the start: +2% means the bet was worth 2% more than it cost.
It settles down far sooner than wins and losses do. A kind is paused once it has MIN_PLAYS closed plays over MIN_DAYS game
days and its average is more than Z standard errors below zero, counting each day as one lump because plays on a day move
together. Chosen by simulation before any kind was judged (Dec 27, 2026): a kind losing 1% or more is caught in about a
week, one worth +0.5% is paused less than 1% of the time, and one worth exactly nothing about 1 time in 5.
Paused plays are still recorded out of sight. The kind returns after another MIN_PLAYS and MIN_DAYS averaging above zero.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

MIN_PLAYS, MIN_DAYS, Z = 100, 7, 2.0
ET = ZoneInfo("America/New_York")
POINTS_SD = {"nfl": (13.5, 13.5), "nba": (14.5, 19.5), "nhl": (2.4, 2.1), "mlb": (3.1, 3.2), "ncaaf": (16.0, 16.0), "ncaab": (11.5, 17.0), "soccer": (1.75, 1.65)}      # spread, total


def when(ts):
    try:
        t = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def dec(price):
    return 1 + (price / 100 if price > 0 else 100 / -price) if isinstance(price, (int, float)) and abs(price) >= 100 else None


def last_hour(at, entry, start) -> bool:
    at, entry, start = when(at), when(entry), when(start)
    return bool(at and entry and start and entry < at < start and start - at <= timedelta(minutes=60))


def alphas() -> dict:
    from models.nba_props import ALPHA
    return {**{("nba", k): v for k, v in ALPHA.items()}, ("nhl", "sog"): json.loads((Path(__file__).parent / "models" / "skill_props_params.json").read_text())["nhl"]["sog"]["alpha"]}


def prop_value(sport: str, t: dict, start, alpha: dict) -> float | None:
    """If the line moved, find the average result the closing price implies, then price our own line with it."""
    from models.nba_props import prob_over
    c, d, a = t.get("close") or {}, dec(t.get("price")), alpha.get((sport, t.get("stat")))
    if not d or not c.get("p") or not 0 < c["p"] < 1 or not last_hour(c.get("at"), t.get("entry"), start):
        return None
    p = c["p"]
    if c["line"] != t["line"]:
        if not a:
            return None
        over, lo, hi = p if t["side"] == "over" else 1 - p, 0.01, 200.0
        for _ in range(50):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if prob_over(mid, a, c["line"]) < over else (lo, mid)
        over = prob_over((lo + hi) / 2, a, t["line"]); p = over if t["side"] == "over" else 1 - over
    return p * d - 1


def game_value(b: dict) -> float | None:
    from statistics import NormalDist
    c, d, N = b.get("close") or {}, dec(b.get("price")), NormalDist()
    if not d or not c.get("p") or not 0 < c["p"] < 1 or not last_hour(c.get("captured_at"), b.get("flagged_at"), b.get("start_utc")):
        return None
    p = c["p"]
    if b["market"] != "moneyline" and c["line"] != b["line"]:
        sd = POINTS_SD.get(b["sport"])
        if not sd:
            return None
        better = (c["line"] - b["line"]) if b["market"] == "total" and b["side"] == "over" else (b["line"] - c["line"])
        p = N.cdf(N.inv_cdf(p) + better / sd[b["market"] == "total"])
    return p * d - 1


def judge(plays: list[tuple]) -> dict:
    """plays: (game day, value). Replayed a day at a time, so the answer never depends on when it was last worked out."""
    by = {}
    for day, v in plays:
        by.setdefault(day, []).append(v)
    paused, since, days = False, None, []
    for day in sorted(by):
        days.append(by[day]); n, total = sum(map(len, days)), sum(map(sum, days))
        if n < MIN_PLAYS or len(days) < MIN_DAYS:
            continue
        mean, k = total / n, len(days)
        se = math.sqrt(sum((sum(x) - mean * len(x)) ** 2 for x in days) * k / (k - 1)) / n
        if (mean + Z * se < 0) if not paused else (mean > 0):
            paused, since, days = not paused, day, []      # either way, the next decision starts from fresh plays
    n = len(plays); k = sum(map(len, days))
    return {"status": "paused" if paused else "learning" if since is None and (n < MIN_PLAYS or len(by) < MIN_DAYS) else "on", "n": n, "days": len(by), "avg": round(sum(v for _, v in plays) / n, 4) if n else None,
            "since": since, "next": [k, len(days)], "need": [MIN_PLAYS, MIN_DAYS]}


def day_of(start) -> str:
    return when(start).astimezone(ET).date().isoformat()


def prop_kinds(saved: dict) -> dict:
    """{"nba:pts": report}. Paused plays count too, or a kind could never earn its way back."""
    alpha, out = alphas(), {}
    for box in ("posted", "paused_plays"):
        for key, g in (saved.get(box) or {}).items():
            sport = key.split(":")[0]
            for t in g["plays"]:
                v = prop_value(sport, t, g["start"], alpha) if t.get("status") in ("W", "L", "P") else None
                if v is not None:
                    out.setdefault(f"{sport}:{t['stat']}", []).append((day_of(g["start"]), v))
    return {k: judge(v) for k, v in sorted(out.items())}


def watch_kinds(ledger: dict) -> dict:
    out = {}
    for name, bets in (("price", ledger.get("bets")), ("early", ledger.get("early"))):
        for b in bets or []:
            v = game_value(b) if b.get("status") in ("W", "L", "P") else None
            if v is not None:
                out.setdefault(f"{name}:{b['sport']}", []).append((day_of(b["start_utc"]), v))
    alpha = alphas() if ledger.get("prop_bets") else {}
    for b in ledger.get("prop_bets") or []:
        c = b.get("close") or {}
        v = prop_value(b["sport"], {**b, "entry": b["flagged_at"], "close": {**c, "at": c.get("captured_at")}}, b["start_utc"], alpha) if b.get("status") in ("W", "L", "P") else None
        if v is not None:
            out.setdefault(f"prop_price:{b['sport']}", []).append((day_of(b["start_utc"]), v))
    return {k: judge(v) for k, v in sorted(out.items())}


def paused(kinds: dict) -> set:
    return {k for k, r in (kinds or {}).items() if r["status"] == "paused"}
