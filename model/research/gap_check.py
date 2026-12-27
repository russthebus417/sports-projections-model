"""Big gaps between our number and the line. Built on qb_blend. NFL margin: how much should quarterback changes move the published number? Starters are the real ones (known by kickoff).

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
                rows.append(dict(ht=r.home_team, at=r.away_team, wk=r.week, s=s,  a=a, e=e, d5=d[5], d10=d[10], y=r.home_score - r.away_score, m=r.spread_line, new=hist.get(r.home_team, [None])[-1] != r.home_qb_id or hist.get(r.away_team, [None])[-1] != r.away_qb_id))
        for r in g.itertuples():
            if r.game_type == "REG": elo.update(r.home_team, r.away_team, r.home_score, r.away_score, neutral=r.location == "Neutral", season=s)
            hist.setdefault(r.home_team, []).append(r.home_qb_id); hist.setdefault(r.away_team, []).append(r.away_qb_id)
D = pd.DataFrame(rows).dropna(subset=["m"]); D["p"] = .5 * D.a + .5 * (D.e + 1.25 * D.d5); D["gap"] = D.p - D.m; D["res"] = (D.y - D.m) * np.sign(D.gap)
for name, x in (("2021-24", D[D.s <= 2024]), ("2025-26", D[D.s >= 2025]), ("all", D)):
    for lo, hi in ((0, 1), (1, 2), (2, 3), (3, 4.5), (4.5, 20)):
        z = x[(x.gap.abs() >= lo) & (x.gap.abs() < hi)]; w, l = int((z.res > 0).sum()), int((z.res < 0).sum())
        print(f"PROP {name} gap {lo}-{hi} games {len(z)} our side {w}-{l} ({w/max(w+l,1):.1%}) | game landed {z.res.mean():+.2f} toward us (gap avg {z.gap.abs().mean():.1f}) | miss ours {(z.y-z.p).abs().mean():.2f} line {(z.y-z.m).abs().mean():.2f}")
for t in ("LAC", "MIA"):
    z = D[(D.s == 2026) & ((D.ht == t) | (D.at == t))]
    sg = np.where(z.ht == t, 1, -1); print("PROP", t, "2026: books' average", round((z.m * sg).mean(), 1), "ours", round((z.p * sg).mean(), 1), "actual", round((z.y * sg).mean(), 1), "over", len(z), "games", [(int(w), h, round(float(m * q), 1), round(float(p * q), 1), int(y * q)) for w, h, m, p, y, q in zip(z.wk, z.ht, z.m, z.p, z.y, sg)])
bad = D.assign(w=0)
