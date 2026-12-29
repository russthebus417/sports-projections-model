"""Basketball rosters: start each team from who is on it now, not from last season's team.

For every player with 100+ Division I minutes last season we keep his team, that team's rating and his box-score value per 40 minutes.
Weighting by minutes played so far this season gives each team's transfers, returners and newcomers, and a small regression (fitted on
2021-22 to 2024-25) turns that into a starting rating. It improved forecasts in 2025-26 and 2026-27, mostly before New Year (README).
"""
from __future__ import annotations

import io
import json
import time
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

import config
from data import http
from models import college_rating as ratings

BOX = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/espn_mens_college_basketball_player_boxscores/player_box_{season}.csv"
STATE = Path(__file__).parent / "models" / "college_players.json"
MIN_MINUTES, SHRINK, FIRST = 100, 200, 3       # FIRST: the fit looks at each team's first three games
COLS = ["game_id", "athlete_id", "team_id", "minutes", "points", "field_goals_made", "field_goals_attempted", "free_throws_made", "free_throws_attempted", "offensive_rebounds", "defensive_rebounds", "assists", "steals", "blocks", "turnovers", "fouls"]


def read_box(season: int, source=None, cache_seconds: int = 0) -> pd.DataFrame:
    d = pd.read_csv(source or io.BytesIO(http.get(BOX.format(season=season), as_json=False, timeout=90, **({"cache_seconds": cache_seconds} if cache_seconds else {}))), usecols=lambda c: c in COLS or c == "athlete_display_name", low_memory=False)
    name = d["athlete_display_name"].astype(str) if "athlete_display_name" in d else pd.Series("", index=d.index); d = d[COLS].apply(pd.to_numeric, errors="coerce")
    d = d[(d["minutes"] > 0) & d["athlete_id"].notna() & d["team_id"].notna()].fillna(0)
    return pd.DataFrame({"gid": d["game_id"].astype(int).astype(str), "p": d["athlete_id"].astype(int).astype(str), "t": d["team_id"].astype(int).astype(str), "min": d["minutes"], "name": name.reindex(d.index), "pts": d["points"], "ast": d["assists"], "reb": d["offensive_rebounds"] + d["defensive_rebounds"],
                         "v": d["points"] - .75 * (d["field_goals_attempted"] - d["field_goals_made"]) - .4 * (d["free_throws_attempted"] - d["free_throws_made"]) + .7 * d["offensive_rebounds"] + .3 * d["defensive_rebounds"]
                         + .7 * d["assists"] + 1.2 * d["steals"] + .8 * d["blocks"] - d["turnovers"] - .4 * d["fouls"]})


def players(box: pd.DataFrame, end: dict[str, float]) -> dict[str, list]:
    """Last season's players: id -> [team, value per 40 against an average player, his team's final rating]."""
    lg = box["v"].sum() / box["min"].sum() * 40; a = box.groupby(["p", "t"], as_index=False)[["min", "v"]].sum()
    a["rel"] = (a["v"] + lg / 40 * SHRINK) / (a["min"] + SHRINK) * 40 - lg; a = a.sort_values("min").drop_duplicates("p", keep="last"); a = a[a["min"] >= MIN_MINUTES]
    return {r.p: [r.t, round(r.rel, 2), round(end.get(r.t, end[ratings.OTHER]), 2)] for r in a.itertuples()}


def shares(box: pd.DataFrame, last: dict[str, list]) -> pd.DataFrame:
    """Per team, from minutes so far: newcomers' share, transfers' share, and the average value and old team rating the veterans bring."""
    who = box["p"].map(last); vet = who.notna(); w = box["min"]; g = lambda i: who.where(vet).map(lambda x: x[i] if isinstance(x, list) else 0).astype(float if i else object)
    q = pd.DataFrame({"t": box["t"], "W": w, "new": w * ~vet, "tran": w * (vet & (g(0) != box["t"])), "rel": w * g(1), "lvl": w * g(2)}).groupby("t").sum()
    for c in ("new", "tran", "rel", "lvl"): q[c] /= q["W"]
    return q


