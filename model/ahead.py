"""Forecasts for the days after today, so opening tomorrow's game shows real numbers. Writes ahead.json for the site.

Runs the same model as today's games, but in a throwaway database: nothing here is recorded, graded, alerted on or shown as a play. The
forecast that counts is still the last one made on game day, with that day's injuries, starters and prices."""
from __future__ import annotations
import argparse, json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import dashboard
import run
from automation_cycle import SPORTS, safe_export, valid_projection
from models import registry
from models.pipeline import finalize_slate
from storage import db

DAYS = {"nfl": 7}       # football lines are up all week; the others change too much to go further
USUAL, MINUTES, LONGEST = 2, 25, 300
# Most of tomorrow's basketball lines go up between 3 and 10 PM Eastern. In between the full checks above, look at just those games.
QUICK_MINUTES, QUICK_HOURS, QUICK = 8, range(15, 22), {"nba": 1}
DROP = ("line_history", "forecast_comparison", "calibrated_forecasts")       # today's-games extras


def due(saved: dict, today: date, now: datetime) -> bool:
    try: return saved.get("date") != today.isoformat() or now - datetime.fromisoformat(saved["checked_at"]) >= timedelta(minutes=MINUTES)
    except (KeyError, ValueError, TypeError): return True


def quick(at, now: datetime, minutes: int) -> bool:
    """Time for the short check? at: when these games were last looked at, by either kind of check."""
    try: return now.astimezone(dashboard.ET).hour in QUICK_HOURS and now - datetime.fromisoformat(at) >= timedelta(minutes=minutes)
    except (ValueError, TypeError): return False


def tidy(card: dict, now: datetime) -> dict:
    out = {k: v for k, v in card.items() if k not in DROP}
    return {**out, "alerts": [], "suspects": [], "top_tier": "none", "ahead": True, "total_probability_order": "under_over", "snapshot_captured_at": now.isoformat(timespec="seconds")}


def build(today: date, now: datetime, saved: dict, only: dict[str, int] | None = None) -> dict:
    """only: sport -> days ahead, for the short check. Every other game keeps its last forecast and time."""
    con = db.connect(":memory:"); done = set(); began = datetime.now(timezone.utc)
    for sport in only or SPORTS:
        for n in range(1, (only or DAYS).get(sport, USUAL) + 1):
            if (datetime.now(timezone.utc) - began).total_seconds() > LONGEST: break
            day = today + timedelta(days=n)
            if sport != "nfl": registry._ENGINE_CACHE.pop(sport, None)       # rest days and recent form are worked out from the day of the game
            try:
                got = run.collect(sport, day, False, con, provider="free", defer_store=True, pregame_only=True)
                run._persist_finalized_slate(con, got["game_results"], finalize_slate(got["game_results"], min_tier="watch")["paper_positions"]); done.add((sport, day.isoformat()))
            except Exception as e: print(f"WARNING: no {sport} look-ahead for {day}: {e!r}")
    cards = dashboard.build_dashboard((today + timedelta(days=1)).isoformat(), SPORTS, max(DAYS.values()), con=con)["slate"]; con.close()
    fresh = {(c["sport"], str(c["event_id"])): tidy(c, now) for c in cards if valid_projection(c)}
    day_of = lambda c: dashboard._et(c["start_utc"]).date().isoformat()
    for c in saved.get("games") or []:       # a feed that failed keeps its last forecast, with its own time on it
        if day_of(c) > today.isoformat() and (c["sport"], day_of(c)) not in done: fresh.setdefault((c["sport"], str(c["event_id"])), c)
    stamp = now.isoformat(timespec="seconds")
    return safe_export({"checked_at": saved["checked_at"] if only else stamp, "quick_at": stamp, "date": today.isoformat(), "games": sorted(fresh.values(), key=lambda c: c["start_utc"])})


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(); ap.add_argument("--dashboard", type=Path, required=True); ap.add_argument("--out", type=Path, required=True); a = ap.parse_args(argv)
    today = date.fromisoformat(json.loads(a.dashboard.read_text())["meta"]["date"]); now = datetime.now(timezone.utc)
    try: saved = json.loads(a.out.read_text())
    except (OSError, ValueError): saved = {}
    full = due(saved, today, now)
    if not full and not quick(saved.get("quick_at") or saved.get("checked_at"), now, QUICK_MINUTES): print("Look-ahead is recent enough"); return
    out = build(today, now, saved, None if full else QUICK); tmp = a.out.with_suffix(".tmp"); tmp.write_text(json.dumps(out, ensure_ascii=False, allow_nan=False) + "\n"); tmp.replace(a.out)
    print(f"Look-ahead{'' if full else ' (tomorrow in the NBA only)'}: {len(out['games'])} games", {s: sum(c["sport"] == s for c in out["games"]) for s in SPORTS})


if __name__ == "__main__":
    main()
