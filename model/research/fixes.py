"""Exact corrections for what deficiencies.py found, on top of what the live model already does. Sizes from the older half, judged on the newer half."""
import numpy as np, pandas as pd
from collections import defaultdict
try: from research.deficiencies import say, boot
except ImportError: from deficiencies import say, boot
ex = lambda x: 1 / (1 + np.exp(-x)); rms = lambda v: float(np.sqrt((v ** 2).mean()))
def parts(d, half, sign, keep=150):
    """(league-wide part, team part) of the earlier closing lines against our number."""
    T = {t: i for i, t in enumerate(sorted(set(d.h) | set(d.a)))}; n = len(T); h, a = d.h.map(T).values, d.a.map(T).values; y = (d.c - d.o).values; t = pd.to_datetime(d.date).values.astype("datetime64[D]").astype(int); mu, tm = np.zeros(len(d)), np.zeros(len(d))
    for day in np.unique(t):
        now = t == day; q = (t < day) & (t > day - keep)
        if q.sum() < 60: continue
        w = .5 ** ((day - t[q]) / half); hh, aa, yy = h[q], a[q], y[q]; m = np.average(yy, weights=w); r = w * (yy - m); M = np.zeros((n, n)); np.add.at(M, (hh, hh), w); np.add.at(M, (aa, aa), w); np.add.at(M, (hh, aa), sign * w); np.add.at(M, (aa, hh), sign * w)
        s = np.linalg.solve(M + np.eye(n), np.bincount(hh, r, n) + sign * np.bincount(aa, r, n)); mu[now] = m; tm[now] = s[h[now]] + sign * s[a[now]]
    return mu, tm
def compare(tag, d, base, new, win=False, mask=None):
    m = np.ones(len(d), bool) if mask is None else mask; c, y, days = d.c.values[m], d.y.values[m], d.date.values[m]; b, f = base[m], new[m]; g = (c - b) ** 2 - (c - f) ** 2; L = (lambda v: -(y * np.log(ex(v)) + (1 - y) * np.log(1 - ex(v)))) if win else (lambda v: (y - v) ** 2); q = L(b) - L(f); lo, hi = boot(g, days); ql, qh = boot(q, days)
    say(f"{tag}: n {m.sum()}, distance to close {rms(c - b):.3f} -> {rms(c - f):.3f} (gain {lo:+.4f} to {hi:+.4f}); result " + (f"{L(b).mean():.4f} -> {L(f).mean():.4f}" if win else f"miss {np.sqrt(L(b).mean()):.3f} -> {np.sqrt(L(f).mean()):.3f}, close {rms(y - c):.3f}") + f" (gain {q.mean():+.4f}, {ql:+.4f} to {qh:+.4f})")
def context(d, gap):
    d = d.reset_index(drop=True); day = pd.to_datetime(d.date); last, n, met = {}, {}, {}; R = []
    for i, r in enumerate(d.itertuples()):
        z = {}
        for s, t in (("h", r.h), ("a", r.a)):
            g = (day[i] - last[t]).days if t in last else 999; n[t] = 0 if g > gap else n.get(t, 0); z["r" + s], z["n" + s] = g, n[t]
        k = tuple(sorted((r.h, r.a))); z["again"] = float(k in met and (day[i] - met[k]).days < 150); met[k] = day[i]; R.append(z)
        for t in (r.h, r.a): last[t] = day[i]; n[t] += 1
    return pd.DataFrame(R)
