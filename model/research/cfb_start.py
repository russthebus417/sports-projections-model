"""College football: fit and test starting ratings from each team's opening-day roster (college_football_start.py), replaying the live code.

Reads per season: cfb_schedule, team_box, betting (ESPN lines), player_box and game_rosters files from sportsdataverse, in folders A and B.
    python model/research/cfb_start.py A B
Each season from 2022 uses weights fitted on earlier seasons only. Box-score weights are the live ones, fitted through 2021.
"""
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import college_football_start as F
from models import college_rating as C

A, B = map(Path, sys.argv[1:3]); YEARS = range(2016, 2027); N = list(F.NAMES)
games = lambda y: C.tidy("ncaaf", pd.read_csv(A / f"cfb_schedule_{y}.csv", low_memory=False))
box = lambda y: pd.read_csv(A / f"team_box_{y}.csv", low_memory=False)


def lines(y):
    d = pd.read_csv(A / f"betting_{y}.csv").drop_duplicates("game_id"); return dict(zip(d["game_id"].astype(str), -d["home_team_spread"]))


def opening(y):
    r = pd.read_csv(B / f"gr_{y}.csv", usecols=["athlete_id", "team_id", "game_id"], low_memory=False).dropna().astype(int).astype(str); g = games(y)
    r["at"] = r["game_id"].map(dict(zip(g["gid"], g["start"]))); r = r.dropna(); r = r[r["at"] == r.groupby("team_id")["at"].transform("min")]
    return {t: set(x) for t, x in r.groupby("team_id")["athlete_id"]}


def season(args):
    y, prior, feats, coef = args; F.COEF = coef; p, q = prior; g, b, cm = games(y), box(y), lines(y); st = F.starts(feats, p); out = []
    for day, k in g.groupby("day"):
        now, new = (C.add_box(C.CollegeRating("ncaaf", g, day, p, s), g, b, day, q, s) for s in (None, st)); n = now.games
        for r in k.itertuples():
            out.append((y, r.gid, r.h in p["m"], r.a in p["m"], min(n.get(r.h, 0), n.get(r.a, 0)), r.hs - r.as_, cm.get(r.gid), now.predict(r.h, r.a, r.neutral)[0], new.predict(r.h, r.a, r.neutral)[0]))
    return out


if __name__ == "__main__":
    st, ends, p, q = {}, {}, {}, {}
    for y in range(2015, 2027):
        g = games(y); d = C.deserved(g, box(y)); end = (pd.Timestamp(g["day"].max()) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
        p, q = C.CollegeRating("ncaaf", g, end, p).state(), C.CollegeRating("ncaaf", d, end, q).state(); st[y] = (p, q); ends[str(y)] = F.mixed(p, q)
    feats, X, Y, S = {}, [], [], []
    for y in YEARS:
        last = F.players(pd.read_csv(B / f"pb_{y - 1}.csv", low_memory=False)); tot = F.totals(last); ros = opening(y)
        feats[y] = {t: f for t in st[y - 1][0]["m"] if t != C.OTHER and t in ros and (f := F.features(t, ros[t], last, tot, ends, y))}
        seen, cm = {}, lines(y)
        for r in games(y).itertuples():
            n = max(seen.get(r.h, 0), seen.get(r.a, 0)); seen[r.h] = seen.get(r.h, 0) + 1; seen[r.a] = seen.get(r.a, 0) + 1; h, a, c = feats[y].get(r.h), feats[y].get(r.a), cm.get(r.gid)
            if h and a and n <= 1 and c == c and c is not None: X.append([h[k] - a[k] for k in N]); Y.append(c - (0 if r.neutral else 2.3)); S.append(y)
    X, Y, S = np.array(X), np.array(Y), np.array(S); fit = lambda upto: tuple(np.linalg.lstsq(X[S <= upto], Y[S <= upto], rcond=None)[0].round(3)); print("weights through 2026", len(Y), dict(zip(N, fit(2026))))
    with ProcessPoolExecutor(5) as ex: d = pd.DataFrame(sum(ex.map(season, [(y, st[y - 1], feats[y], fit(y - 1)) for y in range(2022, 2027)]), []), columns=["y", "gid", "own_h", "own_a", "n", "won", "close", "now", "new"])
    own = d["own_h"] & d["own_a"]; miss = lambda x, c: round(float(np.sqrt(((x["won"] - x[c]) ** 2).mean())), 3); rng = np.random.default_rng(0)
    for name, x in [("all", d[own & d["close"].notna()]), *((f"{lo}-{hi} games", d[own & d["close"].notna() & d["n"].between(lo, hi)]) for lo, hi in ((0, 0), (1, 1), (2, 3), (4, 6), (7, 20))), ("against unlisted teams", d[d["own_h"] ^ d["own_a"]])]:
        g = ((x["won"] - x["now"]) ** 2 - (x["won"] - x["new"]) ** 2).values; b = [g[rng.integers(0, len(g), len(g))].mean() for _ in range(1000)]
        print(f"{name:24}{len(x):6} miss {miss(x, 'now')} -> {miss(x, 'new')}, close {miss(x, 'close') if x['close'].notna().all() else '-'}, gain {g.mean():.2f} ({np.percentile(b, 5):.2f} to {np.percentile(b, 95):.2f})", x.assign(g=g).groupby("y")["g"].mean().round(1).to_dict())
