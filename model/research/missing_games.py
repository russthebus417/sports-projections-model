"""Which finished games do the team pages lose?"""
from collections import Counter
from data import advanced
from backtest import historical_data as H

t = advanced.nba_season_logs(2027)[0]
print("PROP types", dict(Counter(t["season_type"].astype(str))))
x = t[t["team_abbreviation"].isin(["DEN", "IND"]) & t["matchup"].str.contains("DEN") & t["matchup"].str.contains("IND")]
for r in x.itertuples(): print("PROP nba", r.game_id, r.game_date, r.season_type, r.team_abbreviation, r.matchup, r.pts)
c = t.groupby("game_id")["matchup"].agg(lambda m: sum("@" in v for v in m))
for gid in c[c != 1].index[:20]:
    for r in t[t["game_id"] == gid].itertuples(): print("PROP both-same", gid, r.game_date, r.season_type, r.team_abbreviation, r.matchup, r.pts)
print("PROP rows per game", dict(Counter(t.groupby("game_id").size())))
m = H.load_multiseason_mlb((2026,)); print("PROP mlb cols", list(m.columns), len(m))
k = ["game_date", "away_abbr", "home_abbr", "away_score", "home_score"]
for r in m[m.duplicated(k, keep=False)].itertuples(): print("PROP mlb same", r.game_date, r.away_abbr, r.home_abbr, r.away_score, r.home_score)
b = m[m["home_abbr"].isin(["BAL", "TOR"]) & m["away_abbr"].isin(["BAL", "TOR"])]
print("PROP bal-tor", len(b), [str(d)[:10] for d in b["game_date"]])
