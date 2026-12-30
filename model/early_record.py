"""What every line was when we first saw it, what our number was at that moment, and what both were at set times before the start.

Built to answer two questions research can't: could the opening number really have been bet, and does being early pay live? model/research/opens.py found that our
number beat the first posted line in past games, but the early-total rule has not worked live. Nothing here is a play.

    python early_record.py --dashboard dashboard.json --data-dir <model-data> --out early_lines.json
"""
from __future__ import annotations

import argparse
import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
STAGES = (24., 6., 2., 1., .5, 5 / 60)      # hours before the start; each keeps the first look at or after it
# Points between our number and the first line. From research/opens.py before any live result: these are watched, everything else is only recorded.
CUTS = {("nba", "total"): 5., ("ncaab", "total"): 3., ("ncaaf", "spread"): 3., ("ncaaf", "total"): 3.}
SPORTS = {"nba", "nfl", "nhl", "mlb", "ncaaf", "ncaab"}
NEAR = .5             # still "there" when the line is within half a point of where we first saw it
AGAIN = 3             # hours since our last look, at most, for a new line to count as one we saw appear
KEEP = 220            # days a finished game stays in the file
finite = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
dec = lambda p: (1 + (p / 100 if p > 0 else 100 / -p)) if finite(p) and abs(p) >= 100 else None


def when(ts):
    try: t = datetime.fromisoformat(str(ts).replace("Z", "+00:00")); return t if t.tzinfo else None
    except ValueError: return None


def look(c: dict, market: str) -> dict | None:
    """The usual line now as points toward the home team (or the total), our number, and the best price on our side at that line."""
    m = next((x for x in c.get("markets") or [] if x.get("market") == market), None); line = ((m or {}).get("consensus") or {}).get("line"); ours = (c.get("proj") or {}).get("total" if market == "total" else "margin_home")
    if not finite(line) or not finite(ours) or (market == "total" and line <= 0): return None
    home = line if market == "total" else -line; up = ours > home      # up: over, or the home side
    k = ("a" if up else "b") if market == "total" else ("b" if up else "a"); want = line if market == "total" else (line if up else -line)
    ps = [(dec((q.get(k) or {}).get("price")), q[k]["price"], q.get("book")) for q in m.get("books") or [] if not q.get("stale") and (q.get(k) or {}).get("line") == want and dec((q.get(k) or {}).get("price"))]
    best = max(ps, default=None); opened = (c.get("movement") or {}).get(f"{market}_open")
    return {"line": round(home, 2), "ours": round(ours, 2), **({"price": best[1], "book": best[2]} if best else {}), **({"open": round(opened if market == "total" else -opened, 2)} if finite(opened) else {})}


def cards(dash: dict, *more: dict) -> dict:
    out = {}
    for d in more:
        for c in d.get("games") or []: out[f"{c.get('sport')}:{c.get('event_id')}"] = c
    for c in dash.get("slate") or []: out[f"{c.get('sport')}:{c.get('event_id')}"] = c
    return {k: c for k, c in out.items() if c.get("sport") in SPORTS and when(c.get("start_utc"))}


def update(saved: dict, dash: dict, more: list[dict], now: datetime) -> dict:
    games = saved.setdefault("games", {}); saved.setdefault("since", now.isoformat(timespec="seconds")); stamp = now.isoformat(timespec="minutes"); live = cards(dash, *more)
    # "fresh": we looked shortly before and there was no line yet. A line that was already up may have been sitting there because nobody disagreed with it.
    before = when(saved.get("updated_at")); recent = bool(before and now - before <= timedelta(hours=AGAIN)); covered = set(saved.get("days") or []); day = lambda c: f"{c['sport']}:{when(c['start_utc']).astimezone(ET).date()}"
    for key, c in live.items():
        start = when(c["start_utc"]); left = (start - now).total_seconds() / 3600
        if left <= 0 or c.get("result") or c.get("carried_snapshot"): continue
        now_ = {m: x for m in ("spread", "total") if not (m == "spread" and c["sport"] in ("nhl", "mlb")) and (x := look(c, m))}      # a puck or run line never moves off 1.5
        known = key in games
        g = games.setdefault(key, {"sport": c["sport"], "away": c["away"]["abbr"], "home": c["home"]["abbr"], "first": {}, "at": {}}); g["start"] = start.isoformat()
        for m, x in now_.items(): g["first"].setdefault(m, {"t": stamp, "left": round(left, 1), "fresh": recent and (known or day(c) in covered), **x})
        if now_: g["last"] = {"t": stamp, **{m: [x["line"], x["ours"]] for m, x in now_.items()}}
        for h in STAGES:
            k = f"{h:.2g}"
            if left <= h and k not in g["at"] and now_: g["at"][k] = {"left": round(left, 2), **{m: [x["line"], x["ours"]] for m, x in now_.items()}}
    ends = {f"{c.get('sport')}:{c.get('event_id')}": c.get("result") or {} for box in ("recent", "slate") for c in dash.get(box) or []}
    for key, g in games.items():
        r = ends.get(key) or {}
        if "score" not in g and finite(r.get("home_score")) and finite(r.get("away_score")): g["score"] = [r["home_score"], r["away_score"]]
    saved["days"] = sorted({day(c) for c in live.values() if when(c["start_utc"]) > now})
    old = now - timedelta(days=KEEP); saved["games"] = {k: g for k, g in games.items() if when(g["start"]) > old and ("score" in g or when(g["start"]) > now - timedelta(days=10))}
    saved["updated_at"] = stamp; saved["watch"] = watch(saved["games"], now); saved["record"] = record(saved["games"]); return saved