def design(q: pd.DataFrame, prev: dict[str, float]) -> pd.DataFrame:
    q = q.assign(prev=q.index.map(prev)).dropna(subset=["prev"]); q["mix"] = q["lvl"] + q["new"] * q["prev"]       # newcomers count at the school's own level
    return q.assign(one=1.0)[["one", "prev", "mix", "rel", "new", "tran"]]


@lru_cache(None)
def state() -> dict:
    return json.loads(STATE.read_text())


def start(q: pd.DataFrame, prior: dict, coef: list[float]) -> dict[str, float]:
    x = design(q, prior["m"]); return dict(zip(x.index, x.values.astype(float) @ np.array(coef)))


def current(season: int, before: set[str] | None = None) -> dict[str, float] | None:
    """Starting ratings for the season now being played, or None if last season's players aren't stored. The big file is read twice a day."""
    s = state()
    if s["season"] != season - 1: return None
    f = config.CACHE_DIR / f"college_shares_{season}.csv"
    if f.exists() and time.time() - f.stat().st_mtime < 12 * 3600: q = pd.read_csv(f, dtype={"t": str}).set_index("t")
    else:
        q = shares(read_box(season, cache_seconds=3600), s["players"]); f.parent.mkdir(parents=True, exist_ok=True); q.to_csv(f)
    return start(q, ratings.load_state()["ncaab"], s["coef"])


def sat_out(season: int, games: pd.DataFrame, today: str) -> dict[str, list]:
    """Rotation players who sat their team's last game (models/college_hoops.py). Read at most every 6 hours."""
    from models import college_hoops
    f = config.CACHE_DIR / f"college_sat_{season}_{today}.json"
    if f.exists() and time.time() - f.stat().st_mtime < 6 * 3600: return json.loads(f.read_text())
    b = read_box(season, cache_seconds=3600); b["day"] = b["gid"].map(dict(zip(games["gid"], games["day"]))); out = college_hoops.sat_out(b.dropna(subset=["day"]), today)
    f.parent.mkdir(parents=True, exist_ok=True); f.write_text(json.dumps(out)); return out


def player_values(season: int, games: pd.DataFrame, today: str) -> dict[str, dict]:
    """What every rotation player is worth and how many games in a row he has missed (models/college_hoops.py). Read at most every 6 hours."""
    from models import college_hoops
    f = config.CACHE_DIR / f"college_values_{season}_{today}.json"
    if f.exists() and time.time() - f.stat().st_mtime < 6 * 3600: return json.loads(f.read_text())
    b = read_box(season, cache_seconds=3600); b["day"] = b["gid"].map(dict(zip(games["gid"], games["day"]))); s = state()
    out = college_hoops.values(b.dropna(subset=["day"]), today, s["players"] if s["season"] == season - 1 else None)
    f.parent.mkdir(parents=True, exist_ok=True); f.write_text(json.dumps(out)); return out


def player_shifts(season: int, games: pd.DataFrame, today: str) -> dict[str, dict]:
    """Whose minutes have changed in the last three games, and what that is worth (models/college_hoops.py). Read at most every 6 hours."""
    from models import college_hoops
    f = config.CACHE_DIR / f"college_shifts_{season}_{today}.json"
    if f.exists() and time.time() - f.stat().st_mtime < 6 * 3600: return json.loads(f.read_text())
    b = read_box(season, cache_seconds=3600); b["day"] = b["gid"].map(dict(zip(games["gid"], games["day"]))); s = state()
    out = college_hoops.shifts(b.dropna(subset=["day"]), today, s["players"] if s["season"] == season - 1 else None)
    f.parent.mkdir(parents=True, exist_ok=True); f.write_text(json.dumps(out)); return out


def fit(seasons: dict[int, dict]) -> list[float]:
    """seasons: {year: {"prev": ratings before it, "end": ratings after it, "box": rows with a day, "last": players()}}."""
    X, y = [], []
    for s in seasons.values():
        b = s["box"]; early = b[b.groupby("t")["day"].rank(method="dense") <= FIRST]; x = design(shares(early, s["last"]), s["prev"]); e = x.index.map(s["end"]); ok = pd.notna(e)
        X.append(x.values[ok].astype(float)); y.append(np.array(e[ok], float))
    return [round(float(v), 4) for v in np.linalg.lstsq(np.vstack(X), np.concatenate(y), rcond=None)[0]]
