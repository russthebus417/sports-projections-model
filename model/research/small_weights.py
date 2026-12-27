"""Do the rejected factors help at a small weight? Same data and same old/new split as factor_lab.py; only the weight changes."""
import numpy as np
from research import factor_lab as L
from research.factor_lab import say, fit
USED = {"nfl": {"wind", "cold", "hot", "dome", "turf"}, "nba": {"ref_total"}, "mlb": {"temp", "wind_out", "roof"}}      # already in the live model, or stand-ins for it
def judge(sport, d, target, base, factors, cut, lines=None):
    out = [f for f in factors if f not in USED.get(sport, ())]; base = base + [f for f in factors if f in USED.get(sport, ())]
    d = d.dropna(subset=[target] + base + out).reset_index(drop=True); old, new = d[d.season < cut], d[d.season >= cut]; out = [f for f in out if old[f].std() > 1e-9]
    a = fit(old[base].values.astype(float), old[target].values, 1.)(new[base].values.astype(float)); y = new[target].values; u, ix = np.unique(new.day.astype(str).values, return_inverse=True); W = np.random.default_rng(1).integers(0, len(u), (4000, len(u))); row = []
    b = fit(old[base + out].values.astype(float), old[target].values, 20.)(new[base + out].values.astype(float))
    for w in (.05, .1, .25, .5, 1.):
        g = (y - a) ** 2 - (y - a - w * (b - a)) ** 2; s, n = np.bincount(ix, g), np.bincount(ix); q = s[W].sum(1) / n[W].sum(1); row.append(f"{w:.0%}: {100 * g.mean() / np.mean((y - a) ** 2):+.3f}% ({(q > 0).mean():.0%} sure, moves {w * np.abs(b - a).mean():.2f})")
    say(f"SMALL {sport} {target}, {len(out)} rejected factors, {len(new)} unseen games | " + " | ".join(row))
L.judge = judge
for s in ("nfl", "nba", "nhl", "mlb", "soccer"):
    try: getattr(L, s)()
    except Exception as e: say("ERR", s, repr(e)[:200])
