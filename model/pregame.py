"""Keep soccer and UFC forecasts honest: once a match starts, show the last card made before it, never a new one.

Both sports rebuild every card on each run, and the inputs (tables, records) soon include the match itself.
"""
from __future__ import annotations

import copy
from datetime import datetime, timezone


def when(ts) -> datetime | None:
    try:
        t = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def blank(card: dict) -> dict:
    """The same card without our numbers, for matches we never projected beforehand."""
    c = copy.deepcopy(card)
    c["proj"] = {k: None for k in c.get("proj") or {}}
    for m in c.get("markets") or []:
        m["model"] = {k: None for k in m.get("model") or {}}
    c["drivers"] = ["This finished or was under way before we projected it, so there's no forecast to grade."]
    return c


def lock(fresh: dict, old: dict | None, now: datetime) -> dict:
    start = when(fresh.get("start_utc"))
    if start is None or now < start and not fresh.get("result"):
        return fresh
    made = when((old or {}).get("snapshot_captured_at"))
    if made and made < start:
        return {**old, "start_utc": fresh["start_utc"], "status": fresh.get("status"), "result": fresh.get("result")}
    return blank(fresh)
