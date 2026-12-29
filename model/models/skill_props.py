"""NFL and NHL player prop projections.

A player's opportunity (attempts, carries, targets, or ice time) times how much he does with it, then adjusted for the
opponent, home, rest and, in the NFL, the betting line's expected score, playing time and injured teammates.
Everything uses only games before the one being projected. Live and research code share this file.
"""
from __future__ import annotations

import math
from bisect import bisect_right
from dataclasses import dataclass, field

import pandas as pd

import config
from models.nba_lineup import norm_name

NFL_STATS = {"pass_yds": "att", "pass_tds": "att", "rush_yds": "car", "rec": "tgt", "rec_yds": "tgt"}
NHL_STATS = ("sog", "hpts", "hast")
NFL_FEATURES = ("intercept", "log_volume", "log_volume_recent", "log_efficiency", "snap_trend", "vacated", "log_opponent", "log_team_total", "favored", "home")
NHL_FEATURES = ("intercept", "log_minutes", "log_minutes_recent", "log_rate", "log_rate_recent", "log_shot_rate", "log_opponent", "home", "b2b")
MIN_VOLUME = {"att": 15.0, "car": 3.0, "tgt": 1.5}
# League averages: yards or scores per attempt, carry or target; NHL per minute for forwards and defensemen
NFL_RATE = {"pass_yds": 7.0, "pass_tds": 0.045, "rush_yds": 4.3, "rec": 0.67, "rec_yds": 7.4}
# Catches and yards per target differ by position, and that helped both stats (research/nfl_props3.py).
POS_RATE = {"RB": {"rec": .77, "rec_yds": 5.8}, "FB": {"rec": .77, "rec_yds": 5.8}, "TE": {"rec": .71, "rec_yds": 7.6}, "WR": {"rec": .63, "rec_yds": 8.2}}
NFL_PRIOR = {"pass_yds": 150.0, "pass_tds": 300.0, "rush_yds": 60.0, "rec": 25.0, "rec_yds": 40.0}
NHL_RATE = {"F": {"sog": 0.115, "hpts": 0.031, "hast": 0.018}, "D": {"sog": 0.068, "hpts": 0.017, "hast": 0.0135}}
NHL_PRIOR = {"sog": 120.0, "hpts": 400.0, "hast": 500.0}       # minutes of an average player mixed in


@dataclass
class Track:
    """Decayed sums: a slow one that carries into the next season and a quick one that does not."""
    season: int = 0
    team: str = ""
    pos: str = "F"
    games: int = 0
    last: int = -1                                   # index of his last team game
    slow: dict = field(default_factory=dict)
    fast: dict = field(default_factory=dict)
    ns: float = 0.0
    nf: float = 0.0

    def add(self, season: int, row: dict, decay: float, quick: float, carry: float) -> None:
        if season != self.season:
            self.slow, self.ns = {k: carry * v for k, v in self.slow.items()}, carry * self.ns
            self.fast, self.nf, self.games, self.season = {}, 0.0, 0, season
        self.slow = {k: decay * self.slow.get(k, 0.0) + v for k, v in row.items()}
        self.fast = {k: quick * self.fast.get(k, 0.0) + v for k, v in row.items()}
        self.ns, self.nf, self.games = decay * self.ns + 1, quick * self.nf + 1, self.games + 1


class Allowed:
    """What each team has given up, against the league average."""

    def __init__(self, prior_games: float, carry: float) -> None:
        self.prior, self.carry, self.t, self.lg, self.season = prior_games, carry, {}, {}, 0

    def add(self, season: int, team: str, totals: dict) -> None:
        if season != self.season:
            for d in [*self.t.values(), self.lg]:
                for k in d:
                    d[k] *= self.carry
            self.season = season
        for d in (self.t.setdefault(team, {}), self.lg):
            d["n"] = d.get("n", 0.0) + 1
            for k, v in totals.items():
                d[k] = d.get(k, 0.0) + v

    def ratio(self, team: str, stat: str) -> float:
        d = self.t.get(team)
        if not d or not self.lg.get(stat):
            return 1.0
        avg = self.lg[stat] / self.lg["n"]
        return (d.get(stat, 0.0) + self.prior * avg) / (d["n"] + self.prior) / avg


