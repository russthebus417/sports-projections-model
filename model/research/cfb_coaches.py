"""What a college football head coach is worth: bowl stand-ins, and whether a coach's teams keep beating our number. README has the results.

    python cfb_coaches.py games.pkl cfb_coach_seasons.csv [seed.json]
games.pkl: one row a game with season, hn, an (full team names), full (our margin), cm (closing margin), ym (result), bowl (true or false). It is not kept in the repo.
cfb_coach_seasons.csv: github.com/sportsdataverse/cfbfastR-cfb-data. The published stand-in counts also used that repo's hand-checked cfb_coach_runs.csv, so this shorter version comes out slightly different.
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from college_coaches import DOUBT, LEAST, STAND_IN, WEIGHT, school

b = pd.read_pickle(sys.argv[1]).dropna(subset=["cm", "ym", "full"]).reset_index(drop=True); c = pd.read_csv(sys.argv[2])
names = {n: school(n, set(c.school)) for n in set(b.hn) | set(b.an)}; main, extra = {}, {}
for (s, y), q in c.groupby(["school", "season"]):
    q = q.sort_values("games", ascending=False); main[s, y] = q.coach.iloc[0]; extra[s, y] = bool((q.games.iloc[1:] <= 2).any())
for s, n in (("h", "hn"), ("a", "an")):
    b[s + "c"] = [main.get((names[t], y)) for t, y in zip(b[n], b.season)]; b[s + "f"] = [bool(w and extra.get((names[t], y))) for t, y, w in zip(b[n], b.season, b.bowl)]
b["own"] = b.ym - b.full
r = pd.concat([pd.DataFrame({"c": b[s + "c"], "season": b.season, "v": k * b.own}) for s, k in (("h", 1), ("a", -1))]).dropna()
t = r.groupby(["c", "season"]).v.agg(["sum", "size"])


def rate(who, y):
    if who is None or who not in t.index.get_level_values(0): return 0.
    p = t.loc[who]; p = p[p.index < y]; n = p["size"].sum(); return p["sum"].sum() / (n + DOUBT) if n >= LEAST else 0.


R = {k: rate(*k) for k in t.index}
x = np.array([(0 if hf else R.get((h, y), 0)) - (0 if af else R.get((a, y), 0)) for h, a, y, hf, af in zip(b.hc, b.ac, b.season, b.hf, b.af)]); f = b.hf.astype(int) - b.af.astype(int); new = b.season >= 2022
for w, k in ((0, 0), (WEIGHT, 0), (0, STAND_IN), (WEIGHT, STAND_IN)):
    p = b.full + w * x - k * f; print(f"weight {w}, stand-in {k}: to the close {(b.cm - p)[new].abs().mean():.3f}, result RMSE {((b.ym - p)[new] ** 2).mean() ** .5:.3f}, stand-in bowls to the close {(b.cm - p)[new & (f != 0)].abs().mean():.2f}")
if len(sys.argv) > 3:
    out = {}
    for (who, y), v in t.iterrows(): out.setdefault(who, {})[str(y)] = [round(float(v["sum"]), 1), int(v["size"])]
    Path(sys.argv[3]).write_text(json.dumps({"about": "College football head coaches: [points his teams beat our number by, games] each season. Coaches: SportsDataverse (CC BY 4.0).", "coaches": dict(sorted(out.items()))}, separators=(",", ":")))
