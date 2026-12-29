"""The version that won in college basketball, for the four pro leagues: rate how far earlier closing lines sat from OUR number, move part way. Nothing is fitted to results."""
import traceback, json
import numpy as np, pandas as pd
from research.factor_lab import say, D
from research.factor_lab2 import boot
from research import past_lines as P, past_lines2 as Q2
lg, sg = P.logit, P.sg
def shares(tag, d, o, c, y, sign, win):
    d = d.reset_index(drop=True).copy(); d["d"] = d[c] - d[o]; L = (lambda q, f: -(q[y] * np.log(sg(f)) + (1 - q[y]) * np.log(1 - sg(f)))) if win else (lambda q, f: (q[y] - f) ** 2); m = lambda q, f: round(float(L(q, f).mean() if win else np.sqrt(L(q, f).mean())), 4)
    d[["date", "h", "a", o, c, y]].to_csv(D / ("pastlines_" + tag.split()[0] + "_" + tag.split()[1] + "_" + o + ".csv"), index=False)
    for half in (15, 30, 60):
        for lam in (1., 3.):
            q = d.assign(r=P.ratings(d, "d", half, lam, sign, 0)).dropna(subset=["r", o, c, y])
            for s in (.35, .5, .7):
                f = q[o] + s * q.r; g = L(q, q[o]) - L(q, f); lo, hi = boot(g.values, q.date.values); say(tag, "half", half, "pull", lam, "share", s, "n", len(q), "miss", m(q, q[o]), "->", m(q, f), "close", m(q, q[c]), f"gain {g.mean():+.4f} ({lo:+.4f} to {hi:+.4f})", g.groupby(q.date.str[:4]).mean().round(4).to_dict())
if __name__ == "__main__":
    Q2.shares = shares
    for f, s in ((Q2.full, "nhl"), (Q2.full, "mlb"), (Q2.fixed, "nfl"), (Q2.fixed, "nba")):
        try: f(s)
        except Exception: say(s, "ERROR", traceback.format_exc()[-900:].replace("\n", " / "))
