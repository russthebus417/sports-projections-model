"""UFC opponent-adjusted skill model. Research only; no odds enter fitting."""
from __future__ import annotations
import argparse, json, math, io
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
import numpy as np
import pandas as pd
from research.extended_sports_audit import Fighter, UFC_URL, download, fight_key, norm, pair, clock, sigmoid, probability_metrics
from research.next_stage import namekey, ufc_odds_match, ODDS_URL

CUT=date(2023,1,1)
FEATURES=("record","elo","defense","layoff","opponent_quality","result_vs_opponent",
          "strike_attack","strike_defense","td_attack","td_defense","grappling_matchup")
HALF_DAYS=730
RIDGE=25.

@dataclass
class State(Fighter):
    history:list=field(default_factory=list)
    strike_attempt:float=0.
    td_attempt:float=0.
    td_landed:float=0.

    def rates(self):
        return ((self.landed+60*3.6)/(self.minutes+60),
                (self.absorbed+60*3.6)/(self.minutes+60),
                (self.td_landed+20*.35)/(self.td_attempt+20),
                (self.opp_td_landed+20*.35)/(self.opp_td_attempt+20))

    def recent(self,day):
        # Each observation contains opponent strength and performance relative
        # to opponent expectations frozen before the earlier fight.
        v=np.zeros(8)
        for when,values in self.history:
            if when>=day:continue
            v+=.5**((day-when).days/HALF_DAYS)*np.asarray(values)
        n,quality,residual,mins,strike_off,strike_def,tda,tdd=v
        return np.array([quality/(n+3),residual/(n+5),
                         strike_off/(mins+60),strike_def/(mins+60),tda/(mins+45),tdd/(mins+45)])

def feature(a,b,day):
    x,y=a.recent(day),b.recent(day)
    # Matchup-specific takedown pressure: how frequently a fighter attempts
    # takedowns and how often the opponent has conceded them.
    ar,br=a.rates(),b.rates()
    grap=(a.td_attempt/(a.minutes+30)*(br[3]-.35)-b.td_attempt/(b.minutes+30)*(ar[3]-.35))
    return np.array([a.record_rating()-b.record_rating(),(a.elo-b.elo)*math.log(10)/400,
                     a.defense()-b.defense(),a.layoff(day)-b.layoff(day),*(x-y),grap])

