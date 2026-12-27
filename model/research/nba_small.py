"""Do travel and scheduling factors still help once the live NBA model (who is playing, rest, 10% Elo) has had its say?
Rule set before looking: all of them together at 25% weight, fitted on seasons before 2025-26. Used only if at least 90% sure on unseen games and better in most seasons."""
import numpy as np, pandas as pd
from research import factor_lab as L
from research.factor_lab import say, fit
from research.nba_lineup_study import build, market
from models.nba_lineup import COEF
got = {}; real = L.walk
def walk(*a, **k): got["d"] = real(*a, **k, extra=lambda r, dt: {"h": r.h, "a": r.a}); return got["d"]
L.walk = walk; L.judge = lambda *a, **k: None; L.nba(); f = got["d"]
df = market(build(30)); d_ = lambda k: df["h_" + k] - df["a_" + k]
lin = COEF[0] + df.home.map({"DEN": .8, "UTA": .5, "UTAH": .5}).fillna(0) + COEF[1] * d_("b2b") + COEF[2] * d_("t34") + COEF[3] * d_("rest") + COEF[4] * d_("flat") + COEF[5] * d_("recent") + COEF[6] * d_("usual") + COEF[7] * d_("lineup")
df["left"] = df.margin - .9 * lin - .1 * df.elo; df["p"] = .9 * lin + .1 * df.elo; m = f.merge(df[["date", "home", "away", "left", "p", "line", "margin"]].rename(columns={"date": "day", "home": "h", "away": "a", "margin": "y"}), on=["day", "h", "a"]).dropna(subset=["left"])
X = [c for c in L.TRAVEL + ["ref_home"] if m[c].std() > 1e-9]; say("games", len(m), m.groupby("season").size().to_dict(), "live model rmse by season", m.groupby("season").left.apply(lambda x: round(float(np.sqrt((x ** 2).mean())), 2)).to_dict())
def report(lab, new, move):
    y = new.left.values - 0; u, ix = np.unique(new.day.values, return_inverse=True); W = np.random.default_rng(1).integers(0, len(u), (4000, len(u))); r = []
    for w in (.1, .25, .5, 1.):
        g = y ** 2 - (y - w * move) ** 2; s, n = np.bincount(ix, g), np.bincount(ix); q = s[W].sum(1) / n[W].sum(1); r.append(f"{w:.0%}: {100 * g.mean() / np.mean(y ** 2):+.3f}% ({(q > 0).mean():.0%} sure, moves {w * np.abs(move).mean():.2f})")
    say(f"{lab} n={len(new)} | " + " | ".join(r))
def shift(old, new, cols): h = fit(old[cols].values.astype(float), old.left.values, 20.); return h(new[cols].values.astype(float)) - old.left.mean()
old, new = m[m.season < 2026], m[m.season >= 2026]; report("ALL factors, unseen 2025-27", new, shift(old, new, X))
for s in sorted(m.season.unique()): z = m[m.season == s]; o = m[m.season != s]; report(f"  season {s} left out", z, shift(o, z, X))
T = [c for c in X if c != "ref_home"]; report("travel only, no referees", new, shift(old, new, T))
for c in X:
    a, b = shift(old, new, [c]), None; y = new.left.values; g = y ** 2 - (y - a) ** 2; t = lambda q: float(np.corrcoef(q[c], q.left)[0, 1] * np.sqrt(len(q))); say(f"  {c:10s} old t={t(old):+.1f} new t={t(new):+.1f} gain {100 * g.mean() / np.mean(y ** 2):+.3f}%")
z = new[new.line.notna()]; mv = shift(old, z, X); e = (z.y + z.line).values; say("against the closing spread: slope", round(float((mv * e).sum() / (mv ** 2).sum()), 2), "t", round(float((mv * e).sum() / np.sqrt((mv ** 2).sum() * np.mean(e ** 2))), 1))
