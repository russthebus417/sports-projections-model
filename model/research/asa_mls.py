"""American Soccer Analysis public MLS xG research. No live pick/weight changes.

Data: American Soccer Analysis, CC BY-SA 4.0, https://app.americansocceranalysis.com/api/v1/__docs__/
Derived forecasts and coverage reports retain attribution. No raw ASA data redistributed.
"""
from __future__ import annotations
import argparse
from collections import defaultdict
from datetime import date, timedelta
import json
from pathlib import Path
import pandas as pd
from research.extended_sports_audit import Club, download, probability_metrics
from research.next_stage import namekey, league_forecast, update_rate

BASE="https://app.americansocceranalysis.com/api/v1/mls"
SOURCE="American Soccer Analysis (CC BY-SA 4.0)"
MIN_GAMES=5

def fetch(years):
    season=",".join(str(y) for y in years)
    return tuple(json.loads(download(BASE+path)) for path in
                 (f"/games?season_name={season}",f"/games/xgoals?season_name={season}","/teams"))

def tidy(games,xgoals,through):
    g=pd.DataFrame(games);x=pd.DataFrame(xgoals)
    keys=["game_id","home_team_id","away_team_id"]
    g=g.drop_duplicates("game_id",keep=False).copy()
    x=x.drop_duplicates("game_id",keep=False).copy()
    g["day"]=pd.to_datetime(g.date_time_utc,utc=True,errors="coerce").dt.date
    g=g[g.status.str.lower().isin(["fulltime","final"]) & g.day.notna() & (g.day<=through)]
    g=g[g.home_score.notna() & g.away_score.notna()]
    j=g.merge(x[keys+["date_time_utc","home_team_xgoals","away_team_xgoals","home_goals","away_goals"]].rename(columns={"date_time_utc":"xg_date_time_utc"}),on=keys,how="left",validate="one_to_one")
    for col in ("home_team_xgoals","away_team_xgoals"):
        j[col]=pd.to_numeric(j[col],errors="coerce")
    # ASA xGoals goal counts deliberately exclude own goals. Match on official
    # game ID, both team IDs, and kickoff, and grade using official final scores.
    valid=j.home_team_xgoals.between(0,10)&j.away_team_xgoals.between(0,10)&j.date_time_utc.eq(j.xg_date_time_utc)
    j["xg_valid"]=valid
    coverage={str(y):{"finished":len(k),"paired_xg":int(k.xg_valid.sum()),"latest":str(k.day.max())}
              for y,k in j.groupby("season_name")}
    # Regulation match model; exclude playoff ET and shootout outcomes.
    return j[~j.knockout_game.astype(bool)].sort_values(["day","game_id"]),coverage

def replay(d,through,return_state=False,code="MLS"):
    from soccer import LEAGUES,project_match
    lg=next(x for x in LEAGUES if x["code"]==code)
    goals=defaultdict(Club);xg=defaultdict(Club);counts=defaultdict(int);rows=[]
    previous=None
    for day,group in d.groupby("day",sort=True):
        season=str(group.iloc[0].season_name)
        if previous is not None and previous!=season:
            for h in (goals,xg):
                for c in h.values():c.reset_season()
            for t in counts:counts[t]=int(counts[t]*.5)
        previous=season
        changes=[]
        for r in group.to_dict("records"):
            hn,an=str(r["home_team_id"]),str(r["away_team_id"])
            h,a=goals[hn],goals[an];xh,xa=xg[hn],xg[an]
            gp,lh,la=league_forecast(h,a,lg);xp,xlh,xla=league_forecast(xh,xa,lg)
            base=project_match(a.profile(an),h.profile(hn),lg)
            baseline=[base["home_win_prob"],base["draw_prob"],base["away_win_prob"]]
            hg,ag=int(r["home_score"]),int(r["away_score"])
            if min(h.gp,a.gp)>=MIN_GAMES and min(counts[hn],counts[an])>=MIN_GAMES:
                rows.append({"game_id":r.get("game_id"),"season":season,"day":str(day),"actual":0 if hg>ag else 2 if hg<ag else 1,
                             "baseline":baseline,"goals":gp,"xg":xp,"tandem":[.5*p+.5*q for p,q in zip(gp,xp)]})
            changes.append((hn,an,hg,ag,lh,la,xlh,xla,r))
        # Completed matches only update after all predictions on that UTC calendar day.
        for hn,an,hg,ag,lh,la,xlh,xla,r in changes:
            h,a=goals[hn],goals[an];update_rate(h,a,hg,ag,lh,la)
            for t,gf,ga in ((h,hg,ag),(a,ag,hg)):
                t.gp+=1;t.gf+=gf;t.ga+=ga;t.points+=3 if gf>ga else int(gf==ga);t.last=day
            if r["xg_valid"]:
                update_rate(xg[hn],xg[an],float(r["home_team_xgoals"]),float(r["away_team_xgoals"]),xlh,xla)
                counts[hn]+=1;counts[an]+=1;xg[hn].last=xg[an].last=day
    return (rows,lg,goals,xg,counts) if return_state else rows