def replay(events,results,stats,through):
    dates={}
    for r in events.to_dict("records"):
        d=pd.to_datetime(r["DATE"],errors="coerce")
        if pd.notna(d):dates[norm(r["EVENT"])]=d.date()
    stat_map=defaultdict(dict)
    for r in stats.to_dict("records"):
        ss,td=pair(r.get("SIG.STR.",r.get("SIG. STR."))),pair(r["TD"])
        if ss and td:stat_map[(fight_key(r),str(r["ROUND"]))][norm(r["FIGHTER"])]=(ss,td)
    cards=defaultdict(list)
    for r in results.drop_duplicates("URL").to_dict("records"):
        d=dates.get(norm(r["EVENT"]));n=[norm(s) for s in str(r["BOUT"]).split(" vs. ")]
        outcome=str(r["OUTCOME"]).strip().upper().replace(" ","")
        if d and d<=through and len(n)==2 and n[0]!=n[1] and outcome in ("W/L","L/W"):cards[d].append((r,n,int(outcome=="L/W")))
    states=defaultdict(State);rows=[]
    for day,bouts in sorted(cards.items()):
        updates=[]
        for r,n,w in bouts:
            a,b=(states[t] for t in n);f=feature(a,b,day)
            p=sigmoid(f[1]);baseline=sigmoid(f[0]+f[2]+f[3])
            if min(a.wins+a.losses,b.wins+b.losses)>=2 and min(a.minutes,b.minutes)>=15:
                rows.append({"day":str(day),"year":day.year,"fighters":n,"actual":w,"features":f.tolist(),
                             "old":[baseline,1-baseline]})
            # Aggregate only paired rounds. Each expectation is captured BEFORE
            # any fight that day is incorporated in the ratings.
            mins=0.; totals=np.zeros((2,4))
            try:rounds=int(r["ROUND"]); final=clock(r["TIME"])
            except (ValueError,TypeError):rounds=0;final=None
            if final is not None and 0<final<=5 and 1<=rounds<=5:
                for i in range(1,rounds+1):
                    q=stat_map.get((fight_key(r),f"Round {i}"),{})
                    if not all(t in q for t in n):q=stat_map.get((fight_key(r),str(i)),{})
                    if not all(t in q for t in n):continue
                    mins+=final if i==rounds else 5
                    for j,t in enumerate(n):
                        ss,td=q[t];totals[j]+=(*ss,*td)
            updates.append((n,w,p,mins,totals,(a.rates(),b.rates()),(a.elo,b.elo)))
        for n,w,p,mins,totals,rates,elos in updates:
            for i,t in enumerate(n):
                f=states[t];other=1-i;own=totals[i];opp=totals[other];opp_rates=rates[other]
                win=float(i==w);expect=p if i==0 else 1-p
                # Per-minute residuals against opponent offensive/defensive history.
                f.history.append((day,[1,(elos[other]-1500)*math.log(10)/400,win-expect,mins,
                    own[0]-mins*opp_rates[1],mins*opp_rates[0]-opp[0],
                    own[2]-own[3]*opp_rates[3],opp[3]*opp_rates[2]-opp[2]]))
                f.elo+=24*(win-expect);f.wins+=int(win);f.losses+=int(not win);f.last=day
                f.minutes+=mins;f.landed+=own[0];f.strike_attempt+=own[1];f.absorbed+=opp[0];f.opp_attempt+=opp[1]
                f.td_landed+=own[2];f.td_attempt+=own[3];f.opp_td_landed+=opp[2];f.opp_td_attempt+=opp[3]
    return rows,dict(states)

def fit(rows,cols):
    d=[r for r in rows if "2012-01-01"<=r["day"]<CUT.isoformat()]
    if len(d)<300:raise ValueError("not enough training bouts")
    x=np.array([r["features"] for r in d])[:,cols];y=np.array([r["actual"]==0 for r in d],float)
    # RMS scaling, not mean centering: swapping fighters must invert the logit.
    std=np.sqrt((x*x).mean(0));std=np.maximum(std,.01);x=x/std;b=np.zeros(x.shape[1])
    for _ in range(25):
        p=1/(1+np.exp(-np.clip(x@b,-20,20)))
        h=x.T@((p*(1-p))[:,None]*x)+RIDGE*np.eye(x.shape[1])
        step=np.linalg.solve(h,x.T@(y-p)-RIDGE*b);b+=step
        if np.linalg.norm(step)<1e-8:break
    coef=np.zeros(len(FEATURES));coef[cols]=b/std
    return coef

def predict(features,coef):
    p=sigmoid(float(np.dot(features,coef)))
    return [p,1-p]

def models(rows):
    return {"calibrated_record_defense":fit(rows,[0,2,3]),"elo_defense":fit(rows,[0,1,2,3]),
            "opposition":fit(rows,list(range(len(FEATURES))))}

