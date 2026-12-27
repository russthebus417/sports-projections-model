"""How often does last week's starting quarterback miss the game, by injury report and practice status?"""
import numpy as np, pandas as pd
from data import advanced
G = advanced.nflverse_games(); G = G[(G.season >= 2016) & G.home_score.notna()]
rows = []
for s in range(2016, 2027):
    try: I = advanced.nflverse_injuries(s)
    except Exception as e: print("PROP none", s, repr(e)[:80]); continue
    if s in (2016, 2026): print("PROP cols", s, list(I.columns), len(I)); 
    I = I[I.position == "QB"]; key = {(r.team, r.week, r.gsis_id): r for r in I.itertuples()}
    g = G[G.season == s].sort_values("week"); last = {}
    for r in g.itertuples():
        for t, q, h in ((r.home_team, r.home_qb_id, 1), (r.away_team, r.away_qb_id, 0)):
            if t in last:
                x = key.get((t, r.week, last[t]))
                rows.append(dict(season=s, week=r.week, team=t, sat=int(q != last[t]), status=(getattr(x, "report_status", None) if x else None), prac=(getattr(x, "practice_status", None) if x else None), listed=x is not None))
            last[t] = q
d = pd.DataFrame(rows); d["status"] = d.status.where(d.status.notna(), "none"); d["prac"] = d.prac.where(d.prac.notna(), "none").astype(str).str[:28]
for era, e in (("2016-22", d[d.season <= 2022]), ("2023-26", d[d.season >= 2023])):
    for k, x in e.groupby("status"): print("PROP", era, "status", k, len(x), f"sat {x.sat.mean():.1%}")
    for k, x in e.groupby(["status", "prac"]):
        if k[0] != "none" or k[1] != "none": print("PROP", era, k, len(x), f"sat {x.sat.mean():.1%}")