def aliases(teams):
    by=defaultdict(set)
    for t in teams:
        for field in ("team_name","team_short_name","team_abbreviation"):
            v=namekey(t.get(field,""))
            if v:by[v].add(str(t["team_id"]))
    return {k:next(iter(ids)) for k,ids in by.items() if len(ids)==1}

def state(through):
    games,xg,teams=fetch(range(through.year-1,through.year+1))
    d,coverage=tidy(games,xg,through)
    if d.empty:raise ValueError("No finished MLS regular-season matches")
    rows,lg,goals,xg,counts=replay(d,through,True)
    return {"lg":lg,"goals":goals,"xg":xg,"counts":counts,"aliases":aliases(teams),"coverage":coverage,
            "latest":d.day.max()}

def predict(card,state,now):
    if not state or (now.date()-state["latest"]).days>45:return None
    ids=[]
    for k in ("home","away"):
        side=card.get(k) or {}
        matches={state["aliases"][namekey(side.get(f,""))] for f in ("name","short_name","abbr")
                 if namekey(side.get(f,"")) in state["aliases"]}
        if len(matches)!=1:return None
        ids.append(next(iter(matches)))
    h,a=ids
    if h==a or min(state["counts"].get(h,0),state["counts"].get(a,0))<MIN_GAMES:return None
    xh,xa=state["xg"][h],state["xg"][a]
    if not xh.last or not xa.last or max((now.date()-xh.last).days,(now.date()-xa.last).days)>60:return None
    xp,_,_=league_forecast(xh,xa,state["lg"]);gp,_,_=league_forecast(state["goals"][h],state["goals"][a],state["lg"])
    return {"candidate":[.5*v+.5*w for v,w in zip(xp,gp)],"fresh_xg":xp,"goals":gp,
            "details":{"source":SOURCE,"home_xg_matches":state["counts"][h],"away_xg_matches":state["counts"][a],
                       "last_home_xg":str(xh.last),"last_away_xg":str(xa.last)}}

def audit(through):
    games,xg,teams=fetch(range(2023,through.year+1));d,coverage=tidy(games,xg,through)
    rows=replay(d,through)
    if not rows:raise ValueError("No eligible MLS games")
    keys=["baseline","goals","xg","tandem"]
    return {"source":SOURCE,"url":BASE+"/games/xgoals","license":"CC BY-SA 4.0","through":str(through),
            "coverage":coverage,"scope":"Regular season; prior UTC day only. Historical source updates may be retrospective. No closing odds benchmark; tandem fixed at 50/50.",
            "all":probability_metrics(rows,keys),"by_year":{y:probability_metrics([r for r in rows if r["season"]==y],keys) for y in sorted({r["season"] for r in rows})}}

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--through",type=date.fromisoformat,default=date.today());p.add_argument("--output",type=Path,required=True);a=p.parse_args()
    r=audit(a.through);a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(json.dumps(r,indent=2,allow_nan=False)+"\n");print(json.dumps(r,indent=2))
if __name__=="__main__":main()