class NflState:
    def __init__(self) -> None:
        self.p: dict[str, Track] = {}
        self.allowed = Allowed(6.0, 0.3)
        self.week_no: dict[str, int] = {}             # games each team has played, all seasons
        self.names: dict[tuple, str] = {}

    def add_week(self, season: int, games: dict) -> None:
        """games: team -> (opponent, {pid: (name, position, row)}); row has volumes, stats and snap share."""
        for team, (opp, rows) in games.items():
            i = self.week_no[team] = self.week_no.get(team, 0) + 1
            tot: dict = {}
            for pid, (name, pos, row) in rows.items():
                t = self.p.setdefault(pid, Track())
                t.team, t.pos, t.last = team, pos, i
                t.add(season, row, 0.5 ** (1 / 8), 0.5 ** (1 / 2), 0.5)
                self.names[(team, norm_name(name))] = pid
                for k in NFL_STATS:
                    tot[k] = tot.get(k, 0.0) + row[k]
            self.allowed.add(season, opp, tot)

    def project(self, team: str, opp: str, pids, miss: dict, total: float | None, spread: float | None, home: bool) -> dict:
        """spread: this team's line, negative when favored. miss: pid -> chance of sitting."""
        now = self.week_no.get(team, 0)
        mates = {q: t for q, t in self.p.items() if t.team == team and now - t.last <= 3 and t.ns}
        side = (total - spread) / 2 if total is not None and spread is not None else 22.5
        out = {}
        for pid in pids:
            t = self.p.get(pid)
            if t is None or not t.nf or t.games < 3:
                continue
            f = {}
            for s, v in NFL_STATS.items():
                slow, fast = t.slow[v] / t.ns, t.fast[v] / t.nf
                if slow < MIN_VOLUME[v]:
                    continue
                eff = (t.slow[s] + NFL_PRIOR[s] * POS_RATE.get(t.pos, {}).get(s, NFL_RATE[s])) / (t.slow[v] + NFL_PRIOR[s])
                team_v = sum(m.slow[v] / m.ns for m in mates.values()) or 1.0
                gone = sum(miss.get(q, 0.0) * m.slow[v] / m.ns * (1.0 if now == m.last else 0.5) for q, m in mates.items() if q != pid)
                f[s] = (1.0, math.log(slow), math.log(fast + 0.5), math.log(eff), t.fast["snp"] / t.nf - t.slow["snp"] / t.ns, min(gone / team_v, 0.6),
                        math.log(self.allowed.ratio(opp, s)), math.log(max(side, 8.0) / 22.5), max(-1.5, min(1.5, -(spread or 0.0) / 10)), float(home))
            if f:
                out[pid] = f
        return out


