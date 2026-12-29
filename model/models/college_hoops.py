"""Men's college basketball: more than final scores.

Two ratings are solved each day and combined. Both use scores with shooting luck toned down (made 3s and free throws moved 30% of the way
to what that team usually makes). One is the margin-and-total rating in college_rating.py; the other rates offence, defence and pace per
possession. Small extras: home court is worth more before New Year, lopsided games run wider, a team playing on no rest, and regular
rotation players who sat out their team's last game. Weights were fitted on 2021-22 to 2024-25 only (research/cbb_live.py, README).
"""
from __future__ import annotations

import io
import json
from pathlib import Path

import numpy as np
import pandas as pd

from data import http
from models import college_rating as C

TEAM_BOX = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/espn_mens_college_basketball_team_boxscores/team_box_{season}.csv"
STATE = Path(__file__).with_name("college_hoops_state.json")
LUCK = {"3": (.30, 3, .34, 250.), "f": (.30, 1, .71, 120.)}      # share removed, points each, normal rate, attempts' worth of normal
OD = dict(half=110., lam=6., carry=.92, home=3.4, clip=40., plam=4., pcarry=.6, mu_n=60., low=-8.)
M_COLS = ("c1", "c2", "home", "early_home", "big", "tired", "out")
T_COLS = ("t1", "t2", "early", "gap", "tired_n", "level", "one")
MARGIN = (.7996, .2246, -.6638, 1.6215, .2061, 2.4119, .2439)
TOTAL = (.3864, .5763, -1.0411, .1499, -.8636, .3797, 5.3137)


# Every rotation player's worth, and how often he sits (research/cbb_players.py, 29,820 games 2020-21 to 2026-27). SAT[k]: chance a regular who has missed his
# team's last k games misses the next one. With both the last-game rule above and this one, later games were forecast better than with the rule alone in
# all three newer seasons (squared error 0.19 lower, 90% range 0.04 to 0.34). SPARE: how far below average a replacement plays, per 40 minutes.
SAT, SPARE = (.048, .50, .63, .74, .80, .84, .94), 4.0
LAST, LONG, REPORTED = .09, .31, .25          # points of margin for each point of worth: the last-game rule, SAT times his worth, and a man reported out
THIN, THIN_USUAL, REPORTED_TOTAL = .15, .88, .12      # the total falls a little when a team is short-handed; an ordinary team is already short by THIN_USUAL


def read_team_box(season: int, cache_seconds: int = 6 * 3600) -> pd.DataFrame:
    d = pd.read_csv(io.BytesIO(http.get(TEAM_BOX.format(season=season), as_json=False, timeout=120, cache_seconds=cache_seconds)), low_memory=False)
    n = lambda c: pd.to_numeric(d[c], errors="coerce") if c in d else pd.Series(np.nan, index=d.index)
    return pd.DataFrame({"gid": d["game_id"].astype(int).astype(str), "t": d["team_id"].astype(int).astype(str), "fgm": n("field_goals_made"), "drb": n("defensive_rebounds"), "fga": n("field_goals_attempted"), "m3": n("three_point_field_goals_made"), "a3": n("three_point_field_goals_attempted"),
                         "mf": n("free_throws_made"), "af": n("free_throws_attempted"), "orb": n("offensive_rebounds"), "tov": n("total_turnovers").fillna(n("turnovers"))}).drop_duplicates(["gid", "t"])


