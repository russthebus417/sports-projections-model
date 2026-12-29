"""Fix the over chance (one shift per stat, fitted before 2026-03-16), then compare the site's NBA pick rule before and after. And the same check for NHL shots, points and assists.
Rule: 3+ books at the line, our chance 3+ points above the market's, best price within 1% of fair, up to three a game, one per player."""
import traceback, math, json
import numpy as np, pandas as pd
from research.factor_lab import say, D
from research.factor_lab2 import boot
from research.underdogs import ex
lg = lambda p: np.log(np.clip(p, .01, .99) / (1 - np.clip(p, .01, .99))); dec = lambda a: 1 + (a / 100 if a > 0 else 100 / -a); LL = lambda p, w: -(w * np.log(p) + (1 - w) * np.log(1 - p))
def shift(po, w):
    b = 0.
    for _ in range(40): p = ex(lg(po) + b); b += (w - p).sum() / (p * (1 - p)).sum()
    return float(b)
def quotes(f, ET, norm, short=lambda n: n):
    q = pd.read_csv(D / f); q = q[q.book.isin([49, 68, 69, 71, 75])]; q["date"] = pd.to_datetime(q.start, utc=True).dt.tz_convert(ET).dt.strftime("%Y-%m-%d"); q["name"] = q.player.map(norm).map(short); q["o"], q["u"] = q.over.map(dec), q.under.map(dec); t = 1 / q.o + 1 / q.u; q = q[t.between(1, 1.15)]; q["p"] = 1 / q.o / (1 / q.o + 1 / q.u); q["z"] = (q.p - .5).abs(); return q.sort_values("z").drop_duplicates(["date", "name", "stat", "book"])
def table(q, need=1):
    out = []
    for (i, s), g in q.groupby(["i", "stat"]):
        c = g.line.value_counts(); L = float(c.index[0]); a = g[g.line == L]
        if L % 1 == .5 and len(a) >= need: out.append((i, s, a.date.iloc[0], a.event.iloc[0], L, len(a), float(ex(lg(a.p.values).mean())), a.o.max(), a.u.max()))
    return pd.DataFrame(out, columns="i stat date ev line n p o u".split())
def pick(z, col, mn=.03, mk="p"):
    r = []
    for side, c, pr in (("o", z[col], z[mk]), ("u", 1 - z[col], 1 - z[mk])): k = (c - pr >= mn) & (pr * z[side] >= .99) & (z.n >= 3) & z[side].between(1.6, 2.6); y = z[k].assign(side=side, gap=(c - pr)[k], dc=z[side][k], win=(z.w if side == "o" else 1 - z.w)[k]); r.append(y)
    t = pd.concat(r).sort_values("gap", ascending=False).drop_duplicates(["ev", "i"]); return t.groupby("ev").head(3)
def show(tag, t):
    ret = t.win * t.dc - 1
    if len(t) > 30: say(tag, len(t), "return", round(float(ret.mean()), 4), boot(ret.values, t.date.values), "| unders", round(float((t.side == "u").mean()), 2), "won", round(float(t.win[t.side == "u"].mean()), 3), "return", round(float(ret[t.side == "u"].mean()), 3), "| overs won", round(float(t.win[t.side == "o"].mean()), 3), "return", round(float(ret[t.side == "o"].mean()), 3))
