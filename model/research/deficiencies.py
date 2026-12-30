"""Where is our own number off in the same direction again and again? One fixed list of situations, every sport, spreads and totals.

Set before looking: each situation's size is fitted on the older half of games, from the closing line's distance to our number (with past lines on, as live).
It is a deficiency only if on the newer half (1) correcting it brings us closer to the close in 95% of reshuffles, (2) the size fitted there has the same sign,
and (3) our miss on the final result does not get worse. Everything used is known before the game."""
import sys, traceback
from collections import defaultdict
import numpy as np, pandas as pd
def say(*a): print("PROP", *a, flush=True)
def boot(v, days):
    u, ix = np.unique(days, return_inverse=True); r = np.random.default_rng(2).integers(0, len(u), (2000, len(u))); s, n = np.bincount(ix, v), np.bincount(ix); q = s[r].sum(1) / n[r].sum(1); return np.percentile(q, [5, 95])
def past(d, col, half, sign):
    """The live past-lines piece: ratings of earlier (close - ours), half of it used."""
    T = {t: i for i, t in enumerate(sorted(set(d.h) | set(d.a)))}; n = len(T); h, a = d.h.map(T).values, d.a.map(T).values; y = d[col].values.astype(float); t = pd.to_datetime(d.date).values.astype("datetime64[D]").astype(int); out = np.zeros(len(d)); ok = np.isfinite(y)
    for day in np.unique(t):
        now = t == day; q = ok & (t < day) & (t > day - 150)
        if q.sum() < 60: continue
        w = .5 ** ((day - t[q]) / half); hh, aa, yy = h[q], a[q], y[q]; mu = np.average(yy, weights=w); r = w * (yy - mu); M = np.zeros((n, n)); np.add.at(M, (hh, hh), w); np.add.at(M, (aa, aa), w); np.add.at(M, (hh, aa), sign * w); np.add.at(M, (aa, hh), sign * w)
        s = np.linalg.solve(M + np.eye(n), np.bincount(hh, r, n) + sign * np.bincount(aa, r, n)); out[now] = .5 * (mu + s[h[now]] + sign * s[a[now]])
    return out
def situations(d, kind, gap):
    """d: date h a o(ours) y(result) c(close) neutral, plus om(our margin) if known. Margin features are home minus away; total features are sums."""
    d = d.sort_values("date", kind="stable").reset_index(drop=True); day = pd.to_datetime(d.date); last, seas, hist, met, hr = {}, {}, defaultdict(list), {}, defaultdict(list); R = []
    for i, r in enumerate(d.itertuples()):
        f = {}; S = {}
        for s, t in (("h", r.h), ("a", r.a)):
            g = (day[i] - last[t]).days if t in last else 999
            if g > gap: seas[t] = 0; hist[t] = []
            S[s] = dict(rest=min(g, 14), n=seas.get(t, 0), b2b=float(g == 1), long=float(7 < g <= gap) if gap < 150 else float(12 < g <= gap), e=np.mean(hist[t][-5:]) if hist[t] else 0., e1=hist[t][-1] if hist[t] else 0., e20=np.mean(hist[t][-20:]) if len(hist[t]) > 5 else 0., first=float(g > gap))
        two = (lambda k: S["h"][k] - S["a"][k]) if kind == "margin" else (lambda k: S["h"][k] + S["a"][k]); n = min(S["h"]["n"], S["a"]["n"]); hs = 0. if r.neutral else 1.
        k = tuple(sorted((r.h, r.a))); m = met.get(k) if k in met and (day[i] - met[k][0]).days < gap * 1.5 else None
        f["home team, all games"] = hs; f["neutral site"] = 1 - hs; f["everything at once (level)"] = 1.
        f["size of our number"] = r.o if kind == "margin" else r.o - lev(d, i); f["very big favorite"] = np.sign(r.o) * max(0, abs(r.o) - thr(d)) if kind == "margin" else 0.
        f["home edge, first games of season"] = hs * (n < 3); f["size of our number, first games"] = f["size of our number"] * (n < 5); f["level, first games"] = float(n < 5); f["level, late season"] = float(n > lng(d)); f["home edge, late season"] = hs * (n > lng(d))
        f["days of rest"] = two("rest"); f["played yesterday"] = two("b2b"); f["long layoff"] = two("long"); f["season opener"] = two("first")
        f["recent form (last 5 against our number)"] = two("e"); f["last game against our number"] = two("e1"); f["season form (last 20)"] = two("e20")
        f["rematch: how the last meeting went against our number"] = 0. if m is None else m[1] * (1 if (kind == "total" or m[2] == r.h) else -1); f["rematch"] = float(m is not None) * (hs if kind == "margin" else 1)
        q = hr[r.h][-25:]; f["this team's own home edge"] = hs * float(np.sum(q)) / (len(q) + 15)
        if kind == "total": f["mismatch (our margin)"] = abs(r.om) if hasattr(r, "om") and r.om == r.om else 0.
        wd = day[i].dayofweek; f["weekend"] = float(wd >= 5) * (hs if kind == "margin" else 1)
        R.append(f); e = r.y - r.o
        if e == e:
            sg = -1 if kind == "margin" else 1; hist[r.h].append(e); hist[r.a].append(sg * e); met[k] = (day[i], e, r.h)
            if hs: hr[r.h].append(e - np.mean(hist[r.h][-20:]))
        for t in (r.h, r.a): last[t] = day[i]; seas[t] = seas.get(t, 0) + 1
    return d, pd.DataFrame(R)