def enrich(g: pd.DataFrame, box: pd.DataFrame | None) -> pd.DataFrame:
    """One season of finished games with possessions (pos) and luck-adjusted scores (xh, xa). Games without a box score keep the real score."""
    g = g.sort_values(["start", "gid"]).reset_index(drop=True).copy(); hs, as_ = g["hs"].astype(float), g["as_"].astype(float)
    if box is None or not len(box): return g.assign(pos=np.nan, xh=hs, xa=as_)
    for s in "ha": g = g.merge(box.rename(columns={**{c: f"{s}_{c}" for c in box.columns if c not in ("gid", "t")}, "t": s}), on=["gid", s], how="left")
    ph, pa = (g[f"{s}_fga"] - g[f"{s}_orb"] + g[f"{s}_tov"] + .44 * g[f"{s}_af"] for s in "ha"); g["pos"] = ((ph + pa) / 2).where(lambda x: x.between(45, 110))
    x = {"h": hs.copy(), "a": as_.copy()}
    long = pd.concat([pd.DataFrame({"t": g[s], "day": g["day"], "s": s, "i": g.index, **{f"{k}{c}": g[f"{s}_{k}{c}"].fillna(0) for c in LUCK for k in "ma"}}) for s in "ha"]).sort_values(["day", "i"])
    for c, (share, pts, rate, n0) in LUCK.items():
        seen = long.groupby("t")[[f"m{c}", f"a{c}"]].cumsum() - long[[f"m{c}", f"a{c}"]]; long["r"] = (seen[f"m{c}"] + rate * n0) / (seen[f"a{c}"] + n0)
        for s in "ha": x[s] -= (share * pts * (g[f"{s}_m{c}"] - g[f"{s}_a{c}"] * long[long["s"] == s].set_index("i")["r"].sort_index())).fillna(0)
    return g[[c for c in g if not c.startswith(("h_", "a_"))]].assign(xh=x["h"], xa=x["a"])


def sat_out(p: pd.DataFrame, today: str) -> dict[str, list[tuple[str, str, float]]]:
    """Team -> (player id, name, points a game he's worth) for rotation players who played recently but sat the last game.
    p: player rows gid, p, t, min, v, day and maybe name."""
    p = p[p["day"] < today]; lg = p["v"].sum() / max(p["min"].sum(), 1) * 40; out: dict[str, list] = {}
    for t, x in p.sort_values(["day", "gid"], kind="stable").groupby("t"):
        order = list(dict.fromkeys(x["gid"])); n = len(order)
        if n < 4: continue
        last = set(x.loc[x["gid"] == order[-1], "p"]); near = set(x.loc[x["gid"].isin(order[max(0, n - 4):n - 1]), "p"]) - last; ten = x[x["gid"].isin(order[max(0, n - 10):])]
        for q in near:
            y = ten[ten["p"] == q]; avg = y["min"].mean()
            if y["gid"].nunique() < 3 or avg < 15: continue
            z = x[x["p"] == q]; rel = (z["v"].sum() + lg / 40 * 200) / (z["min"].sum() + 200) * 40 - lg; worth = (rel + 3.) * avg / 40      # a bench player sits about 3 below average
            if worth > 0: out.setdefault(t, []).append((q, str(z["name"].iloc[-1]) if "name" in z else "", round(float(worth), 2)))
    return {t: sorted(v, key=lambda r: -r[2]) for t, v in out.items()}


def values(p: pd.DataFrame, today: str, last: dict[str, list] | None = None) -> dict[str, dict[str, list]]:
    """Team -> player id -> [name, worth, games in a row he has missed], for everyone averaging 8+ minutes over 3+ games.
    Worth is points a game above a replacement, times the share of the season he has played, because the team's rating already knows the rest.
    last: last season's players from college_rosters.state(), id -> [team, points per 40 against average, ...]."""
    p = p[p["day"] < today]; lg = p["v"].sum() / max(p["min"].sum(), 1); out: dict[str, dict] = {}
    for t, x in p.sort_values(["day", "gid"], kind="stable").groupby("t"):
        order = {g: i for i, g in enumerate(dict.fromkeys(x["gid"]))}; n = len(order)
        if n < 4: continue
        for q, y in x.assign(i=x["gid"].map(order)).groupby("p"):
            gp, m = len(y), float(y["min"].sum())
            if gp < 3 or m / gp < 8: continue
            before = (last or {}).get(str(q)); k = 150. if before else 0.; rate = (float(y["v"].sum()) + 100 * lg + k * (lg + before[1] / 40 if before else 0.)) / (m + 100 + k)
            worth = gp / n * m / gp * max(0., rate - lg + SPARE / 40); out.setdefault(str(t), {})[str(q)] = [str(y["name"].iloc[-1]) if "name" in y else "", round(float(worth), 2), int(n - 1 - y["i"].max())]
    return out