class NhlState:
    def __init__(self) -> None:
        self.p: dict[int, Track] = {}
        self.allowed = Allowed(12.0, 0.3)
        self.last_day: dict[str, str] = {}
        self.names: dict[tuple, int] = {}

    def add_game(self, season: int, day: str, box: dict) -> None:
        """box: team -> {pid: (name, 'F' or 'D', row)}; row has toi, sog, hpts and hast."""
        teams = list(box)
        for team, opp in zip(teams, reversed(teams)):
            tot = {k: 0.0 for k in NHL_STATS}
            for pid, (name, pos, row) in box[team].items():
                t = self.p.setdefault(pid, Track())
                t.team, t.pos = team, pos
                t.add(season, row, 0.5 ** (1 / 30), 0.5 ** (1 / 6), 0.5)
                self.names[(team, norm_name(name))] = pid
                for k in tot:
                    tot[k] += row[k]
            self.allowed.add(season, opp, tot)
            self.last_day[team] = day

    def project(self, team: str, opp: str, pids, home: bool, b2b: bool) -> dict:
        out = {}
        for pid in pids:
            t = self.p.get(pid)
            if t is None or t.games < 5 or t.slow["toi"] / t.ns < 9:
                continue
            base = NHL_RATE[t.pos]
            rate = {k: (t.slow[k] + NHL_PRIOR[k] * base[k]) / (t.slow["toi"] + NHL_PRIOR[k]) for k in NHL_STATS}
            quick = {k: (t.fast[k] + 0.6 * NHL_PRIOR[k] * rate[k]) / (t.fast["toi"] + 0.6 * NHL_PRIOR[k]) for k in NHL_STATS}
            out[pid] = {k: (1.0, math.log(t.slow["toi"] / t.ns), math.log(t.fast["toi"] / t.nf), math.log(rate[k]), math.log(quick[k]),
                            0.0 if k == "sog" else math.log(rate["sog"]), math.log(self.allowed.ratio(opp, k)), float(home), float(b2b)) for k in NHL_STATS}
        return out


def nfl_weeks(stats: pd.DataFrame, snaps: pd.DataFrame) -> list[tuple]:
    """(season, week, {team: (opponent, players)}) in order. Players with snaps but no stats count as zeros."""
    out: dict = {}
    n = lambda c: stats[c].fillna(0).astype(float)
    share = {(s, w, config.norm_nfl(t), norm_name(p)): float(x) for s, w, t, p, o, x in zip(snaps["season"], snaps["week"], snaps["team"], snaps["player"], snaps["offense_snaps"], snaps["offense_pct"]) if o > 0}
    ids: dict = {}
    for s, w, t, o, pid, name, pos, *v in zip(stats["season"], stats["week"], stats["team"], stats["opponent_team"], stats["player_id"], stats["player_display_name"], stats["position"],
                                              n("attempts"), n("carries"), n("targets"), n("passing_yards"), n("passing_tds"), n("rushing_yards"), n("receptions"), n("receiving_yards")):
        team, key = config.norm_nfl(str(t)), norm_name(name)
        if pos not in ("QB", "RB", "FB", "WR", "TE"):
            continue
        ids[(team, key)] = (pid, name, pos)
        row = dict(zip(("att", "car", "tgt", *NFL_STATS), v))
        row["snp"] = share.pop((s, w, team, key), 0.3)
        out.setdefault((s, w), {}).setdefault(team, (config.norm_nfl(str(o)), {}))[1][pid] = (name, pos, row)
    zero = dict.fromkeys(("att", "car", "tgt", *NFL_STATS), 0.0)
    for (s, w, team, key), x in share.items():
        who, game = ids.get((team, key)), out.get((s, w), {}).get(team)
        if who and game and who[0] not in game[1]:
            game[1][who[0]] = (who[1], who[2], {**zero, "snp": x})
    return [(*k, out[k]) for k in sorted(out)]


def nhl_games(box: pd.DataFrame, norm=lambda t: t) -> list[tuple]:
    """(season end year, day, game_id, {team: players}, home team) in order."""
    games: dict = {}
    def minutes(x):
        m, _, s = str(x).partition(":")
        return int(m) + int(s or 0) / 60 if m.isdigit() else 0.0
    for sn, day, gid, ha, t, pid, name, pos, toi, g, a, sog in zip(box["season"], box["game_date"].astype(str), box["game_id"], box["home_away"], box["team_abbrev"], box["player_id"], box["player_name"],
                                                                  box["position"], box["toi"], box["goals"], box["assists"], box["shots_on_goal"]):
        m = minutes(toi)
        if m <= 0 or str(gid)[4:6] not in ("02", "03"):
            continue
        e = games.setdefault((int(str(sn)[-4:]), day, gid), [{}, None])
        team = norm(str(t))
        e[0].setdefault(team, {})[int(pid)] = (name, "D" if pos == "D" else "F", {"toi": m, "sog": float(sog), "hpts": float(g + a), "hast": float(a)})
        if ha == "home":
            e[1] = team
    return [(*k, *games[k]) for k in sorted(games) if len(games[k][0]) == 2]


