"""Why does the model like Malik Willis over the quarterback it expected?"""
import json
import numpy as np, pandas as pd
from data import advanced
from models import nfl_rating as N
G = advanced.nflverse_games(); wk = int(G[(G.season == 2026) & G.home_score.notna()].week.max()) + 1
pb = {y: advanced.nflverse_pbp(y) for y in range(2022, 2027)}
S = N._state(); P26 = N.dropbacks(pb[2026]); R = N.NFLRating(G, P26, 2026, wk, S)
nm = {}
for y in pb: nm.update(pb[y][pb[y].passer_player_id.notna()].drop_duplicates("passer_player_id").set_index("passer_player_id").passer_player_name.to_dict())
print("PROP week", wk, "league unknown value", round(N.QB_NEW * N.QB_PLAYS, 2))
inj = advanced.nflverse_injuries(2026); hurt = set(inj[(inj.week == wk - 1) & (inj.position == "QB") & inj.report_status.isin(["Out", "Doubtful"])].gsis_id)
for t in ("MIA", "LAC"):
    print("PROP", t, "starters", [(w, nm.get(q, q)) for w, q in zip(range(1, 30), R.starters(t))], "| expects", [nm.get(x, x) if isinstance(x, str) else round(x, 2) for x in R.tonight(t, {}, hurt)], "| recent avg", round(R.recent(t), 2), "| team strength", round(R.team[t], 2))
    x = inj[(inj.team == t) & (inj.position == "QB")].sort_values("week").tail(8)
    for r in x.itertuples(): print("PROP inj", t, r.week, r.full_name, r.report_status, r.practice_status, r.report_primary_injury)
g = G[(G.season == 2026) & ((G.home_team == "MIA") | (G.away_team == "MIA"))]
for r in g.itertuples(): print("PROP game", r.week, r.away_team, r.away_score, "@", r.home_team, r.home_score, "| qb", r.away_qb_name if r.away_team == "MIA" else r.home_qb_name, "| line(home)", r.spread_line)
qbs = set(R.starters("MIA")) | set(R.starters("LAC")) | {q for q, n in nm.items() if n == "M.Willis"} | set(P26[P26.team == "MIA"].qb)
allp = pd.concat([N.dropbacks(pb[y]) for y in pb])
for q in qbs:
    st = S["qb"].get(q)
    print("PROP qb", nm.get(q, q), "value", round(R.value(q), 2), "| state e,n thru 2025", None if not st else [round(v, 1) for v in st], "| by season", [(int(s), int(x.n.sum()), round(x.e.sum() / x.n.sum(), 3)) for s, x in allp[allp.qb == q].groupby("season")])
vals = sorted(((v, nm.get(q, q)) for q, v in R.qb.items() if q in nm), reverse=True); cur = {q for t in R.team for q in R.starters(t)[-1:]}
rank = sorted(((R.value(q), nm.get(q, q)) for q in cur), reverse=True); print("PROP current starters ranked", [(i + 1, n, round(v, 1)) for i, (v, n) in enumerate(rank)])
wq = [q for q, n in nm.items() if n == "M.Willis"][0]
x = pd.concat([pb[y] for y in pb]); x = x[((x.passer_player_id == wq) | ((x.qb_scramble == 1) & (x.rusher_player_id == wq))) & x.epa.notna()]
for (s, w), z in x.groupby(["season", "week"]): print("PROP willis", s, w, z.posteam.iloc[0], z.defteam.iloc[0], "db", len(z), "epa/db", round(z.epa.clip(-4, 4).mean(), 2), "yds", int(z.yards_gained.sum()))
des = pd.concat([pb[y] for y in pb]); des = des[(des.rusher_player_id == wq) & (des.qb_scramble == 0) & des.epa.notna()]; print("PROP designed runs", len(des), round(des.epa.mean(), 3))
# do small-sample quarterbacks live up to their value? next-season style check inside 2022-26
rows = []
for s in range(2023, 2027):
    for w in range(3, 19):
        gg = G[(G.season == s) & (G.week == w) & G.home_score.notna()]
        if not len(gg): continue
        r = N.NFLRating(G, allp, s, w); past = allp[(N.clock(allp.season, allp.week) < N.clock(s, w))].groupby("qb").n.sum(); now = allp[(allp.season == s) & (allp.week == w)]; lg = now.e.sum() / now.n.sum()
        for q in set(gg.home_qb_id) | set(gg.away_qb_id):
            z = now[now.qb == q]
            if z.n.sum() >= 15: rows.append((past.get(q, 0), r.value(q), (z.e.sum() / z.n.sum() - lg) * N.QB_PLAYS, z.n.sum()))
D = pd.DataFrame(rows, columns=["past", "value", "got", "n"])
for lo, hi in ((0, 50), (50, 200), (200, 500), (500, 1500), (1500, 9999)):
    d = D[(D.past >= lo) & (D.past < hi)]
    for lab, k in (("rated above 0", d[d.value > 0]), ("rated below 0", d[d.value <= 0])):
        if len(k) > 15: print("PROP check dropbacks", lo, hi, lab, len(k), "expected", round(np.average(k.value, weights=k.n), 2), "actual", round(np.average(k.got, weights=k.n), 2), "+-", round(k.got.std() / len(k) ** .5, 2))
