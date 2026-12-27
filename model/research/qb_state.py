"""Rebuild models/nfl_qb_state.json: every quarterback's faded totals through 2025, designed runs included."""
import json
import numpy as np, pandas as pd
from data import advanced
from models import nfl_rating as N
raw = {y: advanced.nflverse_pbp(y) for y in range(2016, 2026)}; old = N._state()["qb"]; T = N.clock(2025, 22)
def passes_only(p):
    p = p[p.epa.notna() & p.posteam.notna() & ((p["pass"] == 1) | (p["rush"] == 1))]
    qb = np.where(p.passer_player_id.notna(), p.passer_player_id, np.where(p.qb_scramble == 1, p.rusher_player_id, None))
    d = pd.DataFrame({"season": p.season, "week": p.week, "team": p.posteam, "qb": qb, "e": p.epa.clip(-4, 4), "n": 1.0}); return d[d.qb.notna()].groupby(["season", "week", "team", "qb"], as_index=False).sum()
def fade(d):
    f = .5 ** ((T - N.clock(d.season, d.week)) / N.QB_HALF); x = d.assign(e=d.e * f, n=d.n * f).groupby("qb")[["e", "n"]].sum(); return x
for start in (2016, 2018, 2019, 2020):
    x = fade(pd.concat([passes_only(raw[y]) for y in raw if y >= start])); k = [q for q in old if q in x.index]
    print("PROP check start", start, "matched", len(k), "of", len(old), "max diff e", round(max(abs(x.e[q] - old[q][0]) for q in k), 2), "n", round(max(abs(x.n[q] - old[q][1]) for q in k), 2))
    if start == 2016: pass
best = min((2016, 2018, 2019, 2020), key=lambda s: sum(abs(fade(pd.concat([passes_only(raw[y]) for y in raw if y >= s])).n.reindex(list(old)).fillna(0) - pd.Series({q: v[1] for q, v in old.items()}))))
new = fade(pd.concat([N.dropbacks(raw[y]) for y in raw if y >= best])); print("PROP start used", best)
keep = {q: [round(float(new.e[q]), 1), round(float(new.n[q]), 1)] for q in old if q in new.index}; items = list(keep.items()); print("PROP kept", len(items))
for i in range(0, len(items), 25): print("PROP STATE", json.dumps(dict(items[i:i + 25]), separators=(",", ":")))
P = pd.concat([N.dropbacks(raw[2025])]); print("PROP rows ok", len(P))
