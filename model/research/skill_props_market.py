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
for sport, mk, F in (("nhl", nhl_features, K.NHL_FEATURES),):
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
    def lr(X, w):
        b = np.zeros(X.shape[1])
        for _ in range(50): p = expit(X @ b); b += np.linalg.solve(X.T @ (X * (p * (1 - p))[:, None]) + 1e-6 * np.eye(len(b)), X.T @ (w - p))
        return b
    C = {}; lg = lambda v: logit(np.clip(v, .01, .99)); one = lambda z, k: np.column_stack([np.ones(len(z)), lg(z.pm.values)] + ([lg(z.mp.values)] if k else []))
    for s in P:
        a, b = M[(M.stat == s) & M.tr], M[(M.stat == s) & ~M.tr]; w = b.win.values.astype(float); r = {}
        c0, c1 = lr(one(a, 0), a.win.values.astype(float)), lr(one(a, 1), a.win.values.astype(float)); C[s] = (c0, c1); l0, l1, lm = ll(expit(one(b, 0) @ c0), w), ll(expit(one(b, 1) @ c1), w), ll(b.pm.values, w)
        J(sport, s, "market only recalibrated", [round(float((l0 - lm).mean()), 5), boot(l0 - lm, b.date.values)], "model added on top", [round(float((l1 - l0).mean()), 5), boot(l1 - l0, b.date.values)], "coef", [round(float(x), 3) for x in c1])
        for lab, z in (("2024-25", b[b.date < "2026-09-01"]), ("2026-27", b[b.date >= "2026-09-01"])):
            if len(z) > 200: v = ll(expit(one(z, 1) @ c1), z.win.values) - ll(expit(one(z, 0) @ c0), z.win.values); J("   ", sport, s, lab, len(z), round(float(v.mean()), 5), boot(v, z.date.values))
    pmid = np.where(S.over, S.pm, 1 - S.pm); mmid = np.where(S.over, S.gap + S.pm, 1 - (S.gap + S.pm)); S["ev1"] = 0.; S["ev0"] = 0.
    for s in P:
        m = (S.stat == s).values; X = np.column_stack([np.ones(m.sum()), lg(pmid[m]), lg(mmid[m])]); p1, p0 = expit(X @ C[s][1]), expit(X[:, :2] @ C[s][0]); ov = S.over.values[m]
        S.loc[m, "ev1"] = np.where(ov, p1, 1 - p1) * S.o.values[m] - 1; S.loc[m, "ev0"] = np.where(ov, p0, 1 - p0) * S.o.values[m] - 1
    for lab, z in (("fit", S[S.tr]), ("test", S[~S.tr])):
        for th in (0, .02, .04):
            roi(z[(z.ev1 > th) & (z.o <= 4)], f"{sport} {lab} COMBINED ev>{th}"); roi(z[(z.ev0 > th) & (z.o <= 4)], f"{sport} {lab} price-only ev>{th}")
            if lab == "test":
                for s in P: roi(z[(z.ev1 > th) & (z.o <= 4) & (z.stat == s)], f"    {sport} {s} COMBINED ev>{th}")
    if sport == "nhl":
        J("SOG combine", [round(float(x), 5) for x in C["sog"][1]])
        for lab, z in (("fit", S[S.tr]), ("test", S[~S.tr])):
            for th in (.0, .01, .02, .03):
                t = z[(z.stat == "sog") & (z.ev1 > th) & (z.o <= 4)].sort_values("ev1", ascending=False).drop_duplicates(["ev", "pid"]).groupby("ev").head(3); roi(t, f"SITE sog top3 {lab} ev>{th}")
                if th == .02:
                    J("quantiles", lab, t.ev1.quantile([.2, .4, .6, .8]).round(4).tolist())
                    for lo, hi in ((.02, .03), (.03, .04), (.04, .06), (.06, 9)): roi(t[(t.ev1 >= lo) & (t.ev1 < hi)], f"STRENGTH {lab} {lo}..{hi}")
                if th == .02: roi(t[t.over], f"SITE   overs {lab}"); roi(t[~t.over], f"SITE   unders {lab}"); roi(t[t.n >= 2], f"SITE   2+ books {lab}"); roi(t[t.n == 1], f"SITE   1 book {lab}")
    for lab, z in (("fit", S[S.tr]), ("test", S[~S.tr])):
        J(sport, lab, "books at line", z.n.value_counts().sort_index().to_dict()); roi(z, f"{sport} {lab} every side at best price"); r = z[z.o.between(1.6, 2.6) & (z.gap > .03) & (z.price > -.01)]
        for nb in (3, 2):
            t = r[r.n >= nb].sort_values("gap", ascending=False).drop_duplicates(["ev", "pid"]).groupby("ev").head(3); roi(t, f"{sport} {lab} RULE books>={nb}")
            if nb == 3 and lab == "test":
                for s in P: roi(t[t.stat == s], f"{sport} {lab} RULE {s}")
        roi(z[(z.n >= 3) & z.price.between(.01, .05) & (z.o <= 3)], f"{sport} {lab} price only 1-5%")
