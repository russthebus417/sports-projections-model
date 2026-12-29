"""Do tonight's player props explain why the books' game line differs from ours, and does counting them make our number better?
Signals per team, all from pregame props: gap = sum of (points line - our points projection); drop = sum of (points line - his own recent lines);
gone = recent points lines of men who usually have a prop and don't tonight while 4+ teammates do. Fitted before 2026-03-16, judged after.
Base = live lineup model with the injury report 30 minutes before tip, plus past lines."""
import traceback, math
import numpy as np, pandas as pd
from research.factor_lab import say, D
from research.factor_lab2 import boot, ols
from research.past_lines import ratings
from research import prop_unders as U
def main():
    from models import nba_props as P, nba_lineup as N
    from models.nba_lineup import norm_name
    from research.nba_props_study import CUT, ET, X, features, fit
    from research.nba_lineup_study import build, market
    g = market(build(30)); g = g[g.line.notna()].copy(); c = N.COEF; k = lambda s: g["h_" + s] - g["a_" + s]
    g["om"] = .9 * (c[0] + c[1] * k("b2b") + c[2] * k("t34") + c[3] * k("rest") + c[4] * k("flat") + c[5] * k("recent") + c[6] * k("usual") + c[7] * k("lineup")) + .1 * g.elo; g["cm"] = -g.line; g["h"], g["a"] = g.home, g.away; g = g.sort_values("date", kind="stable").reset_index(drop=True); g["d"] = g.cm - g.om; r = np.concatenate([ratings(q.reset_index(drop=True), "d", 15, 1., -1, 0) for _, q in g.groupby("season", sort=True)]); g = g.sort_values("season", kind="stable").assign(r=np.nan_to_num(r)); g["f"] = g.om + .5 * g.r
    d = features(); fm = fit(d[d.date < CUT]); d["mu"] = np.exp(X(d, "pts") @ np.array(fm["pts"]["coef"])); q = U.quotes("props_nba.csv.gz", ET, norm_name); q = q[q.stat == "pts"]; one = q.groupby(["date", "name"]).agg(line=("line", "median"), n=("book", "size"), lo=("line", "min"), hi=("line", "max"), ev=("event", "first")).reset_index(); one = one[one.hi - one.lo <= 2]
    who = d[["date", "name", "team", "gid", "mu", "pid"]].drop_duplicates(["date", "name"]); p = one.merge(who, on=["date", "name"], how="left"); say("props", len(p), "with a player we rate", round(float(p.pid.notna().mean()), 3)); base = p[p.pid.isna()]
    p = p[p.pid.notna()].sort_values("date", kind="stable"); p["season"] = [int(x[:4]) + (x[5:7] >= "09") for x in p.date]; p["was"] = p.groupby(["season", "pid"]).line.transform(lambda v: v.shift().ewm(halflife=5).mean()); S = {}; seen = {}
    for (day,), dd in p.groupby(["date"], sort=True):
        for t, z in dd.groupby("team"):
            now = set(z.pid); past = {i: v for i, v in seen.items() if v[0] == t and v[3] == z.season.iloc[0]}; gone = sum(v[1] for i, v in past.items() if i not in now and v[2] >= 3 and v[4] >= -8) if len(z) >= 4 else 0.; S[(day, t)] = dict(gap=float((z.line - z.mu).sum()), drop=float((z.line - z.was).fillna(0).sum()), gone=float(gone), n=len(z), mu=float(z.mu.sum()), ln=float(z.line.sum()))
        for r in dd.itertuples():
            v = seen.get(r.pid); same = v and v[0] == r.team and v[3] == r.season; seen[r.pid] = (r.team, r.line if not same else .8 * v[1] + .2 * r.line, 1 + (v[2] if same else 0), r.season, 0)
        for i in list(seen):
            v = seen[i]
            if (day, v[0]) in S and i not in set(dd.pid): seen[i] = (v[0], v[1], v[2], v[3], v[4] - 1)
    for s in ("gap", "drop", "gone", "n", "ln", "mu"): g["h" + s], g["a" + s] = [S.get((x, t), {}).get(s, np.nan) for x, t in zip(g.date, g.home)], [S.get((x, t), {}).get(s, np.nan) for x, t in zip(g.date, g.away)]; g[s] = g["h" + s] - g["a" + s]
    z = g[(g.hn >= 4) & (g.an >= 4)].copy(); z["gone"] = -z.gone; z["e"] = z.margin - z.f; z["b"] = z.cm - z.f; o, n = z[z.date < CUT], z[z.date >= CUT]; say("games", len(o), len(n), "avg men with props", round(float(z.hn.mean()), 1), "sd of signals", z[["gap", "drop", "gone"]].std().round(1).to_dict())
    rm = lambda v: round(float(np.sqrt((v ** 2).mean())), 3); say("distance to the books' line now", rm(n.b), "miss", rm(n.e), "close", rm(n.margin - n.cm))
    for C in (["gap"], ["drop"], ["gone"], ["gap", "gone"], ["gap", "drop", "gone"]):
        A = lambda q: np.c_[np.ones(len(q)), q[C].values]; bb, tb = ols(o[C].values, o.b.values)[:2]; b1, t1 = ols(o[C].values, o.e.values)[:2]; b2, t2 = ols(n[C].values, n.e.values)[:2]; v = A(n) @ bb; g1 = n.e ** 2 - (n.e - v) ** 2; lo, hi = boot(g1.values, n.date.values); va = A(z) @ bb; ga = z.e ** 2 - (z.e - va) ** 2; l2, h2 = boot(ga.values, z.date.values)
        say("MARGIN", C, "explains books-us", np.round(bb[1:], 3), "t", np.round(tb[1:], 1), "| real result old", np.round(b1[1:], 3), np.round(t1[1:], 1), "new", np.round(b2[1:], 3), np.round(t2[1:], 1), "| distance", rm(n.b), "->", rm(n.b - v), "miss", rm(n.e), "->", rm(n.e - v), f"gain new {g1.mean():+.3f} ({lo:+.3f} to {hi:+.3f}) all {ga.mean():+.3f} ({l2:+.3f} to {h2:+.3f})")
    k = n[n.b.abs() >= 3]; v = np.c_[np.ones(len(k)), k[["gap", "gone"]].values] @ ols(o[["gap", "gone"]].values, o.b.values)[0]; say("BIG GAPS", len(k), "same direction as props", round(float((np.sign(v) == np.sign(k.b)).mean()), 3), "gap", round(float(k.b.abs().mean()), 2), "left after props", round(float((k.b - v).abs().mean()), 2), "miss", rm(k.e), "->", rm(k.e - v), "close", rm(k.margin - k.cm))
    t = pd.read_csv(D / "pastlines_nba_total_ot.csv").drop_duplicates(["date", "h", "a"]); z = z.merge(t[["date", "h", "a", "ot", "ct"]], on=["date", "h", "a"]); z = z[z.ct.notna()]; z["sg"], z["gg"] = z.hgap + z.agap, -(z.hgone + z.agone) if False else -(z.hgone.abs() + z.agone.abs()); z["et"], z["bt"] = z.total - z.ot, z.ct - z.ot; o, n = z[z.date < CUT], z[z.date >= CUT]
    for C in (["sg"], ["sg", "gg"]): bb, tb = ols(o[C].values, o.bt.values)[:2]; b2, t2 = ols(n[C].values, n.et.values)[:2]; v = np.c_[np.ones(len(n)), n[C].values] @ bb; g0 = (n.et - o.bt.mean()) ** 2; g1 = g0 - (n.et - v) ** 2; lo, hi = boot(g1.values, n.date.values); say("TOTAL", C, "explains", np.round(bb[1:], 3), np.round(tb[1:], 1), "real new", np.round(b2[1:], 3), np.round(t2[1:], 1), "distance", rm(n.bt - o.bt.mean()), "->", rm(n.bt - v), "miss", round(float(np.sqrt(g0.mean())), 3), "->", rm(n.et - v), "close", rm(n.total - n.ct), f"gain {g1.mean():+.2f} ({lo:+.2f} to {hi:+.2f})")
try: main()
except Exception: say("ERROR", traceback.format_exc()[-1500:].replace("\n", " / "))
