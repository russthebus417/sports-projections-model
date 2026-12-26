"""NFL and NHL player projections against real prop prices. The selection rule is the one already fixed for the NBA."""
import json
import numpy as np, pandas as pd
from models import skill_props as K
from models.nba_props import prob_over
from models.nba_lineup import norm_name
from research.edge_study import boot, expit, ll, logit
from research.skill_props_study import fit_all, nfl_features, nhl_features, split
from zoneinfo import ZoneInfo
ET = ZoneInfo("America/New_York"); BOOKS = {49, 68, 69, 71, 75}; dec = lambda a: 1 + (a / 100 if a > 0 else 100 / -a)
J = lambda *a: print("PROP", *[json.dumps(x) if isinstance(x, (dict, list)) else x for x in a], flush=True)
def roi(b, tag):
    if len(b) < 25: return J(tag, len(b))
    J(tag, len(b), "won", round(float(b.win.mean()), 3), "expected", round(float(b.pm.mean()), 3), "return", round(float(b.ret.mean()), 4), boot(b.ret.values, b.date.values))
for sport, mk, F in (("nfl", nfl_features, K.NFL_FEATURES), ("nhl", nhl_features, K.NHL_FEATURES)):
    d = mk().reset_index(drop=True); P = fit_all(d, F, split(sport, d))
    q = pd.read_csv(f"research/data/props_{sport}.csv.gz"); q = q[q.book.isin(BOOKS)]
    if sport == "nfl": q = q[~((q.season == 2026) & (q.week >= 16))]
    short = (lambda n: n) if sport == "nfl" else (lambda n: n.split()[0][0] + " " + n.split()[-1] if n else n)
    q["date"] = pd.to_datetime(q.start, utc=True).dt.tz_convert(ET).dt.strftime("%Y-%m-%d"); q["name"] = q.player.map(norm_name).map(short); d["key"] = d.name.map(short)
    dup = d.duplicated(["date", "key", "stat"], keep=False); ix = {k: i for i, k in zip(d.index[~dup], zip(d.date[~dup], d.key[~dup], d.stat[~dup]))}
    amb = q.groupby(["date", "name"]).player.nunique(); q = q[~pd.MultiIndex.from_frame(q[["date", "name"]]).isin(amb[amb > 1].index)]
    q["o"], q["u"] = q.over.map(dec), q.under.map(dec); q["t"] = 1 / q.o + 1 / q.u; q = q[q.t.between(1, 1.15)]; q["p"] = 1 / q.o / q.t
    q["i"] = [ix.get(k, -1) for k in zip(q.date, q.name, q.stat)]; J(sport, "prices", len(q), "matched", round(float((q.i >= 0).mean()), 3)); q = q[q.i >= 0]
    d["mu"] = 0.
    for s in P: m = d.stat == s; d.loc[m, "mu"] = np.exp(d.loc[m, list(F)].values @ np.array(P[s]["coef"]))
    mu, y, D, pid, tr = d.mu.values, d.y.values, d.date.values, d.pid.values, split(sport, d).values; M, S = [], []
    for (i, s), g in q.groupby(["i", "stat"]):
        g = g.assign(z=(g.p - .5).abs()).sort_values("z").drop_duplicates("book"); c = g.line.value_counts(); L = float(c.index[0]); at = g[g.line == L]; pm = expit(logit(at.p.values).mean())
        mp = K.over_from_table(P[s]["table"], mu[i], L) if "table" in P[s] else prob_over(mu[i], P[s]["alpha"], L)
        if y[i] != L: M.append((D[i], tr[i], s, len(at), pm, mp, y[i] > L, L, y[i], mu[i]))
        for over in (True, False):
            col = at.o if over else at.u; b = at.loc[col.idxmax()]; o = float(col.max()); oth = at[at.book != b.book]; pk = lambda v: v if over else 1 - v
            po = expit(logit(oth.p.values).mean()) if len(oth) else pm; w = y[i] > L if over else y[i] < L
            S.append((D[i], tr[i], g.event.iloc[0], pid[i], s, over, len(at), o, 0. if y[i] == L else o - 1 if w else -1., pk(po) * o - 1, pk(mp) - pk(pm), pk(pm), float(w)))
    M = pd.DataFrame(M, columns="date tr stat n pm mp win line y mu".split()); S = pd.DataFrame(S, columns="date tr ev pid stat over n o ret price gap pm win".split())
    for s in P:
        a, b = M[(M.stat == s) & M.tr], M[(M.stat == s) & ~M.tr]
        if len(b) < 50: J(sport, s, len(a), len(b)); continue
        W = np.round(np.arange(0, 1.01, .02), 2); bl = lambda v, z: expit(v * logit(np.clip(z.mp.values, .01, .99)) + (1 - v) * logit(z.pm.values)); w = float(W[np.argmin([ll(bl(v, a), a.win.values).mean() for v in W])]); gn = ll(bl(w, b), b.win.values) - ll(b.pm.values, b.win.values)
        J(sport, s, {"n": [len(a), len(b)], "w": w, "ll_model": round(float(ll(np.clip(b.mp.values, .01, .99), b.win.values).mean()), 4), "ll_market": round(float(ll(b.pm.values, b.win.values).mean()), 4), "blend_gain": [round(float(gn.mean()), 5), boot(gn, b.date.values)], "over": [round(float(b.win.mean()), 3), round(float(b.pm.mean()), 3), round(float(b.mp.mean()), 3)]})
    for lab, z in (("fit", S[S.tr]), ("test", S[~S.tr])):
        J(sport, lab, "books at line", z.n.value_counts().sort_index().to_dict()); roi(z, f"{sport} {lab} every side at best price"); r = z[z.o.between(1.6, 2.6) & (z.gap > .03) & (z.price > -.01)]
        for nb in (3, 2):
            t = r[r.n >= nb].sort_values("gap", ascending=False).drop_duplicates(["ev", "pid"]).groupby("ev").head(3); roi(t, f"{sport} {lab} RULE books>={nb}")
            if nb == 3 and lab == "test":
                for s in P: roi(t[t.stat == s], f"{sport} {lab} RULE {s}")
        roi(z[(z.n >= 3) & z.price.between(.01, .05) & (z.o <= 3)], f"{sport} {lab} price only 1-5%")
