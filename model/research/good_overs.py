"""Which NBA overs win as often as their price says, or more? Every prop with 3+ books, split by things known before tip. Older games suggest, newer games (from 2026-03-16) decide.
"beats price" = how often the over really hit minus the books' fair chance. Return = at the middle book's price, and at the best price."""
import traceback, math
import numpy as np, pandas as pd
from research.factor_lab import say, D
from research.factor_lab2 import boot
from research.underdogs import ex
from research import prop_unders as U
def main():
    from models import nba_props as P
    from models.nba_lineup import norm_name
    from research.nba_props_study import CUT, ET, X, features, fit
    d = features(); f = fit(d[d.date < CUT]); q = U.quotes("props_nba.csv.gz", ET, norm_name); ix = {k: i for i, k in enumerate(zip(d.date, d.name))}; q["i"] = [ix.get(k, -1) for k in zip(q.date, q.name)]; q = q[q.i >= 0]; out = []
    for (i, s), g in q.groupby(["i", "stat"]):
        c = g.line.value_counts(); L = float(c.index[0]); a = g[g.line == L]
        if L % 1 == .5 and len(a) >= 3: o, u = np.sort(a.o.values), np.sort(a.u.values); out.append((i, s, a.date.iloc[0], a.event.iloc[0], L, len(a), float(ex(U.lg(a.p.values).mean())), o[-1], float(np.median(o)), o[-2], u[-1], float(np.median(u)), u[-2], float(g.line.mean() - L)))
    z = pd.DataFrame(out, columns="i stat date ev line n p o om o2 u um u2 lean".split()); g = lambda c: np.array([d[f"{s}:{c}"].values[i] for i, s in zip(z.i, z.stat)]); z["pid"] = d.pid.values[z.i]; z["y"] = [d["y_" + s].values[i] for i, s in zip(z.i, z.stat)]; z["w"] = (z.y > z.line) * 1.
    z["mu"] = 0.
    for s in P.STATS: m = z.stat == s; z.loc[m, "mu"] = np.exp(X(d.iloc[z.i[m]], s) @ np.array(f[s]["coef"]))
    z["po"] = [1 / (1 + math.exp(-U.lg(P.prob_over(m, f[s]["alpha"], l)) - .1)) for m, s, l in zip(z.mu, z.stat, z.line)]; z["gap"] = z.po - z.p; z["vac"] = g("vacated"); z["b2b"] = g("b2b"); z["home"] = g("home"); z["mins"] = np.exp(g("log_minutes")); z["trend"] = g("log_recent_minutes") - g("log_minutes"); z["odd"] = z.o / z.om - 1; z["oddu"] = z.u / z.um - 1
    z = z.sort_values("date", kind="stable"); z["season"] = [int(x[:4]) + (x[5:7] >= "09") for x in z.date]; z["was"] = z.groupby(["season", "pid", "stat"]).line.transform(lambda v: v.shift().ewm(halflife=5).mean()); z["move"] = np.log(z.line / z.was); old, new = z.date < CUT, z.date >= CUT; say("props", int(old.sum()), int(new.sum()))
    def row(tag, k, side="o"):
        r = []
        for m in (old, new):
            v = z[k & m]
            if len(v) < 150: r.append("few " + str(len(v))); continue
            w, p = (v.w, v.p) if side == "o" else (1 - v.w, 1 - v.p); b = (w - p).values; lo, hi = boot(b, v.date.values); r.append(f"n {len(v)} beats price {b.mean():+.3f} ({lo:+.3f} to {hi:+.3f}) return mid {(w * v[side + 'm'] - 1).mean():+.3f} best {(w * v[side] - 1).mean():+.3f}")
        say({"o": "OVER ", "u": "UNDER"}[side], f"{tag:34s}", "older", r[0], "| newer", r[1])
    Z = lambda c, a, b: (z[c] >= a) & (z[c] < b)
    for side in ("o", "u"):
        row("all", z.p > 0, side)
        for s in P.STATS: row(s, z.stat == s, side)
        for lab, c, cuts in (("teammates out", "vac", (-9, .05, .15, .25, .35, 9)), ("line vs his recent lines", "move", (-9, -.2, -.08, .08, .2, .35, 9)), ("minutes trend", "trend", (-9, -.12, .12, 9)), ("price stands out (over)", "odd", (-1, .02, .05, .1, 9)), ("price stands out (under)", "oddu", (-1, .02, .05, .1, 9)), ("fair chance of over", "p", (0, .42, .47, .5, .53, .58, 1)), ("our gap", "gap", (-1, -.1, -.05, 0, .05, .1, 1)), ("other books' line above/below", "lean", (-9, -.05, .05, 9)), ("minutes", "mins", (0, 20, 28, 33, 50)), ("back to back", "b2b", (-1, .5, 2))):
            for a, b in zip(cuts[:-1], cuts[1:]): row(f"{lab} {a} to {b}", Z(c, a, b), side)
        s_ = (lambda k: k) ; big = z.vac >= .2
        for tag, k in (("teammates out + we like it .03", big & (z.gap > .03)), ("teammates out + line barely moved", big & Z("move", -.08, .08)), ("line up a lot + we like it", (z.move > .2) & (z.gap > .03)), ("we like it, normal price", (z.gap > .05) & (z.odd < .05)), ("we like it, price stands out", (z.gap > .05) & (z.odd >= .05)), ("higher line elsewhere + we like it", (z.lean > .05) & (z.gap > .03)), ("we dislike it", z.gap < -.05), ("we dislike it, price stands out", (z.gap < -.05) & (z.oddu >= .05))): row(tag, k, side)
try: main()
except Exception: say("ERROR", traceback.format_exc()[-1500:].replace("\n", " / "))
