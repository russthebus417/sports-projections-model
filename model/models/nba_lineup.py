"""NBA margin from who is expected to play.

Two views of each team: how it has done, and how good tonight's likely lineup is compared with the lineups that
earned those results. Coefficients were fitted on 4,689 games before 2026-03-16 (research/nba_lineup_study.py).
On 693 later games the margin error (RMSE) fell from 14.83 to 14.42 against the old fixed injury subtraction.
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

import config

# intercept (home court), then home-minus-away: back-to-back, 3-in-4, rest days, season net, recent net, usual lineup, tonight's lineup
COEF = (2.079, -2.155, -0.436, 0.021, 0.390, 0.078, -0.446, 0.984)
REPLACEMENT = -2.5        # points per 100 possessions for an unrated or bench-end player
MIN_GAMES = 4


def norm_name(name) -> str:
    s = "".join(c for c in unicodedata.normalize("NFKD", str(name or "")) if not unicodedata.combining(c))
    s = s.lower().replace(".", "").replace("'", "").replace("’", "").replace("-", " ")
    return " ".join(p for p in s.split() if p not in ("jr", "sr", "ii", "iii", "iv"))


@dataclass
class TeamHistory:
    net: list = field(default_factory=list)        # net rating per game, home court removed
    minutes: list = field(default_factory=list)    # {player_id: minutes} per game
    pace: list = field(default_factory=list)       # estimated possessions, including overtime
    ortg: list = field(default_factory=list)       # own points/100 possessions
    drtg: list = field(default_factory=list)       # opponent points/100 possessions


def build_history(team_logs: pd.DataFrame, player_logs: pd.DataFrame, before: str) -> tuple[dict[str, TeamHistory], dict[str, dict[str, int]]]:
    """Season so far for each team, using games strictly before a date. Also maps player names to ids."""
    t = team_logs[(team_logs["game_date"].astype(str).str[:10] < before) & team_logs["season_type"].astype(str).str.lower().str.contains("regular|playoff")].copy()
    num = lambda c: pd.to_numeric(t[c], errors="coerce").fillna(0)
    t["poss"] = (num("fga") - num("oreb") + num("tov") + 0.44 * num("fta")).clip(lower=60.0)
    t["team"] = t["team_abbreviation"].map(lambda a: config.norm_nba(str(a)))
    t["home"] = t["matchup"].astype(str).str.contains(r"vs\.", regex=True)
    p = player_logs[(player_logs["game_date"].astype(str).str[:10] < before) & (player_logs["min"] > 0)]
    mins: dict = {}
    names: dict[str, dict[str, int]] = {}
    for gid, team, pid, m, nm in zip(p["game_id"], p["team_abbreviation"], p["player_id"], p["min"], p["player_name"]):
        k = config.norm_nba(str(team))
        mins.setdefault((int(gid), k), {})[int(pid)] = float(m)
        names.setdefault(k, {})[norm_name(nm)] = int(pid)
    hist: dict[str, TeamHistory] = {}
    for _, g in t.sort_values(["game_date", "game_id"]).groupby(["game_date", "game_id"], sort=False):
        if len(g) != 2:
            continue
        a, b = g.to_dict("records")
        pace = 0.5 * (a["poss"] + b["poss"])
        for x, y in ((a, b), (b, a)):
            h = hist.setdefault(x["team"], TeamHistory())
            h.net.append(100.0 * (float(x["pts"]) - float(y["pts"])) / pace - (0.0 if x["home"] == y["home"] else 2.0 if x["home"] else -2.0))   # no edge at neutral sites
            h.minutes.append(mins.get((int(x["game_id"]), x["team"]), {}))
            h.pace.append(float(pace))
            h.ortg.append(100.0 * float(x["pts"]) / pace)
            h.drtg.append(100.0 * float(y["pts"]) / pace)
    return hist, names


def expected_minutes(h: TeamHistory, miss: dict[int, float]) -> dict[int, float]:
    """Expected minutes tonight. miss: player_id -> chance of sitting, for everyone on the injury report."""
    n = len(h.minutes)
    seen: dict[int, list] = {}
    for k, game in enumerate(h.minutes):
        w = 0.5 ** ((n - 1 - k) / 8)
        for pid, m in game.items():
            s = seen.setdefault(pid, [0.0, 0.0, 0])
            s[0] += w * m; s[1] += w; s[2] = k
    e = {}
    for pid, (wm, w, last) in seen.items():
        gone = n - 1 - last
        out = miss.get(pid)
        if (out is not None and out < 1.0) or gone == 0:
            role = 1.0
        else:
            role = 0.75 if gone == 1 else 0.4 if gone <= 3 else 0.1 if gone <= 8 else 0.0
        e[pid] = wm / w * role * (1.0 - (out or 0.0))
    if sum(e.values()) <= 0:
        return {}
    for _ in range(4):   # share out the missing minutes, within reason
        k = 240.0 / sum(e.values())
        e = {p: min(38.0 if m > 25 else m * 1.6 + 4 if m > 0 else 0.0, m * k) for p, m in e.items()}
        if abs(sum(e.values()) - 240.0) < 1:
            break
    return e


def strength(minutes: dict[int, float], rating: dict[int, float], fill: bool = False) -> float:
    total = sum(m * rating.get(p, REPLACEMENT) for p, m in minutes.items())
    if fill:
        total += max(0.0, 240.0 - sum(minutes.values())) * REPLACEMENT
    return total / 48.0


def team_view(h: TeamHistory, rating: dict[int, float], miss: dict[int, float]) -> dict:
    net = np.array(h.net); n = len(net)
    w = 0.5 ** (np.arange(n)[::-1] / 15)
    past = np.array([strength(m, rating) for m in h.minutes])
    usual = 0.75 * past.mean() + 0.25 * (past * w).sum() / w.sum()
    mins = expected_minutes(h, miss)
    lineup = strength(mins, rating, fill=True) if mins else past.mean()
    effect = {}
    for pid, out in miss.items():      # points tonight between playing and sitting, for the injury notes
        if out > 0 and any(pid in g for g in h.minutes):
            plays, sits = expected_minutes(h, {**miss, pid: 0.0}), expected_minutes(h, {**miss, pid: 1.0})
            if plays and sits:
                effect[pid] = COEF[7] * (strength(plays, rating, True) - strength(sits, rating, True))
    return {"season": net.mean() * n / (n + 12.5), "recent": (net * w).sum() / w.sum(), "usual": usual, "lineup": lineup, "minutes": mins, "effect": effect}


def altitude_bonus(home_abbr: str, neutral: bool = False) -> float:
    """The established venue adjustment, once only; never for neutral games."""
    return 0.0 if neutral else {"DEN": 0.8, "UTA": 0.5}.get(home_abbr, 0.0)


def roster(view: dict, healthy: float) -> float:
    """What the players add beyond the team's own results."""
    return COEF[6] * view["usual"] + COEF[7] * healthy


