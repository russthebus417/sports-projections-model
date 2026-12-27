"""NFL margin: how much should quarterback changes move the published number? Starters are the real ones (known by kickoff).

final = w * quarterback-aware rating + (1 - w) * (scores-only Elo + g * quarterback change since the games Elo learned from)
w and g are picked on 2021-24 only, then checked once on 2025-26."""
import math
import numpy as np, pandas as pd
from data import advanced
from models import nfl_rating as N
from models.elo import EloRatingEngine
G = advanced.nflverse_games(); G = G[(G.season >= 2020) & G.home_score.notna()].sort_values(["season", "week", "gameday"])
P = pd.concat([N.dropbacks(advanced.nflverse_pbp(y)) for y in range(2018, 2027)])
rows = []
for s in range(2021, 2027):
    elo = EloRatingEngine("nfl")
    for r in G[(G.season == s - 1) & (G.game_type == "REG")].itertuples(): elo.update(r.home_team, r.away_team, r.home_score, r.away_score, neutral=r.location == "Neutral", season=s - 1)
    hist = {}
    for r in G[(G.season == s - 1) & (G.game_type == "REG")].itertuples():
        hist.setdefault(r.home_team, []).append(r.home_qb_id); hist.setdefault(r.away_team, []).append(r.away_qb_id)
    elo.regress_for_new_season(s); cur = G[G.season == s]
    for w, g in cur.groupby("week"):
        R = N.NFLRating(G, P, s, int(w))
        def dev(t, q, hl):
            h = hist.get(t, [])[::-1]
            if not h: return 0.0
            k = [0.5 ** (i / hl) for i in range(len(h))]
            return R.value(q) - sum(a * R.value(x) for a, x in zip(k, h)) / sum(k)
        if w >= 3:
            for r in g.itertuples():
                rest = r.home_rest - r.away_rest if pd.notna(r.home_rest) else 0
                a = R.margin(r.home_team, r.away_team, R.value(r.home_qb_id), R.value(r.away_qb_id), r.location == "Neutral", rest)
                if a is None: continue
                e = elo.predict(r.home_team, r.away_team, neutral=r.location == "Neutral")["proj_margin"]
                d = {hl: dev(r.home_team, r.home_qb_id, hl) - dev(r.away_team, r.away_qb_id, hl) for hl in (5, 10)}
                rows.append(dict(s=s, a=a, e=e, d5=d[5], d10=d[10], y=r.home_score - r.away_score, m=r.spread_line, new=hist.get(r.home_team, [None])[-1] != r.home_qb_id or hist.get(r.away_team, [None])[-1] != r.away_qb_id))
        for r in g.itertuples():
            if r.game_type == "REG": elo.update(r.home_team, r.away_team, r.home_score, r.away_score, neutral=r.location == "Neutral", season=s)
            hist.setdefault(r.home_team, []).append(r.home_qb_id); hist.setdefault(r.away_team, []).append(r.away_qb_id)
D = pd.DataFrame(rows).dropna(subset=["m"]); fit, new = D[D.s <= 2024], D[D.s >= 2025]
def pred(x, w, g, hl): return w * x.a + (1 - w) * (x.e + g * x[f"d{hl}"])
mae = lambda x, p: float((x.y - p).abs().mean()); mse = lambda x, p: float(((x.y - p) ** 2).mean()); mk = lambda x, p: float((x.m - p).abs().mean())
grid = [(w, g, hl) for w in (.313, .5, .65, .8, 1.0) for g in (0, .5, .75, 1.0, 1.25) for hl in (5, 10) if not (g == 0 and hl == 10) and not (w == 1 and (g or hl == 10))]
print("PROP n", len(fit), len(new), "changed QB", int(fit.new.sum()), int(new.new.sum()), "|d|>=2", int((fit.d5.abs() >= 2).sum()), int((new.d5.abs() >= 2).sum()))
for w, g, hl in grid:
    print(f"PROP w={w} g={g} hl={hl} | fit mse {mse(fit, pred(fit, w, g, hl)):.2f} mae {mae(fit, pred(fit, w, g, hl)):.3f} vsline {mk(fit, pred(fit, w, g, hl)):.3f} | new mse {mse(new, pred(new, w, g, hl)):.2f} mae {mae(new, pred(new, w, g, hl)):.3f} vsline {mk(new, pred(new, w, g, hl)):.3f}")
best = min(grid, key=lambda k: mse(fit, pred(fit, *k))); base = (.313, 0, 5); print("PROP picked on 2021-24:", best, "| line itself: fit", round(mse(fit, fit.m), 2), round(mae(fit, fit.m), 3), "new", round(mse(new, new.m), 2), round(mae(new, new.m), 3))
rng = np.random.default_rng(0)
for name, x in (("2021-24", fit), ("2025-26", new)):
    for lab, y in (("all", x), ("QB change", x[x.d5.abs() >= 2])):
        a, b = (y.y - pred(y, *base)).abs().values, (y.y - pred(y, *best)).abs().values; q = a - b
        bs = [q[rng.integers(0, len(q), len(q))].mean() for _ in range(4000)]
        print(f"PROP {name} {lab} n={len(y)} mae now {a.mean():.3f} new {b.mean():.3f} gain {q.mean():+.3f} (90% {np.quantile(bs, .05):+.3f} to {np.quantile(bs, .95):+.3f}) | distance from line now {mk(y, pred(y, *base)):.2f} new {mk(y, pred(y, *best)):.2f} | line mae {mae(y, y.m):.3f}")
from models.ensemble import load_ensemble_weights
W = load_ensemble_weights()["nfl"]["ml"]; T = W["temperature"]; phi = lambda z: .5 * (1 + math.erf(z / math.sqrt(2)))
lg = lambda p: math.log(p / (1 - p)); EL = EloRatingEngine("nfl").cfg.elo_per_unit
from models.distributions import game_pmfs
def pelo(m): return 1 / (1 + 10 ** (-(m * EL) / 400))
def brier(x, w, g, t):
    out = []
    for r in x.itertuples():
        if r.y == 0: continue
        e = r.e + g * r.d5; pa, pb = phi(r.a / 13.5), .5 * phi(e / 13.5) + .5 * pelo(e)
        p = 1 / (1 + math.exp(-(w * lg(pa) + (1 - w) * lg(pb)) / t)); out.append((p - (r.y > 0)) ** 2)
    return np.mean(out)
print("PROP temp", T, W)
for k in ((.313, 0), (.313, 1.25), (.5, 1.25)):
    for t in (1.0, T): print("PROP brier", k, "T", round(t, 3), "fit", round(brier(fit, *k, t), 4), "new", round(brier(new, *k, t), 4), "new QB change", round(brier(new[new.d5.abs() >= 2], *k, t), 4))