# How each player's prop lines have compared with our projections this season. fade: what an older game keeps each time a new one comes in.
# pull: games' worth of "no difference" mixed in. Half of what is left is used. Touchdown passes got worse, so they are left out.
# NBA: unit is how much a lopsided price adds to the line (research/overs_agree.py; better on all five stats before and after 2026-03-16).
PAST = {"nfl": {"stats": ("pass_yds", "rush_yds", "rec", "rec_yds"), "fade": 0.8, "pull": 1, "cap": 0.7},
        "nba": {"stats": ("pts", "reb", "ast", "fg3m", "pra"), "fade": 0.85, "pull": 2, "cap": 0.6, "unit": {"pts": 15.82, "reb": 6.74, "ast": 5.48, "fg3m": 3.74, "pra": 22.21}}}


def past_gap(stat: str, line: float, p_over: float, ours: float, sport: str = "nfl") -> float:
    """How far a prop line sat from our projection, as a log ratio."""
    if sport == "nba": g = math.log(max(line + (p_over - 0.5) * PAST["nba"]["unit"][stat], 0.3 * line, 0.2) / max(ours, 0.2))
    else: g = math.log((line + 0.5) / (max(ours, 0.0) + 0.5)) if stat.endswith("yds") else math.log(max(line + (p_over - 0.5) * 1.2 + 0.3, 0.1) / (max(ours, 0.0) + 0.3))
    return max(-PAST[sport]["cap"], min(PAST[sport]["cap"], g))


def past_add(men: dict, name: str, stat: str, gap: float, sport: str = "nfl") -> None:
    """One more game for him."""
    a, f = men.setdefault(name, {}).get(stat) or [0.0, 0.0], PAST[sport]["fade"]
    men[name][stat] = [round(a[0] * f + gap, 3), round(a[1] * f + 1, 3)]


def past_factor(men: dict, name: str, stat: str, sport: str = "nfl") -> float:
    """Half of the way towards how the books have priced him this season."""
    a = (men.get(name) or {}).get(stat)
    return math.exp(0.5 * a[0] / (a[1] + PAST[sport]["pull"])) if a and stat in PAST[sport]["stats"] else 1.0


def mean(coef, x) -> float:
    return math.exp(sum(c * v for c, v in zip(coef, x)))


def over_from_table(table: dict, mu: float, line: float) -> float:
    """Chance of beating a yardage line. table holds, for several projection sizes, the spread of actual / projected."""
    c, q, r = table["centers"], table["ratios"], line / mu
    def under(row):
        i = bisect_right(row, r)
        if i == 0:
            return 0.5 / len(row)
        if i == len(row):
            return 1 - 0.5 / len(row)
        lo, hi = row[i - 1], row[i]
        return (i - 0.5 + (r - lo) / (hi - lo if hi > lo else 1)) / len(row)
    j = min(max(bisect_right(c, mu) - 1, 0), len(c) - 2)
    w = min(max((math.log(mu) - math.log(c[j])) / (math.log(c[j + 1]) - math.log(c[j])), 0.0), 1.0)
    return min(max(1 - ((1 - w) * under(q[j]) + w * under(q[j + 1])), 0.02), 0.98)


def middle(table: dict, mu: float) -> float:
    """The result he is as likely to beat as miss."""
    lo, hi = 0.0, 3 * mu
    for _ in range(40):
        x = (lo + hi) / 2
        lo, hi = (x, hi) if over_from_table(table, mu, x) > 0.5 else (lo, x)
    return lo
