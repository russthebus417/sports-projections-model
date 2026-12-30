"""College football: start each team from who is on it now, and roll into a new season without a yearly rebuild.

A team's starting rating is a weighted sum of last season's final rating, how much of last season's rushing, receiving and passing its
returning players made, what its transfers made elsewhere, how its best quarterback compares with last year's, and how good the school was
in the three seasons before. The weights are fitted on the closing lines of teams' first two games. Test and numbers: README.

college_football_start.json on the data branch keeps the season's players and each team's numbers. A team's roster is read daily until its
first game and then left alone, as in the test.
"""
from __future__ import annotations

import json
import statistics
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from college_player_context import clean_box
from data import http
from models import college_rating as ratings

FIRST_SEASON = 2027                                      # it stops helping by a team's seventh game, so 2026 was left as it was
NAMES = ("last", "ret_sk", "ret_att", "new_sk", "qbp", "talent")
COEF = (1.086, 7.385, 1.917, 7.796, 1.092, .190)         # first two games of each team, 2016-26 (995 games); model/research/cfb_start.py
ENDS = Path(__file__).parent / "models" / "college_football_ends.json"      # final ratings by season, for the three-year average
PLAYERS = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/espn_cfb_player_box/player_box_{season}.csv"
ROSTER = "https://site.api.espn.com/apis/site/v2/sports/football/college-football/teams/{team}/roster"
LEAGUE, SHRINK = 7.17, 100                               # passing yards a throw with touchdowns and interceptions counted, and throws of an average passer mixed in
MIN_ROSTER, MIN_TEAMS, STALE = 60, 100, .75              # no season since 2016 had a median team bring back more than 71%: above 75% ESPN still lists last year's rosters


def mixed(p: dict, q: dict) -> dict[str, float]:
    w = ratings.BOX_SHARE; return {t: round((1 - w) * v + w * q["m"].get(t, q["m"][ratings.OTHER]), 2) for t, v in p["m"].items()}


