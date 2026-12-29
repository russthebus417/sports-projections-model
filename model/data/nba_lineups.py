"""Tonight's NBA starting fives and inactive lists, from the free file nba.com's own lineups page reads.

Before a team hands in its card the file holds an expected five. From about half an hour before tip it holds the confirmed five and everyone
who is active or inactive. Only confirmed cards change the forecast, and a missing file never means a healthy team.
"""
from __future__ import annotations

import os
from datetime import datetime
from zoneinfo import ZoneInfo

from data import http
from data.nba_official import abbr, name_key

ET = ZoneInfo("America/New_York")
URL = "https://stats.nba.com/js/data/leaders/00_daily_lineups_{day}.json"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; Russdex projections)", "Referer": "https://www.nba.com/"}


def parse(j: dict, day: str) -> dict[tuple[str, str], dict[str, dict]]:
    """(away, home) -> team -> {"confirmed", "starters", "active", "inactive", "at"}"""
    out = {}
    for g in j.get("games") or []:
        sides = {}
        for s in ("awayTeam", "homeTeam"):
            t = g.get(s) or {}; men = [p for p in t.get("players") or [] if p.get("playerName")]; five = [p for p in men if p.get("position")]
            if len(five) != 5: continue
            done = all(p.get("lineupStatus") == "Confirmed" for p in men) and len(men) > 7      # a full card, not just five names
            stamps = sorted(p["timestamp"] for p in men if p.get("timestamp")); on = [p["playerName"] for p in men if p.get("rosterStatus") == "Active"]
            sides[abbr(t.get("teamAbbreviation"))] = {"confirmed": done, "starters": [{"name": p["playerName"], "pos": p["position"]} for p in five], "active": on if done else [], "inactive": [p["playerName"] for p in men if p.get("rosterStatus") == "Inactive"] if done else [],
                                                      "at": datetime.fromisoformat(stamps[-1]).replace(tzinfo=ET).isoformat() if stamps and "+" not in stamps[-1] and "Z" not in stamps[-1] else None}
        key = tuple(abbr((g.get(s) or {}).get("teamAbbreviation")) for s in ("awayTeam", "homeTeam"))
        if sides: out[key] = sides
    return out


def fetch(day: str) -> dict:
    """day: YYYY-MM-DD in New York. {} when the file can't be read."""
    if os.getenv("SPORTS_MODEL_OFFLINE") == "1": return {}
    try: return parse(http.get(URL.format(day=day.replace("-", "")), headers=HEADERS, timeout=10), day)
    except Exception as e: print(f"WARNING: NBA lineups not read: {type(e).__name__}"); return {}


def merge_game(game, injuries: dict, cards: dict) -> dict:
    """Put tonight's confirmed cards into the injury lists. Returns what the site shows: {team: {"confirmed", "starters", "at"}}."""
    found = cards.get((abbr(game.away.abbr), abbr(game.home.abbr))) or {}; shown = {}
    for side in (game.away, game.home):
        c = found.get(abbr(side.abbr))
        if not c: continue
        shown[side.abbr] = {k: c[k] for k in ("confirmed", "starters", "at")}
        if not c["confirmed"] or not c["at"] or datetime.fromisoformat(c["at"]).date() != game.start_utc.astimezone(ET).date(): continue
        rows = {name_key(x.get("player")): dict(x) for x in injuries.get(side.abbr, []) if x.get("player")}; five = {name_key(p["name"]) for p in c["starters"]}
        for n in c["inactive"]:
            k = name_key(n); old = rows.get(k) or {}
            if str(old.get("status")).lower() != "out": rows[k] = {"player": n, "detail": "", **old, "status": "Out", "source": "nba_lineup_card", "report_timestamp": c["at"]}
        for n in c["active"]:      # in uniform, so no longer a maybe. A man ruled out stays out unless he starts.
            k = name_key(n); old = rows.get(k)
            if old and (str(old.get("status")).lower() != "out" or k in five): rows[k] = {**old, "status": "Available", "source": "nba_lineup_card", "report_timestamp": c["at"]}
        injuries[side.abbr] = list(rows.values())
    return shown
