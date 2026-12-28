"""Display-only season game logs for injury comparisons. Reuses logs already loaded by team_pages."""
from __future__ import annotations

import json
import math
import os
from collections import defaultdict

import pandas as pd

COLUMNS = {
    "nba": {"min": "min", "usage": "_usage", "pts": "pts", "reb": "reb", "ast": "ast", "fg3m": "fg3m"},
    "nhl": {"toi": "toi_min", "sog": "shots_on_goal", "hpts": "points", "hg": "goals", "hast": "assists"},
    "nfl": {"opps": "_usage", "pass_yds": "passing_yards", "pass_tds": "passing_tds", "rush_yds": "rushing_yards",
            "tgt": "targets", "rec": "receptions", "rec_yds": "receiving_yards"},
}


def value(v, digits=1):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(x):
        return None
    x = round(x, digits)
    return int(x) if x.is_integer() else x


def text(v):
    if v is None:
        return ""
    try:
        if pd.isna(v):
            return ""
    except (TypeError, ValueError):
        pass
    return str(v)


def build(sport, t, espn, names, season, norm):
    cols = COLUMNS[sport]
    t = t.copy()
    if sport == "nfl" and "season_type" in t:
        t = t[~t["season_type"].astype(str).str.upper().isin(["PRE", "PRESEASON"])]
    cache = {}

    def team(a):
        a = text(a)
        if a not in cache:
            cache[a] = norm(sport, a)
        return cache[a]

    t["_team"] = [team(a) for a in t["team"]]
    t["_day"] = [text(a)[:10] for a in t["game_date_iso"]]
    t["_gid"] = [text(a) for a in t["gid"]]
    t = t[t["_day"].str.match(r"^\d{4}-\d{2}-\d{2}$", na=False) & (t["_gid"] != "")]
    if sport == "nba":
        t = t[pd.to_numeric(t["min"], errors="coerce") > 0].copy()
        if all(c in t for c in ("fga", "fta", "tov")):
            used = (pd.to_numeric(t["fga"], errors="coerce") + .44 * pd.to_numeric(t["fta"], errors="coerce")
                    + pd.to_numeric(t["tov"], errors="coerce"))
            total = used.groupby([t["_team"], t["_gid"]]).transform("sum")
            t["_usage"] = 100 * used / total.where(total > 0)
    elif sport == "nfl" and all(c in t for c in ("carries", "targets")):
        t["_usage"] = pd.to_numeric(t["carries"], errors="coerce") + pd.to_numeric(t["targets"], errors="coerce")

    t = t.sort_values(["_day", "_gid"], kind="stable").drop_duplicates(["player_id", "_team", "_gid"], keep="last")
    back = {team(a): a for a in espn}
    keys = [k for k, c in cols.items() if c in t]
    teams = {}
    indexes = defaultdict(dict)

    # Every recorded team game counts, including games in which an injured player did not appear.
    for tm, day, gid in t[["_team", "_day", "_gid"]].drop_duplicates(["_team", "_gid"]).itertuples(index=False, name=None):
        if tm not in back:
            continue
        entry = teams.setdefault(back[tm], {"games": [], "players": []})
        indexes[tm][gid] = len(entry["games"])
        entry["games"].append([day, gid])

    fields = ["player_id", "name", "_team", "_day", "_gid", "pos"] + [cols[k] for k in keys]
    fields = list(dict.fromkeys(fields))
    grouped = defaultdict(list)
    for row in t[fields].itertuples(index=False, name=None):
        grouped[text(row[0])].append(dict(zip(fields, row)))

    for pid, rows in grouped.items():
        last = rows[-1]
        tm = last["_team"]
        if tm not in back:
            continue
        own = [r for r in rows if r["_team"] == tm]
        if sport == "nfl":
            pos = text(last["pos"])
            offensive = pos in ("QB", "RB", "WR", "TE", "FB", "HB")
            if not offensive:
                continue
        # A traded player's absence is only counted after leaving his previous team.
        since = 0
        other_days = [r["_day"] for r in rows if r["_team"] != tm]
        if other_days:
            # The first recorded game with the new team is the earliest confirmed point.
            moved = max(other_days)
            gs = teams[back[tm]]["games"]
            first = next((r["_day"] for r in own if r["_day"] > moved), None)
            since = next((i for i, g in enumerate(gs) if first and g[0] >= first), len(gs))
        raw = text(last["name"])
        name = (names or {}).get((tm, raw), raw)
        logs = []
        for r in own:
            idx = indexes[tm][r["_gid"]]
            if idx >= since:
                logs.append([idx] + [value(r[cols[k]]) for k in keys])
        teams[back[tm]]["players"].append({
            "id": pid, "name": name, "pos": text(last["pos"]), "since": since, "rows": logs
        })

    for entry in teams.values():
        entry["players"].sort(key=lambda p: (p["name"], p["id"]))
    through = max((g[0] for entry in teams.values() for g in entry["games"]), default=None)
    return {"version": 1, "sport": sport, "season": season, "through": through, "stats": keys, "teams": teams}


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n"
    if path.exists() and path.read_text() == content:
        return
    tmp = path.with_suffix(".tmp")
    tmp.write_text(content)
    os.replace(tmp, path)
