"""NFL margin rating: every game since 2020, recent ones counting most, plus who starts at quarterback.

Team strength is a ridge regression on point margins. Older games fade (half-life 12 weeks, and x0.6 per season back),
and each game is first corrected for the quarterbacks who started it. Settings were chosen on 2021-24 only.
On 2025 week 5 through 2026 week 15, unseen games, it was more accurate than the older play-by-play rating (see README).
"""
from __future__ import annotations
import json
from functools import lru_cache
from pathlib import Path
import numpy as np
import pandas as pd

HALF, OFFSEASON, RIDGE, CLIP = 12.0, 0.6, 7.0, 24.0
QB_HALF, QB_K, QB_NEW, QB_PLAYS = 34.0, 250.0, -0.18, 38 * 0.8     # QB_NEW: points per play for an unknown passer. 38 = dropbacks and designed runs
REST = 0.12
BYE = 1.2      # a week off, on top of REST; half of it reaches the published margin (model/research/fixes.py: closing lines wanted .6 more in 2021-23 and in 2024-26)
off = lambda days: float(13 <= days < 60)
# The published margin is half this rating and half a scores-only Elo, which can't see who plays quarterback. So Elo gets the difference
# between tonight's quarterbacks and the ones in the games it learned from. Picked on 2021-24 (research/qb_blend.py); on 2025-26 the
# average miss fell from 9.74 to 9.63 points, and from 10.38 to 9.87 in the 85 games with a real quarterback change.
BLEND, ELO_QB, ELO_QB_HALF = 0.5, 1.25, 5.0
# The total: neither half sees a new quarterback on its own, so both get this many points for each point he is better or worse than the recent starters
# (research/nfl_qb_total.py, 2,955 games 2013-26). USUAL is the average change, taken out so totals don't drift down.
TOTAL_QB, USUAL = 0.80, -0.15


def total_change(change: float) -> float:
    return TOTAL_QB * (change - USUAL)
STATE = Path(__file__).with_name("nfl_qb_state.json")              # decayed passing totals through the season named in it
clock = lambda season, week: (season - 2020) * 22 + week


def dropbacks(pbp: pd.DataFrame) -> pd.DataFrame:
    """Expected points added and plays per quarterback per game: dropbacks, scrambles and designed runs, but not kneel-downs.

    Designed runs were added after research/qb_runs.py: a little better on 2021-24, about even on 2025-26."""
    p = pbp[pbp["epa"].notna() & pbp["posteam"].notna() & ((pbp["pass"] == 1) | (pbp["rush"] == 1))]
    n = pbp[pbp["passer_player_id"].notna()].groupby(["season", "passer_player_id"]).size()
    throws = n[n >= 10].groupby(level=1).size().index                  # so a receiver's trick pass doesn't make him a quarterback
    kneel = p["qb_kneel"].fillna(0) == 1 if "qb_kneel" in p else pd.Series(False, index=p.index)
    run = p["rusher_player_id"].isin(throws) & (p["rush"] == 1) & ~kneel & (p["play_type"].eq("run") if "play_type" in p else True)
    qb = np.where(p["passer_player_id"].notna(), p["passer_player_id"], np.where((p["qb_scramble"] == 1) | run, p["rusher_player_id"], None))
    d = pd.DataFrame({"season": p["season"], "week": p["week"], "team": p["posteam"], "qb": qb, "e": p["epa"].clip(-4, 4), "n": 1.0})
    return d[d["qb"].notna()].groupby(["season", "week", "team", "qb"], as_index=False).sum()


@lru_cache(None)
def _state() -> dict:
    return json.loads(STATE.read_text())