def side(g: dict, market: str, up: bool) -> str:
    return ("Over" if up else "Under") if market == "total" else g["home" if up else "away"]


def watch(games: dict, now: datetime) -> list[dict]:
    """Coming games where we were far from the first line and it has hardly moved."""
    out = []
    for key, g in games.items():
        if when(g["start"]) <= now or "last" not in g or now - when(g["last"]["t"]) > timedelta(hours=3): continue
        for m, f in g["first"].items():
            cut = CUTS.get((g["sport"], m)); n = g["last"].get(m)
            if not cut or not n or abs(n[1] - n[0]) < cut or abs(f["ours"] - f["line"]) < cut or (n[1] > n[0]) != (f["ours"] > f["line"]) or abs(n[0] - f["line"]) > NEAR: continue
            if finite(f.get("open")) and abs(n[0] - f["open"]) > NEAR: continue      # it had already moved before we saw it
            up = n[1] > n[0]; out.append({"game": key, "sport": g["sport"], "away": g["away"], "home": g["home"], "start_utc": g["start"], "market": m, "side": side(g, m, up), "first": f["line"], "now": n[0], "ours": n[1], "gap": round(abs(n[1] - n[0]), 1), "seen": f["t"], "fresh": bool(f.get("fresh"))})
    return sorted(out, key=lambda x: (x["start_utc"], -x["gap"]))


def record(games: dict) -> dict:
    """Finished games past the cuts, at the first line we saw. "fresh" ones are lines we saw appear, the only fair test of being early."""
    out = {}
    for g in games.values():
        if "score" not in g: continue
        h, a = g["score"]
        for m, f in g["first"].items():
            cut = CUTS.get((g["sport"], m)); y = h + a if m == "total" else h - a; close = (g.get("last") or {}).get(m)
            if not cut or abs(f["ours"] - f["line"]) < cut: continue
            sg = 1 if f["ours"] > f["line"] else -1; d = (y - f["line"]) * sg; mv = (close[0] - f["line"]) * sg if close else None; pay = (dec(f.get("price")) or dec(-110)) - 1
            for k in (f"{g['sport']}:{m}", *([f"{g['sport']}:{m}:fresh"] if f.get("fresh") else [])):
                r = out.setdefault(k, {"w": 0, "l": 0, "p": 0, "units": 0., "toward": 0, "against": 0, "moved": 0., "n": 0}); r["w" if d > 0 else "l" if d < 0 else "p"] += 1; r["units"] = round(r["units"] + (pay if d > 0 else -1. if d < 0 else 0.), 3)
                if mv is not None: r["n"] += 1; r["toward"] += mv > 0; r["against"] += mv < 0; r["moved"] = round(r["moved"] + mv, 2)
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(); ap.add_argument("--dashboard", type=Path, required=True); ap.add_argument("--data-dir", type=Path, required=True); ap.add_argument("--out", type=Path, required=True); a = ap.parse_args(argv)
    read = lambda p: json.loads(p.read_text()) if p.exists() else {}
    more = []
    for n in ("ahead.json", "college_preview.json"):
        try: more.append(read(a.data_dir / n))
        except ValueError as e: print(f"WARNING: {n} not read: {e!r}")
    saved = json.loads(a.out.read_text()) if a.out.exists() else {}      # an unreadable record stops here and stays as it is
    saved = update(saved, json.loads(a.dashboard.read_text()), more, datetime.now(timezone.utc)); a.out.write_text(json.dumps(saved, separators=(",", ":")) + "\n")
    (a.data_dir / "early_watch.json").write_text(json.dumps({k: saved[k] for k in ("updated_at", "since", "watch", "record")}, separators=(",", ":")) + "\n")      # the small file the site reads
    print(f"First lines: {len(saved['games'])} games, {len(saved['watch'])} worth watching, record {({k: (r['w'], r['l']) for k, r in saved['record'].items()})}")


if __name__ == "__main__":
    main()