def pieces(home: dict, away: dict, home_rest: dict, away_rest: dict, neutral: bool, home_abbr: str, healthy: tuple[float, float], middle: float = 0.0) -> list[tuple[str, float]]:
    """margin(), split up by team. healthy: both lineups' strength if nobody on the injury report sat. middle: an average team's roster()."""
    flag = lambda r: (float(r["b2b"]), float(r["three_in_4"] and not r["b2b"]), float(min(r["rest_days"], 3)))
    out = [("home", 0.0 if neutral else COEF[0]), ("altitude", altitude_bonus(home_abbr, neutral)), ("rest", COEF[3] * (flag(home_rest)[2] - flag(away_rest)[2]))]
    for side, sign, v, r, well in (("home", 1, home, home_rest, healthy[0]), ("away", -1, away, away_rest, healthy[1])):
        out += [(f"tired_{side}", sign * sum(c * x for c, x in zip(COEF[1:3], flag(r)))), (f"season_{side}", sign * COEF[4] * v["season"]), (f"recent_{side}", sign * COEF[5] * v["recent"]),
                (f"talent_{side}", sign * (roster(v, well) - middle)), (f"missing_{side}", sign * COEF[7] * (v["lineup"] - well))]
    return out


def margin(home: dict, away: dict, home_rest: dict, away_rest: dict, neutral: bool = False, home_abbr: str = "") -> float:
    flag = lambda r: (float(r["b2b"]), float(r["three_in_4"] and not r["b2b"]), float(min(r["rest_days"], 3)))
    x = [a - b for a, b in zip(flag(home_rest), flag(away_rest))] + [home[k] - away[k] for k in ("season", "recent", "usual", "lineup")]
    return float((0.0 if neutral else COEF[0]) + altitude_bonus(home_abbr, neutral) + sum(c * v for c, v in zip(COEF[1:], x)))
