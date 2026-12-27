"""Fixed NFL pass-pressure matchup challenger on previous-week inputs.
No writes to live weights. Preserve the project's reserved 2026 week 16+ window.
"""
from __future__ import annotations
import argparse,json
from pathlib import Path
import numpy as np
import pandas as pd
from models.nfl_pressure import weekly_pressure,ratings,effects
from models.nfl_rating import NFLRating,dropbacks,BLEND,ELO_QB
from models.elo import EloRatingEngine
from models.ensemble import load_ensemble_weights

def score(rows,metric):
    rs=[r for r in rows if r[metric+"_market"] is not None]
    if len(rs)<50:return {"n":len(rs),"status":"insufficient sample"}
    y=np.array([r[metric+"_actual"] for r in rs]);base=np.array([r[metric+"_base"] for r in rs]);delta=np.array([r[metric+"_delta"] for r in rs]);m=np.array([r[metric+"_market"] for r in rs])
    def stats(p):
        e=p-y
        return {"mae":float(np.abs(e).mean()),"rmse":float(np.sqrt(np.mean(e**2)))}
    # Week blocks preserve dependence between games in a single slate.
    keys=[r["season"]*100+r["week"] for r in rs];_,ix=np.unique(keys,return_inverse=True)
    old=(base-y)**2; new=(base+delta-y)**2
    s=np.bincount(ix,old-new);n=np.bincount(ix)
    w=np.random.default_rng(45).integers(0,len(n),(4000,len(n)))
    interval=np.quantile(s[w].sum(1)/n[w].sum(1),[.025,.975])
    return {"n":len(rs),"weeks":len(n),"baseline":stats(base),"challenger":stats(base+delta),"closing_market":stats(m),
            "market_plus_pressure":stats(m+delta),"paired_mse_gain_ci95":interval.tolist(),
            "average_absolute_move":float(np.abs(delta).mean())}

def replay(games,weekly,passes):
    out=[]; tw=load_ensemble_weights()["nfl"]["total"]["weights"][0]
    games=games[games.home_score.notna()&games.away_score.notna()].sort_values(["season","week","gameday","game_id"])
    for season in sorted(games.season.unique()):
        if season<2021 or season>2026:continue
        elo=EloRatingEngine("nfl")
        prev=games[(games.season==season-1)&(games.game_type=="REG")]
        for r in prev.itertuples():elo.update(r.home_team,r.away_team,r.home_score,r.away_score,neutral=r.location=="Neutral",season=int(r.season))
        elo.regress_for_new_season(int(season))
        for week,group in games[games.season==season].groupby("week"):
            if season==2026 and week>=16:break
            rr=ratings(weekly,season,week)
            q=NFLRating(games,passes,int(season),int(week))
            for r in group.itertuples():
                h,a=r.home_team,r.away_team
                f=effects(rr,h,a)
                if f is None or week<5:continue
                rest=float(r.home_rest-r.away_rest) if pd.notna(r.home_rest) and pd.notna(r.away_rest) else 0.
                hq,_=q.tonight(h,{});aq,_=q.tonight(a,{})
                margin=q.margin(h,a,hq,aq,r.location=="Neutral",rest)
                if margin is None:continue
                # Same quarterback adjustment rule as live Elo, with prior-week starter proxy.
                hr,ar=q.recent(h),q.recent(a)
                adj=ELO_QB*((hq-hr)-(aq-ar)) if hr is not None and ar is not None else 0.
                p=elo.predict(h,a,neutral=r.location=="Neutral",player_margin_delta=adj)
                # Totals baseline is a prior-score proxy, not the full live EPA model.
                prior=games[(games.season==season)&(games.week<week)]
                def points(t):
                    x=prior[prior.home_team==t];z=prior[prior.away_team==t]
                    n=len(x)+len(z);return ((x.home_score.sum()+z.away_score.sum()+6*22.5)/(n+6),(x.away_score.sum()+z.home_score.sum()+6*22.5)/(n+6))
                hf,ha=points(h);af,aa=points(a)
                total=tw*.5*(hf+ha+af+aa)+(1-tw)*p["proj_total"]
                val=lambda x:float(x) if pd.notna(x) else None
                out.append({"season":int(season),"week":int(week),"game":r.game_id,
                            "margin_actual":float(r.home_score-r.away_score),"total_actual":float(r.home_score+r.away_score),
                            "margin_market":val(r.spread_line),"total_market":val(r.total_line),
                            "margin_base":BLEND*margin+(1-BLEND)*p["proj_margin"],"total_base":total,
                            "margin_delta":f["pressure_margin"],"total_delta":f["pressure_total"]})
            for r in group.itertuples():
                if r.game_type=="REG":elo.update(r.home_team,r.away_team,r.home_score,r.away_score,neutral=r.location=="Neutral",season=int(season))
    return out

def main():
    from data import advanced
    p=argparse.ArgumentParser();p.add_argument("--out",required=True);a=p.parse_args()
    games=advanced.nflverse_games();games=games[games.season.between(2020,2026)]
    ws=[];qs=[]
    for season in range(2020,2027):
        pbp=advanced.nflverse_pbp(season)
        if season==2026:pbp=pbp[pbp.week<16]
        ws.append(weekly_pressure(pbp))
        # QB designed-run identification must never use later-week plays.
        for wk in sorted(pbp.week.dropna().unique()):
            q=dropbacks(pbp[pbp.week<=wk])
            qs.append(q[q.week==wk])
        print("Loaded",season,len(pbp),len(ws[-1]),flush=True)
    rows=replay(games,pd.concat(ws,ignore_index=True),pd.concat(qs,ignore_index=True))
    if len(rows)<400:raise ValueError("Too few paired replay rows")
    groups={"2021-24":[r for r in rows if r["season"]<=2024],"2025-26_wk15":[r for r in rows if r["season"]>=2025]}
    for year in range(2021,2027):groups[str(year)]=[r for r in rows if r["season"]==year]
    report={"method":"Fixed matchup interaction; prior weeks only; sack/QB-hit proxy, not true pressure. No archived OL injuries in replay; score-only totals proxy; QB/score margin proxy; closing lines not executable prices. No 2026 week 16+ evaluation.",
            "groups":{k:{m:score(v,m) for m in ("margin","total")} for k,v in groups.items()}}
    Path(a.out).write_text(json.dumps(report,indent=2,allow_nan=False)+"\n")
    print(json.dumps(report,indent=2))
if __name__=="__main__": main()
