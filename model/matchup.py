"""One team's strengths against the other's weaknesses, as league ranks (1 is best).

build() returns {"of": teams ranked, "away": rows, "home": rows, "more": rows, "note": text}. "away" is when the away team has the ball:
[label, its rank on offense, the home team's rank on defense]. "more" compares both teams on one stat: [label, away value, away rank, home value, home rank].
"""
from __future__ import annotations

import math


def ranks(values: dict, high: bool = True) -> dict:
    ok = {t: float(v) for t, v in values.items() if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)}
    return {t: 1 + sum((x > v) if high else (x < v) for x in ok.values()) for t, v in ok.items()}


def column(table: dict, key: str) -> dict:
    return {t: r.get(key) for t, r in table.items()}


def build(home, away, sides=(), more=(), note: str = "", least: int = 8) -> dict | None:
    """sides: (label, offense values, defense values[, offense high is good, defense high is good]).
    more: (label, values, high is good or None for no ranking, how to show a value)."""
    out = {"of": 0, "away": [], "home": [], "more": [], "note": note}
    for label, off, dfn, *way in sides:
        o, d = ranks(off, way[0] if way else True), ranks(dfn, way[1] if len(way) > 1 else False)
        if min(len(o), len(d)) < least or any(t not in x for t in (home, away) for x in (o, d)): continue
        out["of"] = max(out["of"], len(o)); out["away"].append([label, o[away], d[home]]); out["home"].append([label, o[home], d[away]])
    for label, vals, high, show in more:
        a, h = vals.get(away), vals.get(home); r = ranks(vals, bool(high)) if high is not None else {}
        if not all(isinstance(x, (int, float)) and math.isfinite(x) for x in (a, h)): continue
        out["more"].append([label, show(a), r.get(away), show(h), r.get(home)]); out["of"] = max(out["of"], len(r))
    return out if out["away"] or out["more"] else None
