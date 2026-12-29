"""How far to stretch, on top of past lines. Fitted on the first half of games, judged on the second. Then NBA and NHL props: over chances against what happened, and picks by side."""
import traceback, math, json
import numpy as np, pandas as pd
from research.factor_lab import say, D
from research.factor_lab2 import boot
from research.past_lines import ratings
from research.underdogs import phi, ex, fitsd
lgt = lambda p: np.log(p / (1 - p)); LL = lambda p, w: -(w * np.log(np.clip(p, 1e-4, 1)) + (1 - w) * np.log(np.clip(1 - p, 1e-4, 1)))
def points(s, d, sd, half):
    d = d.sort_values("date", kind="stable").reset_index(drop=True); d["d"] = d.cm - d.om; r = np.concatenate([ratings(q.reset_index(drop=True), "d", half, 1., -1, 0) for _, q in d.groupby("yr", sort=True)]) if "yr" in d else ratings(d, "d", half, 1., -1, 0); d = (d.sort_values("yr", kind="stable") if "yr" in d else d).assign(r=r); d["n"] = d.om + .5 * np.nan_to_num(d.r); d = d.dropna(subset=["n", "cm", "ym"]).sort_values("date", kind="stable"); cut = d.date.iloc[len(d) // 2]; a, b = d[d.date < cut], d[d.date >= cut]
    k = float((a.n * a.ym).sum() / (a.n ** 2).sum()); k2 = float((b.n * b.ym).sum() / (b.n ** 2).sum()); g = (b.ym - b.n) ** 2 - (b.ym - k * b.n) ** 2; lo, hi = boot(g.values, b.date.values); say(s, "with past lines", len(b), "stretch old", round(k, 3), "new", round(k2, 3), "miss", round(float(np.sqrt(((b.ym - b.n) ** 2).mean())), 3), "->", round(float(np.sqrt(((b.ym - k * b.n) ** 2).mean())), 3), f"gain {g.mean():+.3f} ({lo:+.3f} to {hi:+.3f})")
    a, b = a[a.ym != 0], b[b.ym != 0]; w = lambda q: (q.ym > 0).values * 1.; f = fitsd(k * a.n.values, w(a)); f0 = fitsd(a.n.values, w(a)); l0, l1, l2 = LL(phi(b.n / sd), w(b)), LL(phi(b.n / f0), w(b)), LL(phi(k * b.n / f), w(b)); say(s, "win chance: sd now", sd, "fits", f0, "with stretch", f, "error now", round(float(l0.mean()), 4), "new sd", round(float(l1.mean()), 4), boot(l0 - l1, b.date.values), "both", round(float(l2.mean()), 4), boot(l0 - l2, b.date.values), "close", round(float(LL(phi(b.cm / f), w(b)).mean()), 4))
    for nm, p in (("now", phi(b.n / sd)), ("fixed", phi(b.n / f0))):
        fav = b.cm > 0; mk = phi(b.cm / f0); say(s, nm, "favorite's chance", round(float(np.where(fav, p, 1 - p).mean()), 3), "won", round(float(np.where(fav, w(b), 1 - w(b)).mean()), 3), "underdog side", round(float(((p - mk) * np.where(fav, 1, -1) < 0).mean()), 2))
    for nm, x in (("spread now", b.n), ("spread stretched", k * b.n)): gp = x - b.cm; dog = gp * np.sign(b.cm) < 0; c = (b.ym - b.cm) * np.sign(gp); say(s, nm, "underdog side", round(float(dog.mean()), 2), "underdogs won", round(float((c[dog & (c != 0)] > 0).mean()), 3), "favorites won", round(float((c[~dog & (c != 0)] > 0).mean()), 3))
def odds(s, half):
    d = pd.read_csv(D / f"pastlines_{s}_win_o50.csv").dropna().sort_values("date", kind="stable").reset_index(drop=True); d["d"] = d.cw - d.o50; d["n"] = d.o50 + .5 * np.nan_to_num(ratings(d, "d", half, 1., -1, 0)); cut = d.date.iloc[len(d) // 2]; a, b = d[d.date < cut], d[d.date >= cut]
    def fit(q):
        k = 1.
        for _ in range(30): p = ex(k * q.n); k += ((q.yw - p) * q.n).sum() / (p * (1 - p) * q.n ** 2).sum()
        return float(k)
    k = fit(a); g = LL(ex(b.n), b.yw) - LL(ex(k * b.n), b.yw); lo, hi = boot(g.values, b.date.values); fav = b.cw > 0; say(s, "stretch old", round(k, 3), "new", round(fit(b), 3), "all", round(fit(d), 3), "error", round(float(LL(ex(b.n), b.yw).mean()), 4), "->", round(float(LL(ex(k * b.n), b.yw).mean()), 4), "close", round(float(LL(ex(b.cw), b.yw).mean()), 4), f"gain {g.mean():+.4f} ({lo:+.4f} to {hi:+.4f})")
    for nm, x in (("before past lines", b.o50), ("now", b.n), ("stretched", k * b.n)): say(s, nm, "favorite's chance", round(float(np.where(fav, ex(x), 1 - ex(x)).mean()), 3), "won", round(float(np.where(fav, b.yw, 1 - b.yw).mean()), 3), "underdog side", round(float(((x - b.cw) * np.sign(b.cw) < 0).mean()), 2))
def cbb():
    import college as U
    from research.college_study import nm
    from models import college_rating as C
    w = pd.read_csv(D / "cbb_walk.csv.gz", dtype={"gid": str}, low_memory=False, usecols=["gid", "live", "own"]); L = pd.read_csv(D / "cbb_lines2.csv.gz"); L["start"] = pd.to_datetime(L.start, utc=True); g = pd.concat([C.tidy("ncaab", C.read("ncaab", y)) for y in range(2024, 2028)]); g["hk"], g["ak"] = g.hn.map(nm), g.an.map(nm); j = g.merge(L, on=["hk", "ak"], how="left", suffixes=("", "_l")); j = j[(j.start - j.start_l).abs() < pd.Timedelta(hours=20)].drop_duplicates("gid").merge(w, on="gid"); j = j[j.own.astype(str).eq("True")]
    points("ncaab", pd.DataFrame(dict(date=j.day, h=j.h, a=j.a, om=j.live, cm=-j.cs, ym=j.hs - j.as_, yr=j.season)), 11.7, 30)
def props():
    from models import nba_props as P
    from models.nba_lineup import norm_name
    from research.nba_props_study import CUT, ET, X, features, fit
    BK = [49, 68, 69, 71, 75]; dec = lambda a: 1 + (a / 100 if a > 0 else 100 / -a); d = features(); f = fit(d[d.date < CUT]); q = pd.read_csv(D / "props_nba.csv.gz"); q = q[q.book.isin(BK)]; q["date"] = pd.to_datetime(q.start, utc=True).dt.tz_convert(ET).dt.strftime("%Y-%m-%d"); q["name"] = q.player.map(norm_name); q["o"], q["u"] = q.over.map(dec), q.under.map(dec); t = 1 / q.o + 1 / q.u; q = q[t.between(1, 1.12)]; q["p"] = 1 / q.o / (1 / q.o + 1 / q.u); q["z"] = (q.p - .5).abs(); q = q.sort_values("z").drop_duplicates(["date", "name", "stat", "book"]); ix = {k: i for i, k in enumerate(zip(d.date, d.name))}; q["i"] = [ix.get(k, -1) for k in zip(q.date, q.name)]; q = q[q.i >= 0]; g = q.groupby(["i", "stat"]).agg(line=("line", "median"), p=("p", "median"), o=("o", "max"), u=("u", "max"), n=("o", "size"), date=("date", "first")).reset_index(); g = g[g.line % 1 == .5]
    for s in P.STATS:
        z = g[g.stat == s].copy(); i = z.i.values; mu = np.exp(X(d.iloc[i], s) @ np.array(f[s]["coef"])); y = d["y_" + s].values[i]; z["mu"], z["y"] = mu, y; z["po"] = [P.prob_over(m, f[s]["alpha"], l) for m, l in zip(mu, z.line)]; z["w"] = (y > z.line) * 1.
        for lab, v in (("older", z[z.date < CUT]), ("newer", z[z.date >= CUT])):
            if len(v) < 100: continue
            un = v.p - v.po > .03; ov = v.po - v.p > .03; r = lambda k, c, w: (int(k.sum()), round(float(w[k].mean()), 3), round(float((v[c][k] * w[k] - 1).mean()), 3)); say("NBA", s, lab, len(v), "projection", round(float(v.mu.mean()), 2), "real", round(float(v.y.mean()), 2), "line", round(float(v.line.mean()), 2), "| over: ours", round(float(v.po.mean()), 3), "books", round(float(v.p.mean()), 3), "real", round(float(v.w.mean()), 3), "| our unders (n, won, return)", r(un, "u", 1 - v.w), "our overs", r(ov, "o", v.w))
if __name__ == "__main__":
    for f in (lambda: [points(s, pd.read_csv(D / f"pastlines_{s}_margin_om.csv"), sd, h) for s, sd, h in (("nba", 14.5, 15), ("nfl", 13.5, 30))], cbb, lambda: [odds("nhl", 15), odds("mlb", 15)], props):
        try: f()
        except Exception: say("ERROR", traceback.format_exc()[-1300:].replace("\n", " / "))
