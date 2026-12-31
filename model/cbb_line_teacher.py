"""Silent college basketball test: a spread adjustment learned from past closing lines AND past results, then run without tonight's line.

It changes no published number and makes no plays. Each game gets three numbers that are locked before tip and scored on the final:
live (the site's number, past lines included), test (our own number + the learned adjustment + past lines measured from that number)
and test_no_books (the same without past lines, for the day we lose the books). Study and limits: docs/cbb-line-teacher.md.

    python cbb_line_teacher.py --dashboard dashboard.json --past past_lines.json --ledger cbb_line_teacher.json --summary summary.json
"""
from __future__ import annotations

import argparse
import json
import math
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

import past_lines
from models import college_rating as C
from models import college_hoops as H

ET, VERSION = ZoneInfo("America/New_York"), "cbb_line_teacher_v1"
MODEL = Path(__file__).with_name("models") / "cbb_line_teacher.json"      # weights, and this season's replayed adjustments up to the start of the test
STATS = ("shoot", "tov", "orb", "line", "o_shoot", "o_tov", "o_orb", "o_line", "three", "three_share")
MIN_GAMES, MIN_DAYS = 400, 30      # nothing is judged before this
finite = past_lines.finite


def utc(v):
    try: t = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError: return None
    return t.astimezone(timezone.utc) if t.tzinfo else None


def last_played(games: pd.DataFrame, day: str) -> dict[str, str]:
    g = games[games["day"] < day]
    return pd.concat([g[["h", "day"]].rename(columns={"h": "t"}), g[["a", "day"]].rename(columns={"a": "t"})]).groupby("t")["day"].max().to_dict()


def features(r, home: str, away: str, neutral: bool, day: str, stats: dict, begin: dict | None, prior: dict, played: dict) -> dict[str, float]:
    """Everything known that morning, home minus away. No line, price or prop is read. NaN where a team has no season stats yet."""
    side = {}
    for s, z in (("h", home), ("a", away)):
        old = prior["m"].get(z, prior["m"][C.OTHER]); q = stats.get(z) or {}
        side[s] = {"shift": r.shift(z), "n": r.games.get(z, 0), "rest": min(14, (pd.Timestamp(day) - pd.Timestamp(played[z])).days) if z in played else 14,
                   **{k: getattr(r, k).get(z, getattr(r, k)[C.OTHER]) for k in "ODPmt"}, "prior": old, "begin": (begin or {}).get(z, old), **{"s_" + k: q.get(k, math.nan) for k in STATS}}
    h, a = side["h"], side["a"]; base = r.predict(home, away, neutral)[0]; x = {"d_" + k: h[k] - a[k] for k in h}
    x.update({"f_" + k: v for k, v in zip(H.M_COLS, r.features(home, away, neutral)[0])})
    early = math.exp(-min(h["n"], a["n"]) / 6); march = float(day[5:7] in ("03", "04")); pace = h["P"] + a["P"]
    x.update(base=base, abs=base * abs(base) / 20, early=early); x.update({k + "_early": x[k] * early for k in ("d_prior", "d_begin", "d_m", "base", "d_O", "d_D")})
    x.update(mar=march, base_mar=base * march, base_neutral=base * bool(neutral), pace=pace, base_pace=base * pace / 5)
    return {k: float(v) for k, v in x.items()}


def adjust(x: dict[str, float], model: dict) -> float:
    """Points to add to our own margin."""
    return float(model["intercept"] + sum(w * ((x[k] if finite(x.get(k)) else mid) - mid) for k, (w, mid) in model["weights"].items()))


def own_rows(past: list, moved: dict[str, float]) -> list:
    """The books' earlier lines measured from the test's number: (line - our number) - adjustment. Games without a saved adjustment are left out."""
    return [[*r[:5], r[5] - moved[str(r[1]).split(":")[-1]], *r[6:]] for r in past if r[0] == "ncaab" and finite(r[5]) and str(r[1]).split(":")[-1] in moved]


def line_of(card: dict):
    v = next((m.get("consensus") or {} for m in card.get("markets") or [] if m.get("market") == "spread"), {}).get("line")
    return -float(v) if finite(v) else None


def record(ledger: dict, cards: list[dict], adjustments: dict[str, float], past: list, model: dict, now: datetime) -> dict:
    """Lock the first forecast before tip. The latest one before tip is kept beside it; neither can change afterwards."""
    games = ledger.setdefault("games", {}); ledger["version"] = VERSION; started = ledger.setdefault("since", now.isoformat(timespec="seconds"))
    moved = {**model["replayed"], **{k: v["first"]["adjustment"] for k, v in games.items()}}; rows = own_rows(past, moved)
    for c in cards:
        key = str(c.get("event_id")); start, seen = utc(c.get("start_utc")), utc(c.get("snapshot_captured_at")); live, own, line = (c.get("proj") or {}).get("margin_home"), past_lines.own(c, "margin"), line_of(c)
        if c.get("sport") != "ncaab" or key not in adjustments or c.get("carried_snapshot") or c.get("result") or not all(map(finite, (live, own))): continue
        if not start or not seen or not started or now >= start or seen >= start or now - seen > timedelta(hours=3): continue
        day = start.astimezone(ET).date().isoformat(); ids = c["team_ids"]; h, a = str(ids["home"]), str(ids["away"]); d = adjustments[key]
        books = past_lines.expect("ncaab", day, h, a, bool(c.get("neutral")), rows=[r for r in rows if r[2] < day]) or {}
        row = {"at": now.isoformat(timespec="seconds"), "live_at": seen.isoformat(timespec="seconds"), "adjustment": round(d, 3), "own": round(own, 2), "live": round(live, 2), "test_no_books": round(own + d, 2), "test": round(own + d + books.get("margin", 0.), 2), "line": line}
        g = games.get(key)
        if g is None: games[key] = {"day": day, "start_utc": start.isoformat(), "home": h, "away": a, "names": [c["away"].get("abbr"), c["home"].get("abbr")], "first": row, "last": row, "result": None}
        elif g["result"] is None and (g["home"], g["away"]) == (h, a): g.update(last=row, start_utc=start.isoformat(), day=day)
    return ledger