def audit(rows,odds):
    coef=models(rows)
    for r in rows:
        for k,b in coef.items():r[k]=predict(r["features"],b)
    matched=ufc_odds_match(rows,odds)
    keys=["old",*coef]
    from forecast_tracker import blend
    for r in matched:
        b=blend(r["opposition"][0],r["closing"][0],.15,True)
        r["closing_15pct"]=[b,1-b]
    def gain_ci(d,new,old):
        if len(d)<30:return None
        y=np.array([r["actual"]==0 for r in d],float)
        x=np.array([r[new][0] for r in d]);b=np.array([r[old][0] for r in d])
        gain=2*((y-b)**2-(y-x)**2)
        _,ix=np.unique([r["day"] for r in d],return_inverse=True)
        counts=np.bincount(ix);sums=np.bincount(ix,gain)
        rng=np.random.default_rng(20261227);w=rng.integers(0,len(counts),(4000,len(counts)))
        return {"gain":float(gain.mean()),"ci95":np.quantile(sums[w].sum(1)/counts[w].sum(1),[.025,.975]).tolist()}
    def summary(group):
        d=[r for r in rows if group(r)];m=[r for r in matched if group(r)]
        return {"all":probability_metrics(d,keys),"paired":probability_metrics(m,[*keys,"closing","closing_15pct"]),
                "opposition_gain_vs_old":gain_ci(d,"opposition","old"),
                "closing_blend_gain_vs_closing":gain_ci(m,"closing_15pct","closing")}
    result={"method":"Fixed ridge logistic feature sets; training 2012-2022, chronological evaluation 2023 onward. Opponent skill inputs frozen before each earlier fight, no same-day result updates. UFC-only records and archived closing prices, not full ESPN live profile. No market input to fit.",
            "features":list(FEATURES),"coefficients":{k:v.tolist() for k,v in coef.items()},"holdout":summary(lambda r:r["day"]>=CUT.isoformat()),
            "by_year":{str(y):summary(lambda r,y=y:r["year"]==y) for y in range(2023,2027)},
            "latest_matched":max(r["day"] for r in matched) if matched else None}
    return result

def load(through,local=None):
    files=[pd.read_csv(local/f"{n}.csv") if local else pd.read_csv(io.BytesIO(download(UFC_URL.format(name=n))))
           for n in ("ufc_event_details","ufc_fight_results","ufc_fight_stats")]
    return replay(*files,through)

def live_state(through):
    rows,states=load(through)
    by=defaultdict(list)
    for n,s in states.items():by[namekey(n)].append(s)
    ready={k:v[0] for k,v in by.items() if k and len(v)==1}
    latest=max(r["day"] for r in rows)
    if (through-date.fromisoformat(latest)).days>45:raise ValueError("stale UFCStats archive")
    frozen=json.loads((Path(__file__).parent/"results"/"ufc-opposition-2026-12-27.json").read_text())
    if frozen["features"]!=list(FEATURES):raise ValueError("incompatible frozen UFC coefficients")
    coef={k:np.asarray(v,float) for k,v in frozen["coefficients"].items()}
    if any(len(v)!=len(FEATURES) or not np.isfinite(v).all() for v in coef.values()):raise ValueError("invalid UFC coefficients")
    return {"fighters":ready,"coefficients":coef,"latest":latest}

def live_predict(game,state,day):
    if not state:return None
    h,a=(state["fighters"].get(namekey((game.get(side) or {}).get("name",""))) for side in ("home","away"))
    if h is None or a is None or h is a or min(h.wins+h.losses,a.wins+a.losses)<2 or min(h.minutes,a.minutes)<15:return None
    if not h.last or not a.last or max(h.last,a.last)>=day:return None
    f=feature(h,a,day)
    return {"candidate":predict(f,state["coefficients"]["opposition"]),"elo_defense":predict(f,state["coefficients"]["elo_defense"]),
            "details":{"home_ufc_bouts":h.wins+h.losses,"away_ufc_bouts":a.wins+a.losses,"source_through":state["latest"]}}

def main():
    p=argparse.ArgumentParser();p.add_argument("--through",default="2026-12-26");p.add_argument("--local",type=Path);p.add_argument("--odds",type=Path);p.add_argument("--out",type=Path,required=True);a=p.parse_args()
    rows,_=load(date.fromisoformat(a.through),a.local)
    odds=pd.read_parquet(a.odds if a.odds else io.BytesIO(download(ODDS_URL)))
    r=audit(rows,odds);a.out.write_text(json.dumps(r,indent=2,allow_nan=False)+"\n");print(json.dumps(r,indent=2))
if __name__=="__main__":main()