def nba():
    from models import nba_props as P
    from models.nba_lineup import norm_name
    from research.nba_props_study import CUT, ET, X, features, fit
    d = features(); f = fit(d[d.date < CUT]); q = quotes("props_nba.csv.gz", ET, norm_name); ix = {k: i for i, k in enumerate(zip(d.date, d.name))}; q["i"] = [ix.get(k, -1) for k in zip(q.date, q.name)]; z = table(q[q.i >= 0]); z["old"] = z["new"] = z["y"] = 0.; B = {}
    for s in P.STATS:
        m = z.stat == s; i = z.i[m].values; mu = np.exp(X(d.iloc[i], s) @ np.array(f[s]["coef"])); z.loc[m, "old"] = [P.prob_over(a, P.ALPHA[s], l) for a, l in zip(mu, z.line[m])]; z.loc[m, "y"] = d["y_" + s].values[i]; z.loc[m, "w"] = (z.y[m] > z.line[m]) * 1.; a = z[m & (z.date < CUT)]; b = B[s] = round(shift(a.old.values, a.w.values), 3); z.loc[m, "new"] = ex(lg(z.old[m]) + b); v = z[m & (z.date >= CUT)]; g = LL(np.clip(v.old, .02, .98), v.w) - LL(np.clip(v.new, .02, .98), v.w); lo, hi = boot(g.values, v.date.values); say("NBA", s, "shift", b, "real", round(float(v.w.mean()), 3), "before", round(float(v.old.mean()), 3), "after", round(float(v.new.mean()), 3), "books", round(float(v.p.mean()), 3), f"error gain {g.mean():+.5f} ({lo:+.5f} to {hi:+.5f})", "books' error", round(float(LL(v.p, v.w).mean()), 4), "ours", round(float(LL(np.clip(v.new, .02, .98), v.w).mean()), 4))
    say("SHIFT", json.dumps(B), "refit all", json.dumps({s: round(shift(z.old[z.stat == s].values, z.w[z.stat == s].values), 3) for s in P.STATS}))
    z["pf"] = z.p; Q = {}
    for s in P.STATS: m = z.stat == s; a = z[m & (z.date < CUT)]; Q[s] = round(shift(a.p.values, a.w.values), 3); z.loc[m, "pf"] = ex(lg(z.p[m]) + Q[s]); v = z[m & (z.date >= CUT)]; g = LL(v.p, v.w) - LL(v.pf, v.w); lo, hi = boot(g.values, v.date.values); say("BOOKS", s, "shift", Q[s], "real", round(float(v.w.mean()), 3), "books", round(float(v.p.mean()), 3), "after", round(float(v.pf.mean()), 3), f"gain {g.mean():+.5f} ({lo:+.5f} to {hi:+.5f})")
    say("BSHIFT", json.dumps(Q), "all", json.dumps({s: round(shift(z.p[z.stat == s].values, z.w[z.stat == s].values), 3) for s in P.STATS}))
    for lab, v in (("older", z[z.date < CUT]), ("newer", z[z.date >= CUT])):
        for mn in (.03, .06, .10, .16): show(f"NBA {lab} BOTH fixed gap {mn}", pick(v, "new", mn, "pf"))
        t = pick(v, "new", .03, "pf"); [show(f"NBA {lab} BOTH gap {a}-{b}", t[(t.gap >= a) & (t.gap < b)]) for a, b in ((.03, .06), (.06, .1), (.1, .16), (.16, 1))]
    for lab, v in ():
        for c in ("old", "new"):
            for mn in (.03, .06, .10, .16): show(f"NBA {lab} {'before' if c == 'old' else 'after'} gap {mn}", pick(v, c, mn))
    for lab, v in (("older", z[z.date < CUT]), ("newer", z[z.date >= CUT])):
        for side in ("o", "u"): w = v.w if side == "o" else 1 - v.w; r = w * v[side] - 1; say("NBA every", {"o": "over", "u": "under"}[side], lab, len(v), "won", round(float(w.mean()), 3), "return at best price", round(float(r.mean()), 4), boot(r.values, v.date.values))
def nhl():
    from models import skill_props as K
    from models.nba_props import prob_over
    from models.nba_lineup import norm_name
    from research import skill_props_study as T
    from zoneinfo import ZoneInfo
    d = T.nhl_features().reset_index(drop=True); tr = T.split("nhl", d); F = T.fit_all(d, K.NHL_FEATURES, tr); short = lambda n: n.split()[0][0] + " " + n.split()[-1] if n else n; q = quotes("props_nhl.csv.gz", ZoneInfo("America/New_York"), norm_name, short); d["key"] = d.name.map(short); dup = d.duplicated(["date", "key", "stat"], keep=False); ix = {k: i for i, k in zip(d.index[~dup], zip(d.date[~dup], d.key[~dup], d.stat[~dup]))}; q["i"] = [ix.get(k, -1) for k in zip(q.date, q.name, q.stat)]; z = table(q[q.i >= 0]); z["mu"] = [float(np.exp(np.dot(d.loc[i, list(K.NHL_FEATURES)].values.astype(float), F[s]["coef"]))) for i, s in zip(z.i, z.stat)]; z["po"] = [prob_over(m, F[s]["alpha"], l) for m, s, l in zip(z.mu, z.stat, z.line)]; z["w"] = (d.y.values[z.i] > z.line) * 1.; z["y"] = d.y.values[z.i]
    for s in F:
        for lab, v in (("older", z[(z.stat == s) & (z.date < T.CUT_NHL)]), ("newer", z[(z.stat == s) & (z.date >= T.CUT_NHL)])):
            if len(v) > 200: ro, ru = v.w * v.o - 1, (1 - v.w) * v.u - 1; say("NHL", s, lab, len(v), "projection", round(float(v.mu.mean()), 2), "real", round(float(v.y.mean()), 2), "| over: ours", round(float(v.po.mean()), 3), "books", round(float(v.p.mean()), 3), "real", round(float(v.w.mean()), 3), "| every over returned", round(float(ro.mean()), 3), "every under", round(float(ru.mean()), 3), boot(ru.values, v.date.values))
if __name__ == "__main__":
    for f in (nba,):
        try: f()
        except Exception: say("ERROR", traceback.format_exc()[-1300:].replace("\n", " / "))