def grade(ledger: dict, finals: pd.DataFrame) -> dict:
    """Only an exact match on game and both teams settles a forecast."""
    done = {r.gid: r for r in finals.itertuples()}
    for k, g in (ledger.get("games") or {}).items():
        r = done.get(k)
        if g["result"] is None and r is not None and (str(r.h), str(r.a)) == (g["home"], g["away"]): g["result"] = [int(r.hs), int(r.as_)]
    return ledger


def summary(ledger: dict) -> dict:
    out = {"version": VERSION, "since": ledger.get("since"), "status": "collecting", "need": {"games": MIN_GAMES, "days": MIN_DAYS}, "recorded": len(ledger.get("games") or {}), "note": "Research only. Changes no published number and makes no plays."}
    for when in ("first", "last"):
        q = [(g["day"], g["result"][0] - g["result"][1], g[when]) for g in (ledger.get("games") or {}).values() if g["result"] and finite(g[when]["line"])]; s = {"games": len(q), "days": len({d for d, *_ in q})}
        if q:
            y = np.array([v for _, v, _ in q], float); f = {k: np.array([r[k] for *_, r in q], float) for k in ("own", "live", "test_no_books", "test", "line")}
            s["rmse"] = {k: round(float(np.sqrt(np.mean((y - v) ** 2))), 3) for k, v in f.items()}; s["to_line"] = {k: round(float(np.sqrt(np.mean((f["line"] - v) ** 2))), 3) for k, v in f.items() if k != "line"}
            for name, old, new in (("test_vs_live", "live", "test"), ("no_books_vs_own", "own", "test_no_books")):      # squared error saved; games on a day are resampled together
                t = pd.DataFrame({"d": [d for d, *_ in q], "g": (y - f[old]) ** 2 - (y - f[new]) ** 2}).groupby("d")["g"].agg(["sum", "count"]).values; i = np.random.default_rng(0).integers(0, len(t), (2000, len(t))); b = t[i].sum(1); lo, hi = np.percentile(b[:, 0] / b[:, 1], [5, 95])
                s[name] = {"gain": round(float(t[:, 0].sum() / t[:, 1].sum()), 3), "range90": [round(float(lo), 3), round(float(hi), 3)]}
        out[when] = s
    s = out["first"]
    if s["games"] >= MIN_GAMES and s["days"] >= MIN_DAYS: out["status"] = "ready to review: better" if s["test_vs_live"]["range90"][0] > 0 else "ready to review: not shown to be better"
    return out


def write(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp"); tmp.write_text(json.dumps(data, separators=(",", ":"), allow_nan=False)); tmp.replace(path)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    for k in ("dashboard", "past", "ledger", "summary"): ap.add_argument("--" + k, type=Path, required=True)
    a = ap.parse_args(argv); now = datetime.now(timezone.utc); today = now.astimezone(ET).date(); season = C.season_for("ncaab", today); model = json.loads(MODEL.read_text())
    if model["season"] != season: raise SystemExit(f"This test covers the {model['season']} season only")
    ledger = json.loads(a.ledger.read_text()) if a.ledger.exists() else {}      # an unreadable record stops here and stays as it is
    g = C.tidy("ncaab", C.read("ncaab", season, cache_seconds=3600)); grade(ledger, g)
    cards = [c for c in json.loads(a.dashboard.read_text()).get("slate") or [] if c.get("sport") == "ncaab" and utc(c.get("start_utc")) and utc(c["start_utc"]) > now and utc(c["start_utc"]).astimezone(ET).date() == today]; adjustments = {}
    if cards:
        import college, college_rosters
        day = today.isoformat(); begin = college_rosters.current(season); r = college.hoops_rating(season, g, day, begin); prior = H.load_state(); played = last_played(g, day)
        for c in cards:
            h, w = str(c["team_ids"]["home"]), str(c["team_ids"]["away"])
            if all(z in r.m and z in r.games for z in (h, w)): adjustments[str(c["event_id"])] = adjust(features(r, h, w, bool(c.get("neutral")), day, getattr(r, "stats", {}), begin, prior, played), model)
        record(ledger, cards, adjustments, past_lines.load(a.past), model, now)
    ledger.setdefault("games", {}); ledger["updated_at"] = now.isoformat(timespec="seconds"); s = summary(ledger); write(a.ledger, ledger); write(a.summary, {**s, "updated_at": ledger["updated_at"]})
    print(f"College basketball line test: {len(adjustments)} of {len(cards)} coming games, {s['recorded']} on record, {s['first']['games']} graded")


if __name__ == "__main__": main()
