"""Keep a pick only if it survives a second look: our number after learning from the books' past lines for him must still like the same side. Settings are the ones used for the NFL (half share) with the decay chosen on older games.
Props where any book had a different line are left out, because some of those lines were captured after tip-off."""
import traceback, math
import numpy as np, pandas as pd
from research.factor_lab import say, D
from research.factor_lab2 import boot
from research.underdogs import ex
from research import prop_unders as U, nba_overs as O
def main():
    from models import nba_props as P
    from models.nba_lineup import norm_name
    from research.nba_props_study import CUT, ET, X, features, fit
    d = features(); f = fit(d[d.date < CUT]); q = U.quotes("props_nba.csv.gz", ET, norm_name); ix = {k: i for i, k in enumerate(zip(d.date, d.name))}; q["i"] = [ix.get(k, -1) for k in zip(q.date, q.name)]; q = q[q.i >= 0]; one = q.groupby(["i", "stat"]).line.nunique(); z = U.table(q); z["clean"] = [one[(i, s)] == 1 for i, s in zip(z.i, z.stat)]; med = q.groupby(["i", "stat"]).agg(om=("o", "median"), um=("u", "median")).reset_index(); z = z.merge(med, on=["i", "stat"]); z["pid"] = d.pid.values[z.i]; z["mu"] = z["y"] = 0.
    for s in P.STATS: m = z.stat == s; i = z.i[m].values; z.loc[m, "mu"] = np.exp(X(d.iloc[i], s) @ np.array(f[s]["coef"])); z.loc[m, "y"] = d["y_" + s].values[i]
    z["w"] = (z.y > z.line) * 1.; z = z.sort_values("date", kind="stable").reset_index(drop=True); old, new = z.date < CUT, z.date >= CUT; sea = lambda x: int(x[:4]) + (x[5:7] >= "09"); U.W = {s: round(float(2.5 * np.sqrt(v.mu.mean() * (1 + P.ALPHA[s] * v.mu.mean()))), 2) for s, v in z[old].groupby("stat")}; say("units", U.W)
    z["mu2"] = z.mu * np.exp(O.past(z, .5, .85, 2., sea)); SH = {"pts": .142, "reb": .082, "ast": .055, "fg3m": .063, "pra": .175}; oc = lambda s, m, l: 1 / (1 + math.exp(-U.lg(P.prob_over(m, f[s]["alpha"], l)) - SH[s])); z["po"] = [oc(s, m, l) for s, m, l in zip(z.stat, z.mu, z.line)]; z["po2"] = [oc(s, m, l) for s, m, l in zip(z.stat, z.mu2, z.line)]
    for s in P.STATS:
        for lab, m in (("older", old), ("newer", new)): v = z[m & (z.stat == s)]; g = (v.y - v.mu) ** 2 - (v.y - v.mu2) ** 2; a = (v.y - v.mu).abs() - (v.y - v.mu2).abs(); lo, hi = boot(g.values, v.date.values); say("PROJ", s, lab, len(v), "rmse", round(float(np.sqrt(((v.y - v.mu) ** 2).mean())), 3), "->", round(float(np.sqrt(((v.y - v.mu2) ** 2).mean())), 3), "avg miss", round(float((v.y - v.mu).abs().mean()), 3), "->", round(float((v.y - v.mu2).abs().mean()), 3), "books", round(float((v.y - v.line).abs().mean()), 3), f"gain {g.mean():+.3f} ({lo:+.3f} to {hi:+.3f})")
    for lab, v in (("older", z[old & z.clean]), ("newer", z[new & z.clean])):
        for nm, need, cap in (("now", None, 9), ("second look agrees", 0., 9), ("second look agrees by 1.5", .015, 9), ("second look agrees by 3", .03, 9), ("now, no odd prices", None, .05), ("agrees, no odd prices", 0., .05), ("agrees by 3, no odd prices", .03, .05)):
            r = []
            for side, sg in (("o", 1), ("u", -1)):
                pr = v.p if side == "o" else 1 - v.p; g1, g2 = sg * (v.po - v.p), sg * (v.po2 - v.p); k = (g1 > .03) & (pr * v[side] > .99) & (v.n >= 3) & v[side].between(1.6, 2.6) & (v[side] / v[side + "m"] - 1 < cap)
                if need is not None: k &= g2 >= need
                r.append(v[k].assign(side=side, gap=g1[k], dc=v[side][k], win=(v.w if side == "o" else 1 - v.w)[k]))
            t = pd.concat(r).sort_values("gap", ascending=False).drop_duplicates(["ev", "i"]).groupby("ev").head(3); U.show(f"{lab} {nm:28s}", t)
try: main()
except Exception: say("ERROR", traceback.format_exc()[-1500:].replace("\n", " / "))
