"""When books disagree on a prop line, is the odd book right, or was its line captured late? If late (in-game), it would predict the result far better than any pregame line can."""
import traceback, math
import numpy as np, pandas as pd
from research.factor_lab import say, D
from research.factor_lab2 import boot
from research.underdogs import ex
from research import prop_unders as U
def look(sport, stats, CUT, norm, ET, truth, short=lambda n: n):
    q = U.quotes(f"props_{sport}.csv.gz", ET, norm, short); say(sport, "columns", list(q.columns), "status", q.status.value_counts().head(5).to_dict() if "status" in q else ""); q["y"] = [truth.get(k, np.nan) for k in zip(q.date, q.name, q.stat)]; q = q[q.y.notna()]; out = []
    for (d, n, s), g in q.groupby(["date", "name", "stat"]):
        c = g.line.value_counts(); L = float(c.index[0]); a = g[g.line == L]; b = g[g.line != L]
        if L % 1 != .5 or len(a) < 3: continue
        out.append((d, s, g.event.iloc[0], L, g.y.iloc[0], len(a), float(ex(U.lg(a.p.values).mean())), a.o.max(), a.u.max(), float(a.o.median()), float(a.u.median()), len(b), float(b.line.iloc[0]) if len(b) else np.nan, int(b.book.iloc[0]) if len(b) else 0, float(b.p.iloc[0]) if len(b) else np.nan))
    z = pd.DataFrame(out, columns="date stat ev L y n p o u om um k alt book ap".split()); z["w"] = (z.y > z.L) * 1.; z["dl"] = (z.alt - z.L); z["rel"] = z.dl / z.L
    for lab, m in (("older", z.date < CUT), ("newer", z.date >= CUT)):
        v = z[m]; one = v[v.k == 1]; say(sport, lab, "props", len(v), "one book apart", len(one), "by month", one.groupby(one.date.str[:7]).size().tail(8).to_dict())
        for nm, a, b in (("far lower", -99, -.25), ("lower 10-25%", -.25, -.1), ("a bit lower", -.1, -.0001), ("a bit higher", .0001, .1), ("higher 10-25%", .1, .25), ("far higher", .25, 99)):
            t = one[(one.rel > a) & (one.rel <= b)] if a < 0 else one[(one.rel >= a) & (one.rel < b)]
            if len(t) < 40: say(sport, lab, nm, len(t)); continue
            w = 1 - t.w; bp = (w - (1 - t.p)).values; lo, hi = boot(bp, t.date.values); same = v[(v.k == 0)]; say(sport, lab, f"{nm:14s}", len(t), "main line", round(float(t.L.mean()), 1), "odd line", round(float(t.alt.mean()), 1), "real avg", round(float(t.y.mean()), 1), "| miss vs main", round(float((t.y - t.L).abs().mean()), 2), "vs odd", round(float((t.y - t.alt).abs().mean()), 2), "| under beats price", f"{bp.mean():+.3f} ({lo:+.3f} to {hi:+.3f})", "under return best", round(float((w * t.u - 1).mean()), 3), "median", round(float((w * t.um - 1).mean()), 3), "over return best", round(float((t.w * t.o - 1).mean()), 3))
        for bk, t in one[one.rel < 0].groupby("book"):
            if len(t) > 60: say(sport, lab, "lower at book", bk, len(t), "typical gap", round(float(t.rel.median()), 2), "under beats price", round(float(((1 - t.w) - (1 - t.p)).mean()), 3), "zero games", round(float((t.y == 0).mean()), 3))
        t = one[one.rel < 0]; r = (1 - t.w) * t.u - 1; say(sport, lab, "return by day spread: days", t.date.nunique(), "share of days up", round(float((r.groupby(t.date).mean() > 0).mean()), 2), "worst/best stat", (r.groupby(t.stat).mean().round(3)).to_dict(), "player got 0", round(float((t.y == 0).mean()), 3), "elsewhere", round(float((v[v.k == 0].y == 0).mean()), 3))
def main():
    from models import nba_props as P
    from models.nba_lineup import norm_name
    from research.nba_props_study import CUT, ET, features
    d = features(); look("nba", P.STATS, CUT, norm_name, ET, {(a, b, s): y for s in P.STATS for a, b, y in zip(d.date, d.name, d["y_" + s])})
    from research import skill_props_study as T
    h = T.nhl_features(); sh = lambda n: n.split()[0][0] + " " + n.split()[-1] if n else n; look("nhl", None, T.CUT_NHL, norm_name, ET, {(a, sh(b), s): y for a, b, s, y in zip(h.date, h.name, h.stat, h.y)}, sh)
try: main()
except Exception: say("ERROR", traceback.format_exc()[-1500:].replace("\n", " / "))
