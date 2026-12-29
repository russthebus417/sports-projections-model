"""This season's record of NBA prop lines against our projections, by player: the starting point for models/skill_props.py PAST."""
import json, traceback
import numpy as np, pandas as pd
from research.factor_lab import say
from research import prop_unders as U
from models import skill_props as K
def main():
    from models import nba_props as P
    from models.nba_lineup import norm_name
    from research.nba_props_study import ET, X, features
    d = features(); q = U.quotes("props_nba.csv.gz", ET, norm_name); q = q[q.date >= "2026-10-01"]; ix = {k: i for i, k in enumerate(zip(d.date, d.name))}; q["i"] = [ix.get(k, -1) for k in zip(q.date, q.name)]; z = U.table(q[q.i >= 0]).sort_values("date", kind="stable"); men = {}
    for s in P.STATS: m = z.stat == s; z.loc[m, "mu"] = np.exp(X(d.iloc[z.i[m]], s) @ np.array(P.COEF[s]))
    for r in z.itertuples(): K.past_add(men, d.name.values[r.i], r.stat, K.past_gap(r.stat, r.line, r.p, r.mu, "nba"), "nba")
    j = json.dumps(men, separators=(",", ":")); say("players", len(men), "last", z.date.max())
    for i in range(0, len(j), 3000): say("MEN", f"{i // 3000:04d}|" + j[i:i + 3000] + "|")
try: main()
except Exception: say("ERROR", traceback.format_exc()[-1500:].replace("\n", " / "))
