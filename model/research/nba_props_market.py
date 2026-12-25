"""Prop projections against real prop prices: accuracy, betting the model, and price shopping."""
import json
from collections import defaultdict
import numpy as np, pandas as pd
from models import nba_props as P
from models.nba_lineup import norm_name
from research.nba_props_study import CUT, ET, X, features, fit
from research.edge_study import boot, expit, ll, logit
BOOKS = {49: "Caesars", 68: "DraftKings", 69: "FanDuel", 71: "BetRivers", 75: "BetMGM"}
dec = lambda a: 1 + (a / 100 if a > 0 else 100 / -a)
J = lambda *a: print("PROP", *[json.dumps(x) if isinstance(x, (dict, list)) else x for x in a], flush=True)

def roi(b, tag):
    if len(b) < 25: return J(tag, len(b))
    r = np.array([x[0] for x in b]); d = np.array([x[1] for x in b]); J(tag, len(b), round(float(r.mean()), 4), boot(r, d))

if __name__ == "__main__":
    d = features(); f = fit(d[d.date < CUT]); J("fit", f)
    for s in P.STATS: d["mu_" + s] = np.exp(X(d, s) @ np.array(f[s]["coef"]))
    q = pd.read_csv("research/data/props_nba.csv.gz"); J("status", q.status.value_counts().to_dict())
    q["date"] = pd.to_datetime(q.start, utc=True).dt.tz_convert(ET).dt.strftime("%Y-%m-%d"); q["name"] = q.player.map(norm_name)
    q["o"], q["u"] = q.over.map(dec), q.under.map(dec); q["tot"] = 1 / q.o + 1 / q.u; q = q[q.tot.between(1, 1.12)]; q["p"] = 1 / q.o / q.tot
    n = q[q.book.isin(BOOKS)].groupby(["event", "name", "stat", "book"]).size(); J("lines per book", n.value_counts().head(5).to_dict())
    ix = {(a, b): i for i, (a, b) in enumerate(zip(d.date, d.name))}; J("dup names", len(d) - len(ix))
    k = [ix.get(z, -1) for z in zip(q.date, q.name)]; q["i"] = k
    J("matched share", round(float((q.i >= 0).mean()), 3)); q = q[q.i >= 0]
    al = {s: f[s]["alpha"] for s in P.STATS}; rows, shop, seen = [], [], defaultdict(set)
    Y = {s: d["y_" + s].values for s in P.STATS}; M = {s: d["mu_" + s].values for s in P.STATS}; D = d.date.values
    for (i, s), g in q[q.book.isin(BOOKS)].groupby(["i", "stat"]):
        # one main line per book: the most evenly priced
        g = g.assign(z=(g.p - .5).abs()).sort_values("z").drop_duplicates("book"); y = Y[s][i]
        lines = g.line.value_counts(); L = float(lines.index[0]); at = g[g.line == L]; pm = expit(logit(at.p.values).mean()); mp = P.prob_over(M[s][i], al[s], L)
        rows.append((D[i], s, L, len(g), len(at), pm, mp, M[s][i], y, at.o.max(), at.u.max(), at.o.median(), at.u.median()))
        for r in g.itertuples():
            oth = at_l = g[(g.line == r.line) & (g.book != r.book)]
            if len(oth) < 2: continue
            po = expit(logit(oth.p.values).mean())
            for pp, o, win in ((po, r.o, y > r.line), (1 - po, r.u, y < r.line)):
                shop.append((D[i], s, r.book, len(oth), pp * o - 1, o, 0. if y == r.line else o - 1 if win else -1., pp, (i, s)))
    m = pd.DataFrame(rows, columns="date stat line books same pm mp mu y bo bu mo mu_ ".split()); m["win"] = (m.y > m.line) * 1.; m = m[m.y != m.line]
    J("markets", len(m), "books quoting", m.books.value_counts().sort_index().to_dict()); W = {}
    for s in P.STATS:
        a, b = m[(m.stat == s) & (m.date < CUT)], m[(m.stat == s) & (m.date >= CUT)]
        grid = np.round(np.arange(-.1, 1.01, .02), 2); bl = lambda v, z: expit(v * logit(z.mp.values) + (1 - v) * logit(z.pm.values))
        w = float(grid[np.argmin([ll(bl(v, a), a.win.values).mean() for v in grid])]); W[s] = max(w, 0)
        gn = ll(bl(W[s], b), b.win.values) - ll(b.pm.values, b.win.values)
        J(s, {"n": [len(a), len(b)], "w": w, "ll_model": round(float(ll(b.mp.values, b.win.values).mean()), 5), "ll_market": round(float(ll(b.pm.values, b.win.values).mean()), 5), "blend_gain": [round(float(gn.mean()), 5), boot(gn, b.date.values)],
              "mae_line": round(float((b.y - b.line).abs().mean()), 3), "mae_model": round(float((b.y - b.mu).abs().mean()), 3), "over_rate": round(float(b.win.mean()), 4), "market_over": round(float(b.pm.mean()), 4), "model_over": round(float(b.mp.mean()), 4)})
    m["pb"] = m.mp; J("bet model, best price among books at the main line")
    for lab, z in (("fit", m[m.date < CUT]), ("test", m[m.date >= CUT])):
        for th in (.03, .06, .1):
            for mode in ("model", "blend"):
                w = z.stat.map(W).values if mode == "blend" else 1.; p = expit(w * logit(z.mp.values) + (1 - w) * logit(z.pm.values)); bets = []
                for pp, r in zip(p, z.itertuples()):
                    for a, o, wn in ((pp, r.bo, r.win == 1), (1 - pp, r.bu, r.win == 0)):
                        if a * o - 1 > th: bets.append((o - 1 if wn else -1., r.date)); break
                roi(bets, f"{mode} {lab} ev>{th}")
    s = pd.DataFrame(shop, columns="date stat book others ev o ret p key".split()); J("SHOP all quotes", len(s), round(float(s.ret.mean()), 4))
    best = s.sort_values("ev", ascending=False).drop_duplicates(["key"])
    for lab, z in (("fit", best[best.date < CUT]), ("test", best[best.date >= CUT]), ("all", best)):
        for lo, hi in ((-1, 0), (0, .01), (.01, .03), (.03, .05), (.01, .05), (.05, .1), (.1, 9)):
            c = z[(z.ev >= lo) & (z.ev < hi) & (z.o <= 3)]; roi(list(zip(c.ret, c.date)), f"shop {lab} {lo}..{hi}")
    c = best[(best.ev >= .01) & (best.ev < .05) & (best.o <= 3)]
    for col in ("stat", "book", "others"):
        for v, z in c.groupby(col): roi(list(zip(z.ret, z.date)), f"shop {col} {BOOKS.get(v, v)}")
    idx = {}