def roll(p: dict, q: dict, season: int, read=ratings.read, read_box=ratings.read_box) -> tuple[dict, dict, dict]:
    """Final ratings (scores, box scores) brought forward to the end of `season`, and the mixed ratings of every season passed."""
    ends = {str(p["season"]): mixed(p, q)}
    for y in range(p["season"] + 1, season + 1):
        g = ratings.tidy("ncaaf", read("ncaaf", y))
        if len(g) < 700: raise RuntimeError(f"only {len(g)} finished games in {y}")
        end = (pd.Timestamp(g["day"].max()) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
        p, q = ({**ratings.CollegeRating("ncaaf", x, end, old).state(), "season": y} for x, old in ((g, p), (ratings.deserved(g, read_box(y)), q))); ends[str(y)] = mixed(p, q)
    return p, q, ends


def players(box: pd.DataFrame) -> dict[str, list]:
    """Last season by player: id -> [team, throws, passing value, rushing and receiving yards]. A player counts for one team."""
    x = clean_box(box); x["sk"] = (x["rush_yds"] + x["rec_yds"]).clip(lower=0); x["pv"] = x["pass_yds"] + 20 * x["pass_td"] - 45 * x["pass_int"]
    a = x.groupby(["player", "team"])[["att", "pv", "sk"]].sum().reset_index().sort_values(["att", "sk"]).drop_duplicates("player", keep="last"); a = a[(a["att"] > 0) | (a["sk"] > 0)]
    return {r.player: [r.team, int(r.att), int(r.pv), int(r.sk)] for r in a.itertuples()}


def read_players(season: int) -> dict[str, list]:
    import io
    return players(pd.read_csv(io.BytesIO(http.get(PLAYERS.format(season=season), as_json=False, timeout=90)), low_memory=False))


def totals(last: dict[str, list]) -> dict[str, list]:
    t = defaultdict(lambda: [0, 0, 0])
    for team, *v in last.values(): t[team] = [a + b for a, b in zip(t[team], v)]
    return dict(t)


def features(team: str, ids, last: dict[str, list], team_totals: dict[str, list], ends: dict, season: int) -> dict | None:
    """What one roster brings back and brings in."""
    prev = ends[str(season - 1)]
    if team not in prev: return None
    att, pv, sk = team_totals.get(team, [0, 0, 0]); usual = statistics.mean(v[2] for v in team_totals.values() if v[2] > 800); f = dict(ret_sk=0., ret_att=0., new_sk=0.); passers = []
    for i in set(ids):
        if i not in last: continue
        t, a, v, s = last[i]
        if t == team: f["ret_sk"] += s / max(sk, 1); f["ret_att"] += a / max(att, 1)
        else: f["new_sk"] += s / usual
        if a >= 30: passers.append((v + SHRINK * (LEAGUE - .8)) / (a + SHRINK))
    f["qbp"] = (max(passers) if passers else LEAGUE - 1.2) - ((pv + SHRINK * (LEAGUE - .8)) / (att + SHRINK) if att else LEAGUE)
    before = [ends[str(y)].get(team, prev[team]) for y in range(season - 4, season - 1) if str(y) in ends]
    f["last"] = prev[team]; f["talent"] = (statistics.mean(before) if before else prev[team]) - prev[team]
    return {k: round(f[k], 3) for k in NAMES}


def starts(feats: dict[str, dict], prior: dict) -> dict[str, float] | None:
    """Starting ratings, centered where last season's would have put the same teams so games against unlisted opponents don't shift."""
    if len(feats) < MIN_TEAMS or statistics.median(f["ret_sk"] for f in feats.values()) > STALE: return None
    x = {t: float(np.dot(COEF, [f[k] for k in NAMES])) for t, f in feats.items() if t in prior["m"]}
    move = statistics.mean(prior["m"][t] * ratings.SET["ncaaf"]["carry_m"] - v for t, v in x.items())
    return {t: v + move for t, v in x.items()}


def roster(team: str) -> list[str]:
    from college_units import roster_names
    return sorted(roster_names(http.get(ROSTER.format(team=team), timeout=8)))


def refresh(saved: dict, played: set[str], now: datetime, fetch=roster) -> dict:
    """Read rosters of teams that haven't played yet, once a day. A failed or thin read keeps the last one."""
    ends, last = saved["ends"], saved["players"]; tot = totals(last); teams = saved["teams"]
    due = [t for t in ends[str(saved["season"] - 1)] if t != ratings.OTHER and (t not in teams or t not in played and now - datetime.fromisoformat(teams[t]["at"]) > timedelta(hours=20))]
    if not due or (saved.get("tried") and now - datetime.fromisoformat(saved["tried"]) < timedelta(hours=2)): return saved
    def one(t):
        try: return t, fetch(t)
        except Exception: return t, []
    with ThreadPoolExecutor(8) as ex: got = list(ex.map(one, due))
    new = {t: {**features(t, ids, last, tot, ends, saved["season"]), "at": now.isoformat(timespec="seconds")} for t, ids in got if len(ids) >= MIN_ROSTER}
    print(f"College football rosters: read {len(new)} of {len(due)} teams")
    return {**saved, "teams": {**teams, **new}, "tried": now.isoformat(timespec="seconds")}


def current(season: int, stored: dict, path: Path, played: set[str], now: datetime, fetch: bool = True) -> tuple[dict, dict | None, dict]:
    """(last season's ratings, starting ratings or None, each team's numbers) for the season being played."""
    if season < FIRST_SEASON: return stored, None, {}
    saved = json.loads(path.read_text()) if path.exists() else {}
    if saved.get("season") != season:
        p, q, ends = roll(stored["ncaaf"], stored["ncaaf_box"], season - 1)
        saved = {"season": season, "state": {"ncaaf": p, "ncaaf_box": q}, "ends": {**json.loads(ENDS.read_text()), **ends}, "players": {}, "teams": {}}
    old = {**stored, **saved["state"]}
    try:
        if not saved["players"]: saved["players"] = read_players(season - 1)
        if fetch: saved = refresh(saved, played, now)
    except Exception as e: print(f"WARNING: college football rosters not read: {e!r}")
    if fetch: path.write_text(json.dumps(saved, separators=(",", ":")) + "\n")
    begin = starts(saved["teams"], old["ncaaf"])
    if begin is None: print("College football rosters aren't ready, starting from last season's ratings")
    return old, begin, saved["teams"] if begin else {}


def said(name: str, f: dict) -> str:
    """One plain sentence on what the roster brings back."""
    new = f" It adds transfers who had about {round(100 * f['new_sk'])}% of a normal team's rushing and receiving yards elsewhere." if f["new_sk"] >= .1 else ""
    return f"{name} brings back {round(100 * min(f['ret_sk'], 1))}% of last year's rushing and receiving yards and {round(100 * min(f['ret_att'], 1))}% of its throws.{new}"
