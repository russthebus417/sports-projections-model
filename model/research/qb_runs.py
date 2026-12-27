"""Should a quarterback's designed runs count toward his value? Same yardstick as qb_blend: the published margin, picked on 2021-24, checked on 2025-26."""
import json, sys
import numpy as np, pandas as pd
from data import advanced
from models import nfl_rating as N
from models.elo import EloRatingEngine
G = advanced.nflverse_games(); G = G[(G.season >= 2020) & G.home_score.notna()].sort_values(["season", "week", "gameday"])
raw = {y: advanced.nflverse_pbp(y) for y in range(2018, 2027)}
def runs(p):
    qb = set(p[p.passer_player_id.notna()].groupby("passer_player_id").size().loc[lambda s: s >= 10].index)
    k = p.qb_kneel.fillna(0) if "qb_kneel" in p else 0
    r = p[p.epa.notna() & p.posteam.notna() & p.rusher_player_id.isin(qb) & (p.qb_scramble.fillna(0) != 1) & p.passer_player_id.isna() & (p.rush == 1) & (k != 1)]
    if "play_type" in r: r = r[r.play_type == "run"]
    d = pd.DataFrame({"season": r.season, "week": r.week, "team": r.posteam, "qb": r.rusher_player_id, "e": r.epa.clip(-4, 4), "n": 1.0})
    return d.groupby(["season", "week", "team", "qb"], as_index=False).sum()
P = pd.concat([N.dropbacks(raw[y]) for y in raw]); Q = pd.concat([runs(raw[y]) for y in raw])
B = pd.concat([P, Q]).groupby(["season", "week", "team", "qb"], as_index=False).sum()
nm = {}
for y in raw: nm.update(raw[y][raw[y].passer_player_id.notna()].drop_duplicates("passer_player_id").set_index("passer_player_id").passer_player_name.to_dict())
wq = next(q for q, n in nm.items() if n == "M.Willis"); z = Q[Q.qb == wq].groupby("season")[["e", "n"]].sum(); z["per"] = z.e / z.n
print("PROP Willis designed runs without kneels:", [(int(s), int(r.n), round(r.per, 3)) for s, r in z.iterrows()], "| kneels counted before:", int(sum(((raw[y].rusher_player_id == wq) & (raw[y].get("qb_kneel", 0) == 1)).sum() for y in raw)))
print("PROP league designed QB runs EPA", round(Q.e.sum() / Q.n.sum(), 3), "dropbacks", round(P.e.sum() / P.n.sum(), 3), "runs per QB game", round(Q.n.sum() / P[P.n >= 15].shape[0], 2))
def run(passes, plays, half=34.0):
    N.QB_PLAYS, N.QB_HALF = plays, half; rows = []
    for s in range(2021, 2027):
        elo = EloRatingEngine("nfl"); prev = G[(G.season == s - 1) & (G.game_type == "REG")]
        for r in prev.itertuples(): elo.update(r.home_team, r.away_team, r.home_score, r.away_score, neutral=r.location == "Neutral", season=s - 1)
        elo.regress_for_new_season(s)
        for w, g in G[G.season == s].groupby("week"):
            R = N.NFLRating(G, passes, s, int(w))
            for r in g.itertuples():
                if w < 3: break
                rest = r.home_rest - r.away_rest if pd.notna(r.home_rest) else 0; vh, va = R.value(r.home_qb_id), R.value(r.away_qb_id)
                a = R.margin(r.home_team, r.away_team, vh, va, r.location == "Neutral", rest); hh, aa = R.recent(r.home_team), R.recent(r.away_team)
                if a is None or hh is None or aa is None: continue
                e = elo.predict(r.home_team, r.away_team, neutral=r.location == "Neutral")["proj_margin"] + N.ELO_QB * ((vh - hh) - (va - aa))
                rows.append((s, N.BLEND * a + (1 - N.BLEND) * e, a, r.home_score - r.away_score, r.spread_line, r.game_id))
            for r in g.itertuples():
                if r.game_type == "REG": elo.update(r.home_team, r.away_team, r.home_score, r.away_score, neutral=r.location == "Neutral", season=s)
    d = pd.DataFrame(rows, columns=["s", "p", "a", "y", "m", "id"]); return d, R
out = {}
for name, args in {"now": (P, 27.2), "runs, same plays": (B, 27.2), "runs, more plays": (B, 30.4), "now, faster fade": (P, 27.2, 20.0), "runs, faster fade": (B, 27.2, 20.0)}.items():
    d, R = run(*args); out[name] = (d, R)
    t = []
    for lab, x in (("2021-24", d[d.s <= 2024]), ("2025-26", d[d.s >= 2025])): t.append(f"{lab} mse {((x.y-x.p)**2).mean():.2f} mae {(x.y-x.p).abs().mean():.3f} rating-only mae {(x.y-x.a).abs().mean():.3f}")
    print("PROP", name, "|", " | ".join(t), "| Willis", round(R.value(wq), 2), "McCord", round(R.value(next(q for q, n in nm.items() if n == "K.McCord")), 2))
rng = np.random.default_rng(0); a = out["now"][0]
for k in list(out)[1:]:
    b = out[k][0]; j = a.merge(b, on="id"); j = j[j.s_x >= 2025]; q = ((j.y_x - j.p_x).abs() - (j.y_x - j.p_y).abs()).values
    bs = [q[rng.integers(0, len(q), len(q))].mean() for _ in range(3000)]; print("PROP gain 2025-26", k, round(q.mean(), 4), "90%", round(np.quantile(bs, .05), 4), round(np.quantile(bs, .95), 4))
cur = {q for t in out["now"][1].team for q in out["now"][1].starters(t)[-1:]} | {wq}
ch = sorted((out["runs, same plays"][1].value(q) - out["now"][1].value(q), nm.get(q)) for q in cur); print("PROP biggest changes", [(n, round(c, 2)) for c, n in ch[:6] + ch[-6:]])
