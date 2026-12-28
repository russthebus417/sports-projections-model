"""1. Settings for wind and rain in our college football total: fitted on 2018-22, 70% of that used, judged on 2023-26.
2. Does the run-game matchup add to the FULL NFL model (not just the simple rating)? Slope fixed on 2006-22 with the simple rating, judged on the full model's own misses since."""
import json, traceback
import numpy as np, pandas as pd
from research.factor_lab import say, D
from research.factor_lab2 import ols, boot
from research import factor_lab as L

def cfb():
    d = pd.read_csv(D / "situations_ncaaf.csv", dtype={"gid": str}); d["left"] = d.hs + d.as_ - d.pt; d = d[d.wind.notna() | ~d.out]
    old, new = d[d.season <= 2022], d[d.season >= 2023]
    for w0 in (6, 8, 10):
        X = lambda q: np.c_[(q.wind.fillna(0) - w0).clip(lower=0) * q.out, q.rain.fillna(0).clip(upper=.5) * q.out]
        b, t = ols(X(old), old.left.values); b2, t2 = ols(X(new), new.left.values); ba, ta = ols(X(d), d.left.values)
        for s in (1, .7, .5):
            mv = lambda q: X(q) @ (b[1:] * s) - (X(old) @ (b[1:] * s)).mean(); y = new.left.values - old.left.mean(); y0 = new.left.values
            for nm, y in (("", y),):
                g = y ** 2 - (y - mv(new)) ** 2; lo, hi = boot(g, new.day.values); a = np.abs(y) - np.abs(y - mv(new)); bad = (X(new) @ b[1:]) < -2; say(f"CFB from {w0} x{s}: old {np.round(b[1:], 2)} t {np.round(t[1:], 1)} new {np.round(b2[1:], 2)} t {np.round(t2[1:], 1)} all {np.round(ba[1:], 2)} t {np.round(ta[1:], 1)} | unseen sq gain {g.mean():+.2f} (90% {lo:+.2f} to {hi:+.2f}) | miss {a.mean():+.3f}, in the {bad.sum()} rough games {a[bad].mean():+.2f}, bias there {y[bad].mean():+.1f} -> {(y - mv(new))[bad].mean():+.1f} | calm {-(X(old) @ (b[1:] * s)).mean():+.2f}")

def nfl():
    from research import early_lines as E, situations as U
    keep = {}; real = L.judge; L.judge = lambda s, d, *a: keep.__setitem__("d", d); U.nfl(); L.judge = real; d = keep["d"]
    cap = {}; k = E.R._run_challengers_for_sport; E.R._run_challengers_for_sport = lambda s, rows, **kw: cap.__setitem__(s, rows) or {}; E.R.run_nfl_v25(); E.R._run_challengers_for_sport = k
    r = pd.DataFrame(cap["nfl"]); say("full model rows", len(r), str(r.date.min()), str(r.date.max()), list(r.columns)[:14], str(r.game_id.iloc[0]), d.gid.iloc[0])
    m = d.merge(r.assign(gid=r.game_id.astype(str)), on="gid"); 
    if len(m) < 200:
        df = E.H.load_multiseason_nfl(); say("ids", list(df.columns)[:30], len(m)); return
    m["left"] = m.act_margin - m.bm; o = d[d.season <= 2022]
    for f in ("hedge", "pedge", "both"):
        c = [f] if f != "both" else ["hedge", "pedge"]; o_ = o.dropna(subset=c); b, t = ols(o_[c + ["home"]].values, o_.margin.values); z = m[m.season >= 2023]; b2, t2 = ols(z[c].values, z.left.values)
        for s in (1, .5, .25):
            y = z.left.values; mv = z[c].values @ b[1:1 + len(c)] * s; g = y ** 2 - (y - mv) ** 2; lo, hi = boot(g, z.day.values); say(f"NFL full model + {f} x{s}: fixed {np.round(b[1:1 + len(c)], 2)}; slope on full model misses {np.round(b2[1:], 2)} t {np.round(t2[1:], 1)} n {len(z)} | sq gain {g.mean():+.2f} of {np.mean(y ** 2):.0f} (90% {lo:+.2f} to {hi:+.2f}) | miss {(np.abs(y) - np.abs(y - mv)).mean():+.3f}")

for f in (cfb, nfl):
    try: f()
    except Exception: say("ERROR", f.__name__, traceback.format_exc()[-1200:].replace("\n", " / "))
