"""Does our number beat the OPENING line, and which early gaps does the line move toward?

Set before looking: gap = our number (past lines and all, as live) minus the opener. For each size band: how often and how far the line then moved our way, and how our side
did against the opener (52.4% breaks even at -110). A band counts only if it clears 52.4% in both halves and the line moved our way in both. Situations are fixed below."""
import numpy as np, pandas as pd
try:
    from research.fixes import parts, context, say, boot
except ImportError:
    from fixes import parts, context, say, boot
def ours(d, kind, half, shares):
    d = d.dropna(subset=["o", "c", "y"]).sort_values("date", kind="stable").reset_index(drop=True); d["neutral"] = d.neutral.astype(float) if "neutral" in d else 0.; mu, tm = parts(d, half, -1 if kind == "margin" else 1); mu = mu * (1 - d.neutral.values) if kind == "margin" else mu; d["us"] = d.o + shares[0] * mu + shares[1] * tm; return d
def line(d, m):
    q = d[m]; g = q.us - q.op; s = np.sign(g); mv = (q.c - q.op) * s; z = (q.y - q.op) * s; ok = z != 0; n = int(ok.sum())
    if n < 40: return f"{n} games, too few"
    p = (z[ok] > 0).mean(); zc = (q.y - q.c) * s; zk = zc != 0
    return f"{n} games: line moved our way {(mv > 0).mean():.0%}, against {(mv < 0).mean():.0%}, average {mv.mean():+.2f}; our side vs opener {p:.1%} (+-{np.sqrt(.25 / n):.1%}), vs close {(zc[zk] > 0).mean():.1%}"
def study(tag, d, kind, half, shares, bands, lim, gap):
    d = ours(d, kind, half, shares); d = d.dropna(subset=["op"]); d = d[(d.op - d.c).abs() <= lim].reset_index(drop=True); N = np.arange(len(d)) >= len(d) // 2; x = context(d, gap); g = (d.us - d.op).values; rms = lambda v: float(np.sqrt((v ** 2).mean()))
    say(f"## {tag}: {len(d)} games with an opener, {d.date.min()} to {d.date.max()}; miss ours {rms(d.y - d.us):.2f}, opener {rms(d.y - d.op):.2f}, close {rms(d.y - d.c):.2f}")
    for lab, q in (("older", ~N), ("newer", N)):
        Z = np.c_[np.ones(q.sum()), g[q]]; w = np.linalg.lstsq(Z, (d.y - d.op).values[q], rcond=None)[0][1]; m = np.linalg.lstsq(Z, (d.c - d.op).values[q], rcond=None)[0][1]; e = (d.y - d.op).values[q]; se = np.sqrt((e ** 2).mean() / ((g[q] - g[q].mean()) ** 2).sum()); say(f"  {lab}: for each point we differ from the opener, the line moves {m:+.3f} and results {w:+.3f} (+-{se:.3f}) our way")
    for a, b in bands:
        for lab, q in (("older", ~N), ("newer", N)): say(f"  gap {a}-{b} {lab}: " + line(d, q & (np.abs(g) >= a) & (np.abs(g) < b)))
    a = bands[-2][0]; n = np.minimum(x.nh, x.na).values; mo = pd.to_datetime(d.date).dt.month.values; big = np.abs(g) >= a; S = {"early season (under 5 games)": n < 5, "later season": n >= 5, "we like the " + ("favorite" if kind == "margin" else "over"): (np.sign(g) == np.sign(d.op)) if kind == "margin" else g > 0, "we like the " + ("underdog" if kind == "margin" else "under"): (np.sign(g) != np.sign(d.op)) if kind == "margin" else g < 0}
    if kind == "margin": S["we like the home team"] = g > 0; S["we like the road team"] = g < 0
    for k, v in S.items():
        for lab, q in (("older", ~N), ("newer", N)): say(f"  gap {a}+, {k}, {lab}: " + line(d, q & big & v))
    return d