def study(tag, d, kind, half, gap, feats, win=False, stretch=1.):
    d = d.dropna(subset=["o", "c", "y"]).sort_values("date", kind="stable").reset_index(drop=True); d["neutral"] = d.neutral.astype(float) if "neutral" in d else 0.; mu, tm = parts(d, half, -1 if kind == "margin" else 1); mun = mu * (1 - d.neutral.values) if kind == "margin" else mu
    o = d.o.values; live = stretch * (o + .5 * mun + .5 * tm); N = np.arange(len(d)) >= len(d) // 2; say(f"## {tag}: {len(d)} games, newer half from {d.date[len(d)//2]}")
    for a, b in ((1., .5), (.75, .5), (.5, .65), (1., .65)): compare(f"league share {a}, team share {b}", d, live, stretch * (o + a * mun + b * tm), win, N)
    x = context(d, gap); F = feats(d, x, live); r = d.c.values - live
    for k, v in F.items():
        v = np.asarray(v, float); w = (v[~N] * r[~N]).sum() / (v[~N] ** 2).sum(); w2 = (v[N] * r[N]).sum() / (v[N] ** 2).sum(); e = (d.y.values - live) if not win else None; wr = "" if win else f", from results alone {(v * e).sum() / (v * v).sum():+.3f}+-{np.sqrt((e ** 2).mean() / (v * v).sum()):.3f}"
        compare(f"{k} [size {w:+.3f} older, {w2:+.3f} newer{wr}; touches {int((v[N] != 0).sum())}]", d, live, live + w * v, win, N)
    X = np.column_stack([np.asarray(v, float) for v in F.values()]); b = np.linalg.solve(X[~N].T @ X[~N] + np.eye(X.shape[1]) * 1e-6, X[~N].T @ r[~N]); al = np.linalg.solve(X.T @ X + np.eye(X.shape[1]) * 1e-6, X.T @ r); compare("ALL TOGETHER " + str(dict(zip(F, b.round(3)))) + " full-sample " + str(al.round(3)), d, live, live + X @ b, win, N)
    X1 = np.column_stack([X]); base = stretch * (o + mun + .5 * tm); r1 = d.c.values - base; b = np.linalg.solve(X[~N].T @ X[~N] + np.eye(X.shape[1]) * 1e-6, X[~N].T @ r1[~N]); al = np.linalg.solve(X.T @ X + np.eye(X.shape[1]) * 1e-6, X.T @ r1); compare("ALL + full league share " + str(b.round(3)) + " full-sample " + str(al.round(3)), d, live, base + X @ b, win, N)
b2b = lambda x, s: (x["r" + s] == 1).values * 1.
def big(v, t): return np.sign(v) * np.maximum(0, np.abs(v) - t)
def grid(tag, d, kind, half, gap, feats, win=False, stretch=1., shares=(.65, .8, .9, 1.)):
    """Team share, then the situations refitted on top of the share. All judged on the newer half; seasons listed."""
    d = d.dropna(subset=["o", "c", "y"]).sort_values("date", kind="stable").reset_index(drop=True); d["neutral"] = d.neutral.astype(float) if "neutral" in d else 0.; mu, tm = parts(d, half, -1 if kind == "margin" else 1); mun = mu * (1 - d.neutral.values) if kind == "margin" else mu
    o = d.o.values; live = stretch * (o + .5 * mun + .5 * tm); N = np.arange(len(d)) >= len(d) // 2; say(f"## GRID {tag}"); x = context(d, gap); yr = d.date.astype(str).str[:4].values; L = (lambda v: -(d.y.values * np.log(ex(v)) + (1 - d.y.values) * np.log(1 - ex(v)))) if win else (lambda v: (d.y.values - v) ** 2)
    for b in shares:
        f = stretch * (o + .5 * mun + b * tm); compare(f"older half, team share {b}", d, live, f, win, ~N); compare(f"newer half, team share {b}", d, live, f, win, N); g = L(live) - L(f); say("   result gain by year", {y: round(float(g[yr == y].mean()), 4) for y in sorted(set(yr))})
        F = feats(d, x, f)
        if F:
            X = np.column_stack([np.asarray(v, float) for v in F.values()]); r = d.c.values - f; I = np.eye(X.shape[1]) * 1e-6; w = np.linalg.solve(X[~N].T @ X[~N] + I, X[~N].T @ r[~N]); al = np.linalg.solve(X.T @ X + I, X.T @ r); compare(f"   + situations {dict(zip(F, w.round(3).tolist()))} all games {al.round(3).tolist()}", d, live, f + X @ w, win, N)
