"""NBA referees and the total. Some crews call more fouls, and free throws are points.

Each referee carries the extra free throws in his earlier games, pulled toward zero (research/factor_lab2.py). SLOPE was fitted on 2022-23 to
2024-25; on 1,761 later games it still helped. The effect is small: about a quarter to half a point on most nights. What referees do to the
margin did not hold up, so it isn't used. Crews are posted around 9 AM Eastern on game day at official.nba.com."""
from __future__ import annotations

import io
import json
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

import config
from data import advanced, http
from models.nba_lineup import norm_name

SDV = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/"
CREWS = "https://official.nba.com/wp-json/api/v1/get-game-officials"
STATE = Path(__file__).with_name("nba_ref_state.json")      # every referee through the season named in it
K, SLOPE, WINDOW, CAP = 60, 0.30, 400, 1.5
ET = ZoneInfo("America/New_York")


def add(state: dict, games) -> dict:
    """games in order: (free throws attempted by both teams, [referees])."""
    for fta, crew in games:
        state["n"] += 1; state["usual"] += (fta - state["usual"]) / min(state["n"], WINDOW)
        for who in crew: r = state["refs"].setdefault(norm_name(who), [0.0, 0]); r[0] += fta - state["usual"]; r[1] += 1
    return state


def season_games(season: int, before: str, stale: int = 6 * 3600) -> list[tuple[float, list[str]]]:
    """Finished games of a season with both the free throws and the crew."""
    read = lambda path: pd.read_csv(io.BytesIO(http.get(SDV + path, as_json=False, timeout=60, cache_seconds=stale)), low_memory=False)
    crews = read(f"espn_nba_officials/officials_{season}.csv"); crews = crews[crews["official_position"].eq("Referee")].groupby("game_id")["official_full_name"].apply(list)
    s = read(f"espn_nba_schedules/nba_schedule_{season}.csv"); day = pd.to_datetime(s["date"], utc=True, format="ISO8601").dt.tz_convert(ET).dt.strftime("%Y-%m-%d"); nm = lambda x: config.norm_nba(str(x))
    ids = {(d, nm(h), nm(a)): i for d, h, a, i in zip(day, s["home_abbreviation"], s["away_abbreviation"], s["game_id"])}
    t = advanced.nba_season_logs(season)[0]; t = t.assign(day=t["game_date"].astype(str).str[:10], team=t["team_abbreviation"].map(nm), home=t["matchup"].astype(str).str.contains(r"vs\.", regex=True)); out = []
    for (d, _), g in t[t["day"] < before].sort_values(["day", "game_id"]).groupby(["day", "game_id"], sort=True):
        if len(g) != 2 or g["home"].sum() != 1: continue
        i = ids.get((d, g.loc[g["home"], "team"].iloc[0], g.loc[~g["home"], "team"].iloc[0]))
        if i in crews.index and pd.notna(g["fta"]).all(): out.append((float(g["fta"].sum()), crews[i]))
    return out


def load(today: date) -> dict:
    """Every referee's record going into today."""
    s = json.loads(STATE.read_text()); season = today.year + (today.month >= 9)
    if season != s["season"] + 1: raise RuntimeError(f"referee history ends with {s['season']}")
    games = season_games(season, today.isoformat())
    if not games: raise RuntimeError("no games with referees yet this season")
    return add(s, games)


def crews(today: date) -> dict[tuple[str, str], list[str]]:
    """Tonight's posted crews: (away, home) -> three names."""
    j = http.get(CREWS, params={"date": today.isoformat()}, cache_seconds=1800, timeout=20); out = {}
    for r in ((j.get("nba") or {}).get("Table") or {}).get("rows") or []:
        code = str(r.get("game_code") or "")
        if code[:8] != today.strftime("%Y%m%d"): continue
        who = [r.get(f"official{i}") for i in (1, 2, 3)]
        if all(isinstance(w, str) and w.strip() for w in who): out[(config.norm_nba(r["away_team_abbr"]), config.norm_nba(r["home_team_abbr"]))] = [w.strip() for w in who]
    return out


def effect(state: dict, crew: list[str]) -> dict | None:
    """Points this crew adds to the total. Needs at least two referees we know."""
    known = [state["refs"][norm_name(w)] for w in crew if norm_name(w) in state["refs"]]
    if len(known) < 2: return None
    extra = sum(s / (n + K) for s, n in known) / len(known) * 3
    return {"delta_total": round(max(-CAP, min(CAP, SLOPE * extra)), 2), "crew": crew, "extra_free_throws": round(extra, 1)}