_c = {}
def lev(d, i): return _c["lev"][i]
def thr(d): return _c["thr"]
def lng(d): return _c["lng"]
def audit(tag, d, kind, gap, half, long, win=False):
    d = d.dropna(subset=["o", "c", "y"]).sort_values("date", kind="stable").reset_index(drop=True); d["neutral"] = d.neutral.astype(float) if "neutral" in d else 0.
    d["g"] = d.c - d.o; d["own"] = d.o; d["o"] = d.o + past(d, "g", half, -1 if kind == "margin" else 1); _c["lev"] = pd.Series(d.o).shift(1).rolling(400, min_periods=50).mean().bfill().values; _c["thr"] = np.quantile(d.o.abs(), .8); _c["lng"] = long
    d, F = situations(d, kind, gap); r, e = (d.c - d.o).values, (d.y - d.o).values; cut = len(d) // 2; days = d.date.values; rms = lambda v: float(np.sqrt((v ** 2).mean()))
    if win:
        ex = lambda x: 1 / (1 + np.exp(-x)); L = lambda f, i: -(d.y.values[i] * np.log(ex(f)) + (1 - d.y.values[i]) * np.log(1 - ex(f)))
    say(f"## {tag}: {len(d)} games {d.date.min()} to {d.date.max()}, newer half from {d.date.iloc[cut]}. " + (f"distance to close {rms(r):.3f}" if win else f"miss {rms(e):.2f}, close {rms((d.y - d.c).values):.2f}, distance to close {rms(r):.2f} (newer half {rms(r[cut:]):.2f})")); res = []
    for k in F:
        x = F[k].values.astype(float); a, b = x[:cut], x[cut:]
        if (a != 0).sum() < 60 or (b != 0).sum() < 60 or a.std() + abs(a.mean()) == 0: continue
        w = (a * r[:cut]).sum() / (a * a).sum(); w2 = (b * r[cut:]).sum() / (b * b).sum(); g = r[cut:] ** 2 - (r[cut:] - w * b) ** 2; lo, hi = boot(g, days[cut:]); i = np.arange(cut, len(d)); o = d.o.values[cut:]
        q = (L(o, i) - L(o + w * b, i)) if win else e[cut:] ** 2 - (e[cut:] - w * b) ** 2; ql, qh = boot(q, days[cut:]); good = int(lo > 0 and w * w2 > 0 and q.mean() >= 0); res.append((good, g.mean() / (r[cut:] ** 2).mean(), k, w, w2, lo, hi, g.mean(), q.mean(), ql, qh, int((b != 0).sum())))
    for good, sh, k, w, w2, lo, hi, g, q, ql, qh, n in sorted(res, key=lambda z: (-z[0], -z[1])):
        if good or lo > 0: say(("FOUND " if good else "line only ") + f"{k}: size {w:+.3f} older, {w2:+.3f} newer; {sh:.1%} of our distance to the close; close gain {g:+.4f} ({lo:+.4f} to {hi:+.4f}); result gain {q:+.4f} ({ql:+.4f} to {qh:+.4f}); n {n}")
    say(f"   {len(res)} situations checked, {sum(z[0] for z in res)} found")
    # all that were found, fitted together
    ks = [z[2] for z in res if z[0]]
    if ks:
        X = F[ks].values.astype(float); b = np.linalg.solve(X[:cut].T @ X[:cut] + np.eye(len(ks)) * 1e-6, X[:cut].T @ r[:cut]); v = r[cut:] - X[cut:] @ b; say(f"   together: distance to close {rms(r[cut:]):.3f} -> {rms(v):.3f}" + ("" if win else f"; miss {rms(e[cut:]):.3f} -> {rms(e[cut:] - X[cut:] @ b):.3f}, close {rms((d.y - d.c).values[cut:]):.3f}"))
    return d, F
