"""Schedule-adjusted regulation tempo from prior completed NBA box scores."""
from __future__ import annotations
import numpy as np
import pandas as pd

HALF_LIFE_DAYS=28.
RIDGE_GAMES=8.
PRIMARY_WEIGHT=.5

def games_from_logs(raw,season):
    need={"game_id","game_date","team_abbreviation","matchup","min","pts","fga","oreb","tov","fta","season_type"}
    if not need.issubset(raw.columns):raise ValueError("missing team box fields")
    d=raw[raw.season_type.astype(str).str.contains("regular|playoff",case=False,regex=True)].copy()
    for c in ("min","pts","fga","oreb","tov","fta"):d[c]=pd.to_numeric(d[c],errors="coerce")
    d=d.dropna(subset=list(need)).drop_duplicates()
    d=d[~d.duplicated(["game_id","team_abbreviation"],keep=False)]
    d["poss"]=d.fga-d.oreb+d.tov+.44*d.fta
    home=d[d.matchup.str.contains(r"vs\.",regex=True)];away=d[d.matchup.str.contains(" @ ",regex=False)]
    # Some neutral event rows report both teams as away. Skip ambiguous game IDs.
    home=home[~home.duplicated(["game_id","game_date"],keep=False)]
    away=away[~away.duplicated(["game_id","game_date"],keep=False)]
    g=home.merge(away,on=["game_id","game_date"],suffixes=("_h","_a"),validate="one_to_one")
    g=g[g.min_h.eq(g.min_a)&g.min_h.between(240,340)&g.poss_h.between(60,170)&g.poss_a.between(60,170)&g.pts_h.ge(0)&g.pts_a.ge(0)].copy()
    g["time_factor"]=g.min_h/240
    g["poss"]=(g.poss_h+g.poss_a)/2
    g["pace"]=g.poss/g.time_factor
    g["home"]=g.team_abbreviation_h;g["away"]=g.team_abbreviation_a
    g["date"]=g.game_date.astype(str).str[:10];g["season"]=season
    return g[["game_id","season","date","home","away","pace","poss","time_factor","pts_h","pts_a"]]

def adjusted_pace(prior,teams,day):
    """Each team contributes a tempo deviation, adjusted for the other opponent."""
    ix={t:i for i,t in enumerate(teams)}; n=len(teams)
    x=np.zeros((len(prior),n+1));x[:,0]=1
    x[np.arange(len(prior)),1+prior.home.map(ix).to_numpy()]=1
    x[np.arange(len(prior)),1+prior.away.map(ix).to_numpy()]=1
    age=(pd.Timestamp(day)-pd.to_datetime(prior.date)).dt.days.to_numpy(float)
    w=.5**(age/HALF_LIFE_DAYS)
    y=prior.pace.to_numpy(float)
    reg=np.diag([.01]+[RIDGE_GAMES]*n);target=np.zeros(n+1);target[0]=.01*np.average(y,weights=w)
    b=np.linalg.solve(x.T@(w[:,None]*x)+reg,x.T@(w*y)+target)
    return float(b[0]),dict(zip(teams,b[1:]))


def snapshot(g, day, home, away):
    """Box-score delta relative to matching box-score proxy, not a second pace forecast."""
    past=g[g.date<day]
    if len(past)<100:return None
    if (pd.Timestamp(day)-pd.Timestamp(past.date.max())).days>4:return None
    teams=sorted(set(past.home)|set(past.away))
    if home not in teams or away not in teams:return None
    league=float(past.pace.mean())
    def team(t):
        x=past[(past.home==t)|(past.away==t)]
        if len(x)<8 or (pd.Timestamp(day)-pd.Timestamp(x.date.max())).days>8:return None
        return float((x.pace.sum()+6*league)/(len(x)+6))
    h,a=team(home),team(away)
    if h is None or a is None:return None
    base=.65*(h+a)/2+.35*league
    pmean,d=adjusted_pace(past,teams,day)
    alt=float(np.clip(pmean+d[home]+d[away],85,115))
    return {"pace_delta":float(PRIMARY_WEIGHT*np.clip(alt-base,-5,5)),
            "box_baseline":base,"adjusted_pace":alt,"games":int(len(past)),
            "last_game_date":str(past.date.max())}
