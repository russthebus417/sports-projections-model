"""NHL roster value replay using MoneyPuck five-on-five game logs.
Actual dressed roster is a hindsight availability ceiling, never a live signal.
"""
from __future__ import annotations
import argparse, json, zipfile
from collections import defaultdict
from dataclasses import dataclass,field
from datetime import date
from pathlib import Path
import numpy as np
import pandas as pd

CUT="2026-03-16"
COLS=["playerId","playerTeam","opposingTeam","home_or_away","gameId","gameDate","position","situation",
      "icetime","timeOnBench","OnIce_F_xGoals","OnIce_A_xGoals","OffIce_F_xGoals","OffIce_A_xGoals"]
RATECOLS=COLS[-6:]

@dataclass
class History:
    games:int=0
    rate:np.ndarray=field(default_factory=lambda:np.zeros(3)) # seconds, xGF, xGA
    goals:np.ndarray=field(default_factory=lambda:np.zeros(2))
    players:dict=field(default_factory=dict)
    last:set=field(default_factory=set)

def player_values(history):
    out={}
    for pid,x in history.players.items():
        gp,on,bench,gf,ga,bf,ba=x
        if gp<5 or min(on,bench)<7200 or not 180<=on/gp<=1800:continue
        onh,offh=on/3600,bench/3600
        if max(gf/onh,ga/onh,bf/offh,ba/offh)>12:continue
        scale=.35*min(1.,on/18000,bench/18000)*onh/gp
        out[pid]=(np.clip((gf/onh-bf/offh)*scale,-.15,.15),
                  np.clip((ba/offh-ga/onh)*scale,-.15,.15),min(1.,gp/history.games))
    return out

def roster_delta(history,roster):
    """Today versus season's average participation; long absences already baked in."""
    values=player_values(history)
    if len(values)<10 or len(roster)<15:return None
    change=np.zeros(2)
    for pid,(o,d,participation) in values.items():
        change+=(float(pid in roster)-participation)*np.array([o,d])
    return np.clip(change,-.3,.3)

def load_season(zip_path,schedule,season):
    with zipfile.ZipFile(zip_path) as z:
        files=[n for n in z.namelist() if n.endswith(".csv")]
        if len(files)!=1:raise ValueError("unexpected zip structure")
        rows=pd.read_csv(z.open(files[0]),usecols=COLS)
    rows=rows[(rows.situation=="5on5")&rows.position.isin(["C","L","R","LW","RW","D","F"])].copy()
    rows=rows.dropna(subset=COLS)
    rows=rows[~rows.duplicated(["gameId","playerTeam","playerId"],keep=False)]
    rows=rows[(rows.icetime>=0)&(rows.timeOnBench>=0)&(rows[RATECOLS]>=0).all(axis=1)]
    # Same team xG = on-ice + off-ice. Validate agreement across players.
    games=[]
    for (gid,t),g in rows.groupby(["gameId","playerTeam"],sort=False):
        if len(g)<15 or len(g)>22 or g.home_or_away.nunique()!=1 or g.opposingTeam.nunique()!=1:continue
        sec=g.icetime+g.timeOnBench;gf=g.OnIce_F_xGoals+g.OffIce_F_xGoals;ga=g.OnIce_A_xGoals+g.OffIce_A_xGoals
        if not 1800<=sec.median()<=3600 or max(gf.max()-gf.min(),ga.max()-ga.min())>.1 or sec.max()-sec.min()>60:continue
        # Include dressed skaters even with zero five-on-five minutes; zero data
        # are only used as availability information, never to estimate efficiency.
        players={int(r.playerId):np.array([1.,*(float(getattr(r,k)) for k in RATECOLS)]) for r in g.itertuples()}
        games.append({"gid":int(gid),"team":t,"side":g.home_or_away.iloc[0],"opponent":g.opposingTeam.iloc[0],
                      "day":str(g.gameDate.iloc[0]),"rate":np.array([sec.median(),gf.median(),ga.median()]),"players":players})
    s=schedule[schedule.home_score.notna()&schedule.away_score.notna()&schedule.game_type.isin(["R","P"])].drop_duplicates("game_id",keep=False).set_index("game_id")
    by=defaultdict(list)
    for g in games:by[g["gid"]].append(g)
    out=[]
    for gid,pair in by.items():
        if gid not in s.index or len(pair)!=2:continue
        h=next((r for r in pair if r["side"]=="HOME"),None);a=next((r for r in pair if r["side"]=="AWAY"),None)
        if h is None or a is None or h["team"]!=a["opponent"] or a["team"]!=h["opponent"] or h["day"]!=a["day"]:continue
        r=s.loc[gid]
        day=pd.to_datetime(h["day"],format="%Y%m%d").date().isoformat()
        # Exact NHL game ID; verify side abbreviations with known feed aliases.
        norm=lambda x:{"LAK":"LA","NJD":"NJ","SJS":"SJ","TBL":"TB","UTA":"UTA","UTAH":"UTA"}.get(str(x),str(x))
        if norm(r.home_team_abbr)!=norm(h["team"]) or norm(r.away_team_abbr)!=norm(a["team"]):continue
        out.append({"gid":gid,"day":day,"season":season,"h":h,"a":a,"hs":float(r.home_score),"as":float(r.away_score)})
    return out,len(s)