# Who has been playing lately, against the season as a whole (research/cbb_people.py): SHIFT points of margin for each point the last three lineups are better than
# the season's lineup. Fitted through 2024-25; in the two newer seasons later games were forecast better (squared error 0.42 lower, 90% range 0.22 to 0.63).
SHIFT, SHIFT_CAP = .236, 3.


def shifts(p: pd.DataFrame, today: str, last: dict[str, list] | None = None) -> dict[str, dict[str, list]]:
    """Team -> player id -> [name, points his change in minutes is worth, change in his share of the team's minutes], for teams with 5+ games."""
    p = p[(p["day"] < today) & (p["min"] > 0)]; lg = p["v"].sum() / max(p["min"].sum(), 1); out: dict[str, dict] = {}
    for t, x in p.sort_values(["day", "gid"], kind="stable").groupby("t"):
        order = list(dict.fromkeys(x["gid"]))
        if len(order) < 5: continue
        near = x[x["gid"].isin(order[-3:])]; now = (near["min"] / near.groupby("gid")["min"].transform("sum")).groupby(near["p"]).sum() / 3; s = x.groupby("p").agg(m=("min", "sum"), v=("v", "sum")); total = s["m"].sum(); names = dict(zip(x["p"], x["name"])) if "name" in x else {}; rows = {}
        for q, m, v in s.itertuples():
            before = (last or {}).get(str(q)); k = 100. if before else 0.; rate = (v + 150 * lg + k * (lg + before[1] / 40 if before else 0.)) / (m + 150 + k) - lg; more = float(now.get(q, 0.) - m / total)
            rows[str(q)] = [names.get(q, ""), round(float(SHIFT * 200 * rate * more), 3), round(more, 3)]
        out[str(t)] = rows
    return out


def absent(sat: dict[str, list], worth: dict[str, dict]) -> dict[str, list]:
    """sat_out() widened to everyone who has stopped playing, on the scale MARGIN's last weight expects."""
    out = {}
    for t in set(sat) | set(worth):
        old = {q: (n, v) for q, n, v in sat.get(t, [])}; new = {q: (n, SAT[min(k, 6)] * v) for q, (n, v, k) in worth.get(t, {}).items() if k}
        rows = [(q, (old.get(q) or new[q])[0], round((LAST * old.get(q, ("", 0.))[1] + LONG * new.get(q, ("", 0.))[1]) / MARGIN[6], 2)) for q in set(old) | set(new)]
        rows = sorted((r for r in rows if r[2] > 0), key=lambda r: (-r[2], r[0]))
        if rows: out[t] = rows
    return out


