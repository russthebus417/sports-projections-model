"""NFL chronological sensitivity audit using nflverse games.csv.
Score proxy matches the V2.5 score-only replay, not today's EPA model.
Secondary 2026 margin replay uses frozen through-2025 QB state, previous-week
starter inference, and no live injury feed; also not a full production replay.
"""
from __future__ import annotations
import argparse
import json
import math
from pathlib import Path
from collections import defaultdict
import pandas as pd
from models.elo import EloRatingEngine
from models.ensemble import load_ensemble_weights
from models.distributions import shrinkage
from models.nfl_rating import NFLRating, _state
from weight_research import evaluate, choose

def devig(home,away):
    if pd.isna(home) or pd.isna(away) or not home or not away:
        return None
    p=lambda x:100/(100+x) if x>0 else -x/(100-x)
    return p(home)/(p(home)+p(away))

def replay(df):
    by=defaultdict(list); qb_rows=[]
    season=None; elo=None; hist={}
    # Same-day games are all forecast before any scores from that day are ingested.
    for (yr,day),group in df.groupby(["season","gameday"],sort=True):
        if season!=yr:
            # Live Elo uses last and current season, with no older scores.
            elo=EloRatingEngine("nfl")
            for r in df[(df.season==yr-1)&(df.game_type=="REG")].itertuples():
                elo.update(r.home_team,r.away_team,r.home_score,r.away_score,neutral=r.location=="Neutral",season=int(r.season))
            elo.regress_for_new_season(int(yr))
            hist={}; season=yr
        if yr>=2024:
            for r in group.itertuples():
                h,a=r.home_team,r.away_team; hh,ah=hist.get(h,[]),hist.get(a,[])
                if len(hh)<2 or len(ah)<2:
                    continue
                neutral=r.location=="Neutral"
                rate=lambda xs,i:shrinkage(sum(x[i] for x in xs)/len(xs),len(xs),22.5,6.)
                hf,ha,af,aa=rate(hh,0),rate(hh,1),rate(ah,0),rate(ah,1)
                rest=float(r.home_rest-r.away_rest) if pd.notna(r.home_rest) and pd.notna(r.away_rest) else 0.
                ma=(hf-ha)-(af-aa)+(0 if neutral else 1.8)+.18*max(-4,min(4,rest))
                ta=.5*(hf+aa+af+ha)+1.2*(str(r.roof).lower() in ("dome","closed"))
                ep=elo.predict(h,a,neutral=neutral)
                margin=r.home_score-r.away_score; total=r.home_score+r.away_score
                pm=devig(r.home_moneyline,r.away_moneyline)
                def val(v):return float(v) if pd.notna(v) else None
                data={"margin":(ma,ep["proj_margin"],margin,val(r.spread_line)),
                      "total":(ta,ep["proj_total"],total,val(r.total_line)),
                      "win":(.5*(1+math.erf(ma/(13.5*math.sqrt(2)))),ep["home_win_prob"],int(margin>0),pm)}
                for m,(x,y,z,market) in data.items():
                    if m=="win" and not margin:continue
                    by[(int(yr),m)].append({"a":float(x),"b":float(y),"actual":float(z),"market":market})
                if yr==2026 and r.game_type=="REG":
                    qb_rows.append({"game_id":r.game_id,"week":int(r.week),"b":float(ep["proj_margin"]),"actual":float(margin),"market":val(r.spread_line)})
        for r in group.itertuples():
            hist.setdefault(r.home_team,[]).append((r.home_score,r.away_score))
            hist.setdefault(r.away_team,[]).append((r.away_score,r.home_score))
            if r.game_type=="REG":
                elo.update(r.home_team,r.away_team,r.home_score,r.away_score,neutral=r.location=="Neutral",season=int(yr))
    return by,qb_rows

def qb_replay(df,base):
    state=_state()
    if state["season"]!=2025:
        raise ValueError("Frozen QB state must end in 2025 for this 2026 replay")
    passes=pd.DataFrame(columns=["season","week","team","qb","e","n"])
    games=df.set_index("game_id",drop=False); ratings={}; result=[]
    for x in base:
        week=x["week"]
        if week not in ratings:
            ratings[week]=NFLRating(df,passes,2026,week,state)
        r=games.loc[x["game_id"]]; rating=ratings[week]
        h,a=r.home_team,r.away_team
        hq,_=rating.tonight(h,{}); aq,_=rating.tonight(a,{})
        rest=float(r.home_rest-r.away_rest) if pd.notna(r.home_rest) and pd.notna(r.away_rest) else 0.
        m=rating.margin(h,a,hq,aq,r.location=="Neutral",rest)
        if m is not None:result.append({**x,"a":m})
    return result

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--games",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--source",required=True)
    p.add_argument("--through",default="2026-12-26")
    a=p.parse_args()
    df=pd.read_csv(a.games,low_memory=False)
    df=df[df.home_score.notna()&df.away_score.notna()&(df.gameday<=a.through)].drop_duplicates("game_id").sort_values(["season","gameday","gametime","game_id"])
    by,qb=replay(df)
    w=load_ensemble_weights()["nfl"]
    result={"version":"nfl_weight_sensitivity_v1","source":a.source,"through":a.through,"scope":"Score-history proxy; not full live EPA, injury, or weather model. Historical odds are archived lines, not verified execution prices. 2026 replay is retrospective, not prospective.","development":"2024","validation":"2025","historical_holdout":"2026","metrics":{}}
    for metric,key in (("margin","ml"),("total","total"),("win","ml")):
        iw=w[key]["weights"][0]; t=w[key]["temperature"] if metric=="win" else 1.
        selected=choose(by[(2024,metric)],iw,metric,t)
        result["metrics"][metric]={"selected_a_weight":selected,**{str(yr):evaluate(by[(yr,metric)],iw,metric,selected,t) for yr in (2024,2025,2026)}}
    q=qb_replay(df,qb)
    result["qb_margin_2026"]={"scope":"QB values frozen through 2025; prior-week starter inference; no live injury reports, current-season passing updates, or other injury adjustments. Fixed candidate comparisons only.","results":evaluate(q,w["ml"]["weights"][0],"margin")}
    a.out.write_text(json.dumps(result,indent=2)+"\n")
    print(json.dumps(result,indent=2))
if __name__=="__main__":
    main()