def replay(games):
    rows=[]
    for season in sorted({g["season"] for g in games}):
        hist=defaultdict(History);lg=np.zeros(3)
        by=defaultdict(list)
        for g in games:
            if g["season"]==season:by[g["day"]].append(g)
        for day,batch in sorted(by.items()):
            for g in batch:
                h,a=g["h"],g["a"];H,A=hist[h["team"]],hist[a["team"]]
                if min(H.games,A.games)<12 or lg[0]<100000:continue
                league=3600*lg[1]/lg[0]
                def team(x):
                    return (3600*x.rate[1:]+36000*league)/(x.rate[0]+36000)
                ho,hd=team(H);ao,ad=team(A)
                sec=lg[0]/(sum(t.games for t in hist.values()))
                # Independent season-to-date xG attack/defense proxy.
                bh=max(.5,ho+ad-league)*sec/3600;ba=max(.5,ao+hd-league)*sec/3600
                hp,ap=roster_delta(H,H.last),roster_delta(A,A.last)
                hc,ac=roster_delta(H,set(h["players"])),roster_delta(A,set(a["players"]))
                if any(x is None for x in (hp,ap,hc,ac)):continue
                # Home attack lift and away defensive lift have opposite signs.
                move=lambda u,v:np.clip([u[0]-v[1],v[0]-u[1]],-.4,.4)
                prior,confirmed=move(hp,ap),move(hc,ac)
                xg=np.array([h["rate"][1],a["rate"][1]]);actual=np.array([g["hs"],g["as"]])
                # Final-goal proxy uses the same xG baseline plus average non-5v5
                # scoring learnt on prior games. Margin unaffected by common level.
                non5=(sum(t.goals[0] for t in hist.values())-lg[1])/max(1,sum(t.games for t in hist.values()))
                base=np.array([bh,ba]);goal_base=base+non5
                rows.append({"gid":g["gid"],"day":day,"season":season,"xg_margin":float(xg[0]-xg[1]),
                             "xg_total":float(xg.sum()),"goal_margin":float(actual[0]-actual[1]),"goal_total":float(actual.sum()),
                             "base_xg_margin":float(base[0]-base[1]),"base_xg_total":float(base.sum()),
                             "base_goal_margin":float(goal_base[0]-goal_base[1]),"base_goal_total":float(goal_base.sum()),
                             "prior_margin":float(prior[0]-prior[1]),"prior_total":float(prior.sum()),
                             "dressed_proxy_margin":float(confirmed[0]-confirmed[1]),"dressed_proxy_total":float(confirmed.sum())})
            for g in batch:
                for t,x,y in ((g["h"],g["hs"],g["as"]),(g["a"],g["as"],g["hs"])):
                    state=hist[t["team"]];state.games+=1;state.rate+=t["rate"];state.goals+=np.array([x,y]);state.last=set(t["players"]);lg+=t["rate"]
                    for pid,stats in t["players"].items():
                        if stats[1]<=0:continue
                        state.players.setdefault(pid,np.zeros(7));state.players[pid]+=stats
    return pd.DataFrame(rows)

def score(d,metric):
    if len(d)<50:return {"n":len(d)}
    y=d[metric].to_numpy(float);b=d["base_"+metric].to_numpy(float)
    suffix=metric.split("_")[1];out={"n":len(d),"base_mae":float(np.abs(y-b).mean()),"base_rmse":float(np.sqrt(np.mean((y-b)**2)))}
    _,ix=np.unique(d.day,return_inverse=True);n=np.bincount(ix);w=np.random.default_rng(27).integers(0,len(n),(4000,len(n)))
    for name in ("prior","dressed_proxy"):
        delta=d[name+"_"+suffix].to_numpy(float);p=b+delta;gain=(y-b)**2-(y-p)**2;s=np.bincount(ix,gain)
        out[name]={"mae":float(np.abs(y-p).mean()),"rmse":float(np.sqrt(np.mean((y-p)**2))),"mean_abs_move":float(np.abs(delta).mean()),
                   "gain_ci95":np.quantile(s[w].sum(1)/n[w].sum(1),[.025,.975]).tolist()}
    return out

def main():
    p=argparse.ArgumentParser();p.add_argument("--local",type=Path,required=True);p.add_argument("--out",type=Path,required=True);a=p.parse_args()
    games=[];coverage={}
    for y in range(2022,2027):
        g,n=load_season(a.local/f"skaters-{y}.zip",pd.read_csv(a.local/f"nhl-{y+1}.csv"),y)
        games+=g;coverage[str(y)]={"matched":len(g),"schedule_finals":n};print(y,coverage[str(y)],flush=True)
    d=replay(games)
    if len(d)<1000:raise ValueError(f"too few replay games {len(d)}")
    out={"method":"MoneyPuck skater five-on-five xG and sportsdataverse NHL final scores; chronological date-batched score proxy, no goalie/weather/market replay. Prior roster is knowable, actual dressed roster is a hindsight upper-bound (not timestamped pregame). Team attendance baseline avoids repeatedly pricing long absences. No live promotion.",
         "coverage":coverage,"games":len(d),"cut":CUT,"groups":{k:{m:score(z,m) for m in ("xg_margin","xg_total","goal_margin","goal_total")} for k,z in {"before_cut":d[d.day<CUT],"after_cut":d[d.day>=CUT],**{str(y):g for y,g in d.groupby("season")}}.items()}}
    a.out.write_text(json.dumps(out,indent=2,allow_nan=False)+"\n");print(json.dumps(out,indent=2))
if __name__=="__main__":main()