class HoopsRating(C.CollegeRating):
    """Used in place of CollegeRating. games must come from enrich()."""

    def __init__(self, games: pd.DataFrame, before: str, prior: dict | None = None, start: dict | None = None, out: dict | None = None):
        prior = prior or {}; real = games[games["day"] < before]
        super().__init__("ncaab", games.assign(hs=games["xh"], as_=games["xa"]), before, prior, start)
        self.before, self.out, self.values, self.moves, self.base_home = before, out or {}, {}, {}, self.set["home"]; self.early = int(before[5:7]) >= 11
        g = real; T = sorted(self.m); ix = {t: i for i, t in enumerate(T)}; N = len(T); z = ix[C.OTHER]; s = OD
        h, a = (g[c].map(ix).fillna(z).astype(int).values for c in "ha"); use = ~((h == z) & (a == z)); g, h, a = g[use], h[use], a[use]
        w = .5 ** ((pd.Timestamp(before) - pd.to_datetime(g["day"])).dt.days.values / s["half"]); mu_e, mu_p = prior.get("mu2", (102., 69.))
        first = lambda k, c, low: np.array([prior[k].get(t, low) * c for t in T]) if k in prior else np.zeros(N)
        O, D, P = (first(k, c, prior.get(k, {}).get(C.OTHER, s["low"]) * .6 if k != "P" else 0.) for k, c in (("O", s["carry"]), ("D", s["carry"]), ("P", s["pcarry"])))
        H, A = g["xh"].values.astype(float), g["xa"].values.astype(float); cut = (np.clip(H - A, -s["clip"], s["clip"]) - (H - A)) / 2; H, A = H + cut, A - cut
        pos = g["pos"].values.astype(float); ok = ~np.isnan(pos); mp = float((mu_p * s["mu_n"] + (w[ok] * pos[ok]).sum()) / (s["mu_n"] + w[ok].sum()))
        x, y, ww = h[ok], a[ok], w[ok]; M = np.zeros((N, N)); r = ww * (pos[ok] - mp - P[x] - P[y])
        for i, j in ((x, x), (y, y), (x, y), (y, x)): np.add.at(M, (i, j), ww)
        P = P + np.linalg.solve(M + np.eye(N) * s["plam"], np.bincount(x, r, N) + np.bincount(y, r, N)); pace = np.where(ok, pos, mp + P[h] + P[a])
        if start:
            m = np.array([start.get(t, np.nan) for t in T]) * 100 / mp; diff = np.where(np.isnan(m), 0, m - (O + D)) / 2; O, D = O + diff, D + diff
        eh, ea = H / pace * 100, A / pace * 100; me = float((mu_e * s["mu_n"] + (w * (eh + ea) / 2).sum()) / (s["mu_n"] + w.sum())); edge = s["home"] * 100 / mp * ~g["neutral"].values.astype(bool)
        M, b = np.zeros((2 * N, 2 * N)), np.zeros(2 * N)
        for o, d, e in ((h, a, eh - me - (O[h] - D[a]) - edge / 2), (a, h, ea - me - (O[a] - D[h]) + edge / 2)):
            d = d + N; np.add.at(M, (o, o), w); np.add.at(M, (d, d), w); np.add.at(M, (o, d), -w); np.add.at(M, (d, o), -w); b += np.bincount(o, w * e, 2 * N) - np.bincount(d, w * e, 2 * N)
        q = np.linalg.solve(M + np.eye(2 * N) * s["lam"], b); self.O, self.D, self.P = (dict(zip(T, v)) for v in (O + q[:N], D + q[N:], P)); self.me, self.mp = me, mp
        days = pd.concat([real[["h", "day"]].rename(columns={"h": "t"}), real[["a", "day"]].rename(columns={"a": "t"})]).groupby("t")["day"].max(); yesterday = (pd.Timestamp(before) - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
        self.tired = {t for t, d in days.items() if d >= yesterday}; self.level = 0.0
        self.home_points = MARGIN[0] * s["home"] + MARGIN[1] * s["home"] + MARGIN[2] + MARGIN[3] * self.early; self.set = {**self.set, "home": round(self.home_points, 2)}

    def on(self, day: str) -> "HoopsRating":
        """The same ratings for a game on a later day: nobody is known to be tired, and the bigger home edge ends with the year."""
        import copy
        r = copy.copy(self); r.tired = set(); r.early = int(day[5:7]) >= 11
        r.home_points = MARGIN[0] * r.base_home + MARGIN[1] * OD["home"] + MARGIN[2] + MARGIN[3] * r.early; r.set = {**self.set, "home": round(r.home_points, 2)}
        return r

    def features(self, home: str, away: str, neutral: bool = False, skip: set[str] = frozenset()) -> tuple[list[float], list[float]]:
        f = lambda d, x: d.get(str(x), d[C.OTHER]); h, a = str(home), str(away); at = 0. if neutral else 1.
        c1 = f(self.m, h) - f(self.m, a) + at * self.base_home; pace = self.mp + f(self.P, h) + f(self.P, a); edge = OD["home"] * 100 / self.mp * at
        sh, sa = (self.me + f(self.O, h) - f(self.D, a) + edge / 2) * pace / 100, (self.me + f(self.O, a) - f(self.D, h) - edge / 2) * pace / 100
        gone = lambda t: sum(v for p, _, v in self.out.get(t, []) if p not in skip); th, ta = float(h in self.tired), float(a in self.tired)
        return ([c1, sh - sa, at, at * self.early, float(np.sign(c1) * max(abs(c1) - 15, 0)), ta - th, gone(a) - gone(h)],
                [self.mu + f(self.t, h) + f(self.t, a), sh + sa, float(self.early), max(abs(c1) - 12, 0), th + ta, self.level, 1.])

    def shift(self, team: str, skip: set[str] = frozenset()) -> float:
        """Points for the change in who has been playing. skip: men the injury report already covers."""
        return float(np.clip(sum(v for q, (_, v, _) in self.moves.get(str(team), {}).items() if q not in skip), -SHIFT_CAP, SHIFT_CAP))

    def shifted(self, team: str, skip: set[str] = frozenset()) -> str:
        """The change that matters most, in words."""
        rows = [(v, n, d) for q, (n, v, d) in self.moves.get(str(team), {}).items() if n and q not in skip and abs(d) >= .015]; total = self.shift(team, skip); rows = [r for r in rows if r[0] * total > 0]
        if abs(total) < .05 or not rows: return ""
        _, n, d = max(rows, key=lambda r: abs(r[0])); return f"{n} has played {'more' if d > 0 else 'less'} in the last 3 games than he has all season ({200 * d:+.0f} minutes a game), which {'helps' if total > 0 else 'hurts'}"

    def thin(self, team: str, skip: set[str] = frozenset()) -> float:
        """Points off the total for the men this team has been missing."""
        return THIN * sum(SAT[min(k, 6)] * v for q, (_, v, k) in self.values.get(str(team), {}).items() if k and q not in skip)

    def predict(self, home: str, away: str, neutral: bool = False, skip: set[str] = frozenset()) -> tuple[float, float]:
        m, t = self.features(home, away, neutral, skip); short = 2 * THIN * THIN_USUAL - self.thin(home, skip) - self.thin(away, skip) if self.values else 0.
        return float(np.dot(m, MARGIN)) + self.shift(home, skip) - self.shift(away, skip), float(np.dot(t, TOTAL)) + short

    def pieces(self, home: str, away: str, neutral: bool = False, skip: set[str] = frozenset()) -> dict[str, float]:
        """Points toward the home team that aren't team strength."""
        m = self.features(home, away, neutral, skip)[0]
        return {"home": 0. if neutral else self.home_points, "rest": m[5] * MARGIN[5], "missing": m[6] * MARGIN[6], "minutes": self.shift(home, skip) - self.shift(away, skip)}

    def why(self, home: str, away: str, neutral: bool = False, skip: set[str] = frozenset()) -> tuple[list, float, list]:
        """predict(), split up: margin pieces toward the home team, an average game's total, and total pieces."""
        f = lambda d, x: d.get(str(x), d[C.OTHER]); m, t = self.features(home, away, neutral, skip); real = [x for x in self.m if x != C.OTHER]; mid = lambda d: sum(d[x] for x in real) / max(len(real), 1)
        pace = self.mp + f(self.P, home) + f(self.P, away); mm, mt, mo, md = mid(self.m), mid(self.t), mid(self.O), mid(self.D); margin, total = [("home", 0. if neutral else self.home_points), ("mismatch", m[4] * MARGIN[4])], []
        for s, sign, x in (("home", 1, home), ("away", -1, away)):
            o, d, fast = (f(self.O, x) - mo) * pace / 100, (f(self.D, x) - md) * pace / 100, 2 * self.me * f(self.P, x) / 100
            em, et = (f(self.m, x) - mm - o - d) / 2, (f(self.t, x) - mt - o + d - fast) / 2      # what the score-only ratings see beyond offense, defense and pace: half each
            gone = sum(v for p, _, v in self.out.get(str(x), []) if p not in skip)
            margin += [(f"attack_{s}", sign * (MARGIN[0] * (o + em) + MARGIN[1] * o)), (f"defense_{s}", sign * (MARGIN[0] * (d + em) + MARGIN[1] * d)), (f"tired_{s}", -sign * MARGIN[5] * (str(x) in self.tired)), (f"missing_{s}", -sign * MARGIN[6] * gone), (f"minutes_{s}", sign * self.shift(x, skip))]
            total += [(f"attack_{s}", TOTAL[0] * (o + et) + TOTAL[1] * o), (f"defense_{s}", TOTAL[0] * (et - d) - TOTAL[1] * d), (f"pace_{s}", (TOTAL[0] + TOTAL[1]) * fast), (f"tired_{s}", TOTAL[4] * (str(x) in self.tired)), (f"missing_{s}", -self.thin(x, skip))]
        return margin, TOTAL[0] * (self.mu + 2 * mt) + TOTAL[1] * 2 * (self.me + mo - md) * self.mp / 100 + TOTAL[2] * t[2] + TOTAL[6] + (2 * THIN * THIN_USUAL if self.values else 0.), total + [("mismatch", TOTAL[3] * t[3]), ("level", TOTAL[5] * t[5])]

    def state(self) -> dict:
        near = lambda d: {k: round(float(v), 2) for k, v in d.items()}
        return {**super().state(), "O": near(self.O), "D": near(self.D), "P": near(self.P), "mu2": [round(self.me, 2), round(self.mp, 2)]}


def season_stats(g: pd.DataFrame, box: pd.DataFrame, before: str) -> dict[str, dict[str, float]]:
    """Each team's season so far, and what it allows. Totals, so big games count by their size."""
    g = g[g["day"] < before]; b = box.set_index(["gid", "t"]); rows = []
    for s, o in (("h", "a"), ("a", "h")):
        i = pd.DataFrame({"gid": g["gid"], "t": g[s], "o": g[o]}); mine = b.reindex(pd.MultiIndex.from_frame(i[["gid", "t"]])).reset_index(drop=True); them = b.reindex(pd.MultiIndex.from_frame(i[["gid", "o"]])).reset_index(drop=True).add_prefix("o_"); rows.append(pd.concat([i.reset_index(drop=True)[["t"]], mine, them], axis=1).dropna())
    s = pd.concat(rows).groupby("t").agg("sum", numeric_only=True); s["n"] = pd.concat(rows).groupby("t").size(); s = s[s["n"] >= 4]; q = pd.DataFrame(index=s.index)
    for p, o in (("", "o_"), ("o_", "")):
        c = lambda k: s[p + k]; q[p + "shoot"] = (c("fgm") + .5 * c("m3")) / c("fga"); q[p + "tov"] = c("tov") / (c("fga") - c("orb") + c("tov") + .44 * c("af")); q[p + "orb"] = c("orb") / (c("orb") + s[o + "drb"]); q[p + "line"] = c("af") / c("fga")
    q["three"] = s["m3"] / s["a3"]; q["three_share"] = s["a3"] / s["fga"]
    return q.to_dict("index")


def scoring_level(games: pd.DataFrame, before: str, rate) -> float:
    """How far totals have run from forecast over the last 10 game days, pulled toward zero. rate(day) gives a rating for that morning."""
    miss = n = 0.
    for day in sorted(games.loc[games["day"] < before, "day"].unique())[-10:]:
        r = rate(day); k = games[games["day"] == day]
        for x in k.itertuples(): miss += x.hs + x.as_ - r.features(x.h, x.a, x.neutral)[1][0]; n += 1
    return float(miss / (n + 100))


def load_state() -> dict:
    return json.loads(STATE.read_text())


def build_state(first: int, last: int, games) -> dict:
    """End-of-season ratings, run once a year. games(season) returns enrich()ed games."""
    prior = None
    for season in range(first, last + 1):
        g = games(season); end = (pd.Timestamp(g["day"].max()) + pd.Timedelta(days=1)).strftime("%Y-%m-%d"); prior = {**HoopsRating(g, end, prior).state(), "season": season}
    return prior
