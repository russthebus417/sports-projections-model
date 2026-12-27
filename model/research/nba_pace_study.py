"""Opponent-adjusted NBA tempo: day-batched historical replay, no live changes."""
from __future__ import annotations
import argparse,json
from pathlib import Path
import numpy as np
import pandas as pd

CUT="2026-03-16"
from models.nba_pace import games_from_logs, adjusted_pace, PRIMARY_WEIGHT

def replay(g):
    out=[]
    for season,df in g.groupby("season"):
        df=df.sort_values("date")
        for day,current in df.groupby("date",sort=True):
            past=df[df.date<day]
            if len(past)<100:continue
            league=float(past.pace.mean()); lg_or=100*(past.pts_h.sum()+past.pts_a.sum())/(2*past.poss.sum())
            duration=float(past.time_factor.mean())
            pmean,delta=adjusted_pace(past,sorted(set(past.home)|set(past.away)),day)
            def team(t):
                h=past[past.home==t];a=past[past.away==t];n=len(h)+len(a)
                if n<8:return None
                pace=float((h.pace.sum()+a.pace.sum()+6*league)/(n+6))
                poss=float(h.poss.sum()+a.poss.sum())
                off=(100*(h.pts_h.sum()+a.pts_a.sum())+800*lg_or)/(poss+800)
                defense=(100*(h.pts_a.sum()+a.pts_h.sum())+800*lg_or)/(poss+800)
                return pace,off,defense
            for r in current.itertuples():
                h,a=team(r.home),team(r.away)
                if h is None or a is None:continue
                base=.65*(h[0]+a[0])/2+.35*league
                alt=float(np.clip(pmean+delta[r.home]+delta[r.away],85,115))
                shift=PRIMARY_WEIGHT*np.clip(alt-base,-5,5)
                ppp=(h[1]+a[2]+a[1]+h[2]-2*lg_or)/100
                out.append({"date":day,"season":int(season),"game_id":str(r.game_id),
                            "pace_actual":r.pace,"pace_base":base,"pace_alt":base+shift,
                            "total_actual":r.pts_h+r.pts_a,"total_base":base*duration*ppp,"total_alt":(base+shift)*duration*ppp})
    return pd.DataFrame(out)

def report(d,metric):
    if len(d)<50:return {"n":len(d),"status":"insufficient sample"}
    y=d[metric+"_actual"].to_numpy(float); b=d[metric+"_base"].to_numpy(float);c=d[metric+"_alt"].to_numpy(float)
    def s(x):
        e=y-x;return {"mae":float(np.abs(e).mean()),"rmse":float(np.sqrt((e**2).mean()))}
    _,ix=np.unique(d.date,return_inverse=True);ng=np.bincount(ix);dg=np.bincount(ix,(y-b)**2-(y-c)**2)
    w=np.random.default_rng(28).integers(0,len(ng),(4000,len(ng)))
    return {"n":len(d),"baseline":s(b),"challenger":s(c),"mean_abs_move":float(np.abs(c-b).mean()),
            "paired_mse_gain_ci95":np.quantile(dg[w].sum(1)/ng[w].sum(1),[.025,.975]).tolist()}

def run(g):
    d=replay(g)
    if len(d)<500:raise ValueError("insufficient replay games")
    groups={"before_cut":d[d.date<CUT],"after_cut":d[d.date>=CUT]}
    groups.update({str(y):x for y,x in d.groupby("season")})
    return {"method":"Same-day holdout. Box-score possessions normalized to 48 minutes; both totals use the same prior season-to-date scoring efficiencies and expected overtime duration. Fixed 50% blend of opponent-adjusted pace. Not a full live totals replay or closing-price test.",
            "cut":CUT,"games":len(d),"metrics":{k:{m:report(x,m) for m in ("pace","total")} for k,x in groups.items()}}

def main():
    p=argparse.ArgumentParser();p.add_argument("--logs",type=Path);p.add_argument("--out",type=Path,required=True);a=p.parse_args()
    games=[]
    for year in range(2022,2028):
        if a.logs: raw=pd.read_csv(a.logs/f"{year}.csv")
        else:
            from data.advanced import SDV_NBA_TEAM_LOGS
            from data import http
            import io
            raw=pd.read_csv(io.BytesIO(http.get(SDV_NBA_TEAM_LOGS.format(season_year=year),as_json=False,timeout=90,cache_seconds=86400)))
        g=games_from_logs(raw,year);games.append(g);print("season",year,"games",len(g),flush=True)
    report_=run(pd.concat(games,ignore_index=True));a.out.write_text(json.dumps(report_,indent=2,allow_nan=False)+"\n")
    print(json.dumps(report_,indent=2))
if __name__=="__main__":main()