class NFLRating:
    def __init__(self, games: pd.DataFrame, passes: pd.DataFrame, season: int, week: int, state: dict | None = None):
        """Uses only games and passes before (season, week)."""
        now = clock(season, week); g = games[games["home_score"].notna() & (games["season"] >= 2020)]
        t = clock(g["season"].values, g["week"].values); g, t = g[t < now], t[t < now]
        num, den = {}, {}
        if state:
            f = 0.5 ** ((now - clock(state["season"], 22)) / QB_HALF)
            for q, (e, n) in state["qb"].items(): num[q], den[q] = e * f, n * f
        d = passes.assign(t=clock(passes["season"], passes["week"])) if len(passes) else passes.assign(t=0)
        d = d[(d["t"] < now) & (d["season"] > (state["season"] if state else 0))]
        for q, e, n, x in zip(d["qb"], d["e"], d["n"], d["t"]):
            f = 0.5 ** ((now - x) / QB_HALF); num[q] = num.get(q, 0) + e * f; den[q] = den.get(q, 0) + n * f
        lg = sum(num.values()) / max(sum(den.values()), 1)
        self.qb = {q: (num[q] - lg * den[q] + QB_K * QB_NEW) / (den[q] + QB_K) * QB_PLAYS for q in num}
        self.passes = d[d["season"] == season]
        self.starts = g[g["season"] == season].sort_values("week")
        two = g[g["season"] >= season - 1]
        if "game_type" in two: two = two[(two["season"] == season) | (two["game_type"] == "REG")]
        self.two = two.sort_values(["season", "week"])
        teams = sorted(set(g["home_team"]) | set(g["away_team"])); ix = {x: i for i, x in enumerate(teams)}; k = len(teams)
        r = np.arange(len(g)); X = np.zeros((len(g), k + 1)); X[r, g["home_team"].map(ix)] = 1; X[r, g["away_team"].map(ix)] = -1
        X[:, k] = g["location"].ne("Neutral")
        y = (g["home_score"] - g["away_score"]).clip(-CLIP, CLIP).values - (g["home_qb_id"].map(self.value).values - g["away_qb_id"].map(self.value).values)
        w = 0.5 ** ((now - t) / HALF) * OFFSEASON ** (season - g["season"].values)
        R = np.eye(k + 1) * RIDGE; R[k, k] = .01; R0 = np.zeros(k + 1); R0[k] = .018
        b = np.linalg.solve((X * w[:, None]).T @ X + R, (X * w[:, None]).T @ y + R0)
        self.team, self.home = dict(zip(teams, b[:k])), float(b[k])

    def value(self, qb) -> float:
        return self.qb.get(qb, QB_NEW * QB_PLAYS)

    def starters(self, team: str) -> list[str]:
        g = self.starts; h = g[(g["home_team"] == team) | (g["away_team"] == team)]
        return [q for q in np.where(h["home_team"] == team, h["home_qb_id"], h["away_qb_id"]) if isinstance(q, str)]

    def recent(self, team: str) -> float | None:
        """Average value of the quarterbacks who started this team's games since last season, recent games counting most."""
        g = self.two; h = g[(g["home_team"] == team) | (g["away_team"] == team)]
        q = np.where(h["home_team"] == team, h["home_qb_id"], h["away_qb_id"])[::-1]
        if not len(q): return None
        w = 0.5 ** (np.arange(len(q)) / ELO_QB_HALF)
        return float(np.dot(w, [self.value(x) for x in q]) / w.sum())

    def tonight(self, team: str, miss: dict[str, float], missed_last: set[str] = frozenset()) -> tuple[float, str | None]:
        """Expected value of the starter. miss: chance each quarterback sits. missed_last: listed out last week.
        The last starter plays, unless the usual starter was hurt then and isn't now. If he sits, the backup's value counts."""
        s = self.starters(team)
        if not s: return 0.0, None
        usual = max(set(s), key=s.count); q = usual if usual in missed_last and miss.get(usual, 0) < .5 else s[-1]
        d = self.passes; rest = d[(d["team"] == team) & (d["qb"] != q)].groupby("qb")["n"].sum().sort_values(ascending=False)
        backup = next((self.value(x) for x in rest.index if rest[x] >= 10 and miss.get(x, 0) < .5), QB_NEW * QB_PLAYS)
        p = miss.get(q, 0.0)
        return (1 - p) * self.value(q) + p * min(backup, self.value(q)), q

    def margin(self, home: str, away: str, qb_home: float, qb_away: float, neutral=False, rest=0.0, bye=0.0) -> float | None:
        if home not in self.team or away not in self.team: return None
        return float(self.team[home] - self.team[away] + (0 if neutral else self.home) + qb_home - qb_away + REST * max(-4, min(4, rest)) + BYE * bye)
