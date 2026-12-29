"""A better fix for losing NBA overs than dropping them. All settings fitted before 2026-03-16, judged after.
1. Past prop lines: move each projection part of the way to how the books have priced that player this season (tonight's line never used).
2. Chance = a + b*books + c*ours in log odds, per stat. It learns how much to trust each and how much the books overcharge overs.
3. Bet either side when that chance is worth at least X at the best price. Compared by side with the live rule."""
import traceback, math, json
import numpy as np, pandas as pd
from research.factor_lab import say, D
from research.factor_lab2 import boot
from research.underdogs import ex
from research import prop_unders as U
lg, LL = U.lg, U.LL
def lr(X, w):
    b = np.zeros(X.shape[1])
    for _ in range(60): p = ex(X @ b); b += np.linalg.solve(X.T @ (X * (p * (1 - p))[:, None]) + 1e-6 * np.eye(len(b)), X.T @ (w - p))
    return b
def past(z, share, decay, pull, season):
    """z sorted by date with i, stat, pid, line, p, mu. Returns the factor for each row from earlier days only."""
    st = {}; out = np.zeros(len(z)); buf = []; day = None; V = z[["date", "pid", "stat", "line", "p", "mu"]].values
    for k, (d, pid, s, line, p, mu) in enumerate(V):
        if d != day:
            for q, g in buf: a = st.get(q, (0., 0.)); st[q] = (a[0] * decay + g, a[1] * decay + 1)
            buf = []; day = d
        key = (season(d), pid, s); a = st.get(key); out[k] = share * a[0] / (a[1] + pull) if a else 0.
        buf.append((key, max(-.6, min(.6, math.log((line + (p - .5) * U.W[s]) / mu)))))
    return out
def picks(z, ch, ev, cap=3, lo=1.6, hi=2.6):
    r = []
    for side, c in (("o", z[ch]), ("u", 1 - z[ch])): e = c * z[side] - 1; k = (e >= ev) & (z.n >= 3) & z[side].between(lo, hi); r.append(z[k].assign(side=side, gap=e[k], dc=z[side][k], win=(z.w if side == "o" else 1 - z.w)[k]))
    t = pd.concat(r).sort_values("gap", ascending=False).drop_duplicates(["ev", "i"]); return t.groupby("ev").head(cap)
def main():
    from models import nba_props as P
    from models.nba_lineup import norm_name
    from research.nba_props_study import CUT, ET, X, features, fit
    d = features(); f = fit(d[d.date < CUT]); q = U.quotes("props_nba.csv.gz", ET, norm_name); ix = {k: i for i, k in enumerate(zip(d.date, d.name))}; q["i"] = [ix.get(k, -1) for k in zip(q.date, q.name)]; z = U.table(q[q.i >= 0]); z["pid"] = d.pid.values[z.i]; z["mu"] = z["y"] = 0.
    for s in P.STATS: m = z.stat == s; i = z.i[m].values; z.loc[m, "mu"] = np.exp(X(d.iloc[i], s) @ np.array(f[s]["coef"])); z.loc[m, "y"] = d["y_" + s].values[i]
    z["w"] = (z.y > z.line) * 1.; z = z.sort_values("date", kind="stable").reset_index(drop=True); U.W = {}; old, new = z.date < CUT, z.date >= CUT; sea = lambda x: int(x[:4]) + (x[5:7] >= "09")
    for s in P.STATS:      # how many units one full step of over chance is worth, so a line at 60/40 counts as a bit higher
        a = z[(z.stat == s) & old]; U.W[s] = round(float(2.5 * np.sqrt(a.mu.mean() * (1 + P.ALPHA[s] * a.mu.mean()))), 2)
        z.loc[z.stat == s, "adj"] = float(np.log(((a.line + (a.p - .5) * U.W[s]) / a.mu)).mean())
    say("units", U.W, "rows", int(old.sum()), int(new.sum())); best = None
    e = lambda k, m: float(((np.sqrt(z.y[k]) - np.sqrt(z.mu[k] * np.exp(m[k]))) ** 2).mean())
    for dec in (.85, .93, .97):
        for sh in (.35, .5, .7, .9):
            r = past(z, sh, dec, 2., sea); g = (z.y - z.mu) ** 2 - (z.y - z.mu * np.exp(r)) ** 2; o = {s: round(float(g[(z.stat == s) & old].mean() / ((z.y - z.mu) ** 2)[(z.stat == s) & old].mean() * 100), 2) for s in P.STATS}; n = {s: round(float(g[(z.stat == s) & new].mean() / ((z.y - z.mu) ** 2)[(z.stat == s) & new].mean() * 100), 2) for s in P.STATS}; v = np.mean(list(o.values())); say("past lines decay", dec, "share", sh, "% of squared error gone older", o, "newer", n)
            if best is None or v > best[0]: best = (v, dec, sh, r)
    say("chosen on older", best[1:3]); z["mu2"] = z.mu * np.exp(best[3]); C = {}
    for c, m in (("po", "mu"), ("po2", "mu2")): z[c] = [min(max(P.over_chance(s, a, l) if hasattr(P, "over_chance") else P.prob_over(a, P.ALPHA[s], l), .01), .99) for s, a, l in zip(z.stat, z[m], z.line)]
    for nme, cols in (("books only", ["p"]), ("books + ours", ["p", "po"]), ("books + ours with past lines", ["p", "po2"]), ("both kinds", ["p", "po", "po2"])):
        k = "c" + str(len(cols)) + cols[-1]; z[k] = 0.
        for s in P.STATS:
            M = lambda v: np.c_[np.ones(len(v)), *[lg(v[c].values) for c in cols]]; a, b = z[(z.stat == s) & old], z[(z.stat == s) & new]; co = lr(M(a), a.w.values); C[(k, s)] = co; z.loc[z.stat == s, k] = ex(M(z[z.stat == s]) @ co)
        b = z[new]; g = LL(b.p, b.w) - LL(b[k], b.w); lo, hi = boot(g.values, b.date.values); say("CHANCE", nme, "newer error", round(float(LL(b[k], b.w).mean()), 5), "books", round(float(LL(b.p, b.w).mean()), 5), f"gain {g.mean():+.5f} ({lo:+.5f} to {hi:+.5f})", "real over", round(float(b.w.mean()), 3), "says", round(float(b[k].mean()), 3), {s: [round(float(x), 3) for x in C[(k, s)]] for s in P.STATS})
        for ev in (0., .01, .02, .03):
            for lab, v in (("older", z[old]), ("newer", z[new])): U.show(f"  PICKS {nme} worth {ev} {lab}", picks(v, k, ev))
    for lab, v in (("older", z[old]), ("newer", z[new])):
        for c in ("po", "po2"): U.show(f"LIVE RULE {lab} {c}", U.pick(v, c, .03))
if __name__ == "__main__":
    try: main()
    except Exception: say("ERROR", traceback.format_exc()[-1500:].replace("\n", " / "))
