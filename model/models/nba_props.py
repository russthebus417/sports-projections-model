"""NBA player prop projections: points, rebounds, assists, threes and points+rebounds+assists.

Expected minutes come from the lineup model (likely lineup, minutes shared out when someone sits). Each stat is then
minutes times how often the player produces it, adjusted for absent teammates, opponent, home court and rest.
All inputs use games strictly before the date being projected.

Coefficients were fitted on games before 2026-03-16 (research/nba_props_study.py). On 40,354 later props these
projections beat a plain player average but not the sportsbooks' lines, so they are context and never pick bets.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import pandas as pd

import config
from models.nba_lineup import TeamHistory, expected_minutes, norm_name

STATS = ("pts", "reb", "ast", "fg3m", "pra")
FEATURES = ("intercept", "log_minutes", "log_rate_long", "log_rate_recent", "vacated", "log_opponent", "home", "b2b", "log_recent_minutes")
LONG, RECENT = 0.5 ** (1 / 25), 0.5 ** (1 / 6)      # per-game decay
CARRY = 0.35              # last season's weight
PRIOR_MIN = 120.0         # minutes of an average player mixed into every rate
LEAGUE = {"pts": 0.475, "reb": 0.182, "ast": 0.110, "fg3m": 0.055, "pra": 0.767}   # per minute
MIN_PLAYER_GAMES = 5
# In FEATURES order, for the log of the expected stat
COEF = {
    "pts": (-0.0171, 0.8461, 0.7202, 0.4060, 0.3445, 1.0646, 0.0200, -0.0157, 0.1822),
    "reb": (0.4123, 0.7029, 0.9427, 0.2080, 0.2094, 0.9496, 0.0132, -0.0131, 0.2468),
    "ast": (0.0105, 0.7104, 0.7215, 0.3819, 0.4690, 1.1044, 0.0327, -0.0281, 0.3448),
    "fg3m": (0.2061, 0.7565, 0.3538, 0.6998, 0.2490, 0.8780, 0.0373, -0.0201, 0.2229),
    "pra": (0.0171, 0.8424, 0.6333, 0.5124, 0.3089, 1.1899, 0.0201, -0.0136, 0.1603),
}

ALPHA = {"pts": 0.1455, "reb": 0.0833, "ast": 0.0686, "fg3m": 0.1114, "pra": 0.0991}      # spread of results, for prob_over


@dataclass
class Player:
    season: int = 0
    games: int = 0                                  # this season
    long: list = field(default_factory=lambda: [0.0] * 6)      # decayed minutes, then each stat
    recent: list = field(default_factory=lambda: [0.0] * 6)
    n_recent: float = 0.0

    def add(self, season: int, minutes: float, stats: tuple) -> None:
        if season != self.season:
            self.long = [CARRY * x for x in self.long]
            self.recent, self.n_recent, self.games, self.season = [0.0] * 6, 0.0, 0, season
        row = (minutes, *stats)
        self.long = [LONG * a + b for a, b in zip(self.long, row)]
        self.recent = [RECENT * a + b for a, b in zip(self.recent, row)]
        self.n_recent = RECENT * self.n_recent + 1.0
        self.games += 1

    def rate(self, k: int) -> float:
        return (self.long[k + 1] + PRIOR_MIN * LEAGUE[STATS[k]]) / (self.long[0] + PRIOR_MIN)

    def rate_recent(self, k: int) -> float:
        return (self.recent[k + 1] + 60.0 * self.rate(k)) / (self.recent[0] + 60.0)


class State:
    """Everything known before a given day. Feed games in date order."""

    def __init__(self) -> None:
        self.season = 0
        self.players: dict[int, Player] = {}
        self.teams: dict[str, TeamHistory] = {}
        self.last: dict[str, str] = {}
        self.allowed: dict[str, list] = {}           # team -> [games, stats given up...]
        self.league = [0.0] * 6

    def add_game(self, season: int, day: str, box: dict[str, dict[int, tuple]]) -> None:
        """box: team -> {player_id: (minutes, pts, reb, ast, fg3m, pra)}"""
        if season != self.season:
            self.season, self.teams, self.last, self.allowed, self.league = season, {}, {}, {}, [0.0] * 6
        (a, x), (b, y) = box.items()
        for team, own, other in ((a, x, y), (b, y, x)):
            self.teams.setdefault(team, TeamHistory()).minutes.append({p: s[0] for p, s in own.items()})
            self.last[team] = day
            gave = self.allowed.setdefault(team, [0.0] * 6)
            for tot in (gave, self.league):
                tot[0] += 1
                for k in range(5):
                    tot[k + 1] += sum(s[k + 1] for s in other.values())
            for p, s in own.items():
                self.players.setdefault(p, Player()).add(season, s[0], s[1:])

    def opponent(self, team: str, k: int) -> float:
        g = self.allowed.get(team)
        if not g or not self.league[0] or not self.league[k + 1]:
            return 1.0
        avg = self.league[k + 1] / self.league[0]
        return (g[k + 1] + 12.0 * avg) / (g[0] + 12.0) / avg

    def usual(self, team: str) -> dict[int, float]:
        """Minutes each player normally gives this team, fading once he has been out a while."""
        h = self.teams[team].minutes
        out: dict[int, float] = {}
        for ago, game in enumerate(reversed(h[-9:])):
            for p in game:
                if p not in out:
                    r = self.players[p]
                    role = 1.0 if ago == 0 else 0.75 if ago == 1 else 0.4 if ago <= 3 else 0.1
                    out[p] = role * r.recent[0] / r.n_recent if r.n_recent else 0.0
        return out

    def project(self, team: str, opp: str, pids: list[int], miss: dict[int, float], home: bool, b2b: bool) -> dict[int, dict]:
        """Features for each player, given that he plays. miss: player_id -> chance of sitting."""
        h = self.teams.get(team)
        if h is None or len(h.minutes) < 4:
            return {}
        usual, everyone, out = self.usual(team), expected_minutes(h, miss), {}
        gone = {p: miss.get(p, 0.0) * m for p, m in usual.items()}
        for p in pids:
            r = self.players.get(p)
            if r is None or r.season != self.season or r.games < MIN_PLAYER_GAMES or not r.n_recent:
                continue
            fresh = p in h.minutes[-1]
            mins = (everyone if fresh and not miss.get(p) else expected_minutes(h, {**miss, p: 0.0})).get(p, 0.0)
            if mins < 6:
                continue
            f = {"minutes": mins, "usual_minutes": r.recent[0] / r.n_recent, "x": {}}
            for k, s in enumerate(STATS):
                team_avg = sum(m * self.players[q].rate(k) for q, m in usual.items()) or 1.0
                vac = sum(m * self.players[q].rate(k) for q, m in gone.items() if q != p and m) / team_avg
                f["x"][s] = (1.0, math.log(mins), math.log(r.rate(k)), math.log(r.rate_recent(k)), vac,
                             math.log(self.opponent(opp, k)), float(home), float(b2b), math.log(max(4.0, f["usual_minutes"])))
            out[p] = f
        return out


def box_scores(logs: pd.DataFrame) -> list[tuple]:
    """(season, day, game_id, {team: {player_id: line}}, {team: {name: player_id}}) in date order."""
    d = logs[(logs["min"] > 0) & logs["season_type"].astype(str).str.lower().str.contains("regular|playoff")]
    games: dict = {}
    for s, day, gid, team, pid, nm, m, p, r, a, t in zip(d["season"], d["game_date"].astype(str).str[:10], d["game_id"], d["team_abbreviation"], d["player_id"],
                                                         d["player_name"], d["min"], d["pts"], d["reb"], d["ast"], d["fg3m"]):
        k = config.norm_nba(str(team))
        g = games.setdefault((int(s), day, int(gid)), ({}, {}))
        g[0].setdefault(k, {})[int(pid)] = (float(m), float(p), float(r), float(a), float(t), float(p + r + a))
        g[1].setdefault(k, {})[norm_name(nm)] = int(pid)
    return [(*key, *games[key]) for key in sorted(games) if len(games[key][0]) == 2]


def mean(coef, x) -> float:
    return math.exp(sum(c * v for c, v in zip(coef, x)))


# Our over chance ran 1 to 4 points low on every stat, though the projections themselves were right on average. One shift each, in log odds
# (model/research/prop_unders.py: 118,000 props, error smaller on all five stats after 2026-03-16).
OVER_SHIFT = {"pts": 0.128, "reb": 0.073, "ast": 0.058, "fg3m": 0.073, "pra": 0.154}


def over_chance(stat: str, mu: float, line: float) -> float:
    p = min(max(prob_over(mu, ALPHA[stat], line), 1e-6), 1 - 1e-6)
    return 1 / (1 + math.exp(-math.log(p / (1 - p)) - OVER_SHIFT[stat]))


def prob_over(mu: float, alpha: float, line: float) -> float:
    """Chance of going over, ignoring a push. Negative binomial: variance = mu + alpha * mu^2."""
    r = 1.0 / alpha
    q = mu / (mu + r)
    pmf, below, at = (1.0 - q) ** r, 0.0, 0.0
    for n in range(int(math.floor(line)) + 1):
        if n:
            pmf *= (n - 1 + r) / n * q
        if n == line:
            at = pmf
        else:
            below += pmf
    over = max(1e-9, 1.0 - below - at)
    return over / (over + max(1e-9, below))
