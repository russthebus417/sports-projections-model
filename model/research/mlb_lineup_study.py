"""Retrosheet date-batched MLB starting-order study. Realized orders are hindsight
availability proxies; no game-day batting results enter their predicted ratings.
The information used here was obtained free of charge from and is copyrighted
by Retrosheet. Interested parties may contact Retrosheet at 20 Sunset Rd.,
Newark, DE 19711.
"""
from __future__ import annotations
import argparse
from collections import defaultdict
from io import BytesIO
import json
from pathlib import Path
import zipfile
import numpy as np
import pandas as pd
from models.ice_diamond_context import lineup_delta

NOTICE="The information used here was obtained free of charge from and is copyrighted by Retrosheet. Interested parties may contact Retrosheet at 20 Sunset Rd., Newark, DE 19711."
STATS=["b_pa","b_ab","b_h","b_d","b_t","b_hr","b_w","b_hbp","b_sf","b_r"]
BASE=["gid","id","team","b_lp","b_seq","date","vishome","opp","gametype","stattype"]
REG={"regular","regularseason","r","reg"}
LEVEL=4.5

def get_year(year, local=None):
    if local:
        raw=(Path(local)/f"{year}csvs.zip").read_bytes()
    else:
        import requests
        url=f"https://www.retrosheet.org/downloads/{year}/{year}csvs.zip"
        r=requests.get(url,timeout=60);r.raise_for_status();raw=r.content
    with zipfile.ZipFile(BytesIO(raw)) as z:
        # Season downloads sometimes prefix/suffix the master CSV names.
        files=[n for n in z.namelist() if n.lower().endswith(".csv") and "batting" in n.rsplit("/",1)[-1].lower()]
        if len(files)!=1:raise ValueError(f"{year}: expected one batting CSV, archive entries: {z.namelist()[:20]}")
        return pd.read_csv(z.open(files[0]),usecols=BASE+STATS,low_memory=False)

def prepare(frame):
    game_type=frame.gametype.astype(str).str.lower().str.replace(r"[^a-z]","",regex=True)
    d=frame[(game_type.isin(REG))&(frame.stattype=="value")].copy()
    if not len(d):raise ValueError(f"No recognized regular season batting data: {sorted(frame.gametype.astype(str).unique())}")
    d["day"]=pd.to_datetime(d.date.astype(str),format="mixed",errors="coerce").dt.date.astype(str)
    for k in STATS+["b_lp","b_seq"]:d[k]=pd.to_numeric(d[k],errors="coerce")
    d=d.dropna(subset=STATS+["gid","id","team","opp"])
    d=d[(d[STATS]>=0).all(axis=1)&(d.day!="NaT")]
    out=[]
    for gid,g in d.groupby("gid",sort=False):
        if g.day.nunique()!=1 or g.team.nunique()!=2:continue
        sides={}
        for (t,side),rows in g.groupby(["team","vishome"],sort=False):
            if side not in ("h","v") or side in sides or rows.opp.nunique()!=1 or rows.id.duplicated().any():continue
            starters=rows[rows.b_seq==1].sort_values("b_lp")
            # A complete nine-player batting order, not inferred from plate appearances.
            if list(starters.b_lp)!=list(range(1,10)) or len(set(starters.id))!=9:continue
            totals=rows[STATS].to_numpy(float).sum(axis=0)
            if totals[0]<20 or totals[0]>90 or totals[9]>40:continue
            sides[side]={"team":t,"opp":rows.opp.iloc[0],"order":list(starters.id),"stats":totals,
                         "players":dict(zip(rows.id,rows[STATS].to_numpy(float)))}
        if set(sides)=={"h","v"} and sides["h"]["team"]==sides["v"]["opp"] and sides["h"]["opp"]==sides["v"]["team"]:
            out.append((g.day.iloc[0],str(gid),sides["h"],sides["v"]))
    return sorted(out)

def ops(stats):
    pa,ab,h,d,t,hr,bb,hbp,sf,_=stats
    if ab<=0 or ab+bb+hbp+sf<=0:return None
    x=(h+bb+hbp)/(ab+bb+hbp+sf)+(h+d+2*t+3*hr)/ab
    return float(x) if .3<=x<=1.5 else None

def rating(cur,prior,k):
    a,b=ops(cur),ops(prior)
    n=cur[0] if a is not None else 0; p=prior[0]*.5 if b is not None else 0
    if n+p<50:return None
    return float((n*(a or 0)+p*(b or 0)+k*.720)/(n+p+k))

def replay(seasons):
    """Each date/both halves of a doubleheader use only the preceding date."""
    past_p,past_t,past_g,past_ra={},{},{},{}
    rows=[];coverage={}
    for year,games in sorted(seasons.items()):
        pl=defaultdict(lambda:np.zeros(len(STATS)));tm=defaultdict(lambda:np.zeros(len(STATS)))
        gp=defaultdict(int);ra=defaultdict(float)
        byday=defaultdict(list)
        for game in games:byday[game[0]].append(game)
        eligible=0
        for day,group in sorted(byday.items()):
            for _,gid,h,a in group:
                sides=(h,a);teams=[r["team"] for r in sides]
                if any(gp[t]+.5*past_g.get(t,0)<20 for t in teams):continue
                def scores(t):
                    den=gp[t]+.5*past_g.get(t,0)+25
                    return ((tm[t][-1]+.5*past_t.get(t,np.zeros(len(STATS)))[-1]+25*LEVEL)/den,
                            (ra[t]+.5*past_ra.get(t,0)+25*LEVEL)/den)
                hr,hd=scores(teams[0]);ar,ad=scores(teams[1])
                pred=[hr*ad/LEVEL+.08,ar*hd/LEVEL-.08]
                deltas=[];rated=[]
                for side,mu in zip(sides,pred):
                    t=side["team"]
                    values={pid:rating(pl[pid],past_p.get(pid,np.zeros(len(STATS))),150) for pid in side["order"]}
                    base=rating(tm[t],past_t.get(t,np.zeros(len(STATS))),500)
                    change=lineup_delta(side["order"],values,base,mu)
                    if not change:break
                    deltas.append(change["delta"]);rated.append(change["rated"])
                if len(deltas)!=2:continue
                eligible+=1
                rows.append({"year":year,"day":day,"actual":[float(h["stats"][-1]),float(a["stats"][-1])],
                             "base":pred,"adjust":deltas,"rated":rated})
            for _,_,h,a in group:
                for s,o in ((h,a),(a,h)):
                    t=s["team"];tm[t]+=s["stats"];gp[t]+=1;ra[t]+=o["stats"][-1]
                    for pid,x in s["players"].items():pl[pid]+=x
        coverage[year]={"complete_orders":len(games),"eligible_pairs":eligible}
        past_p,past_t,past_g,past_ra=dict(pl),dict(tm),dict(gp),dict(ra)
    return rows,coverage

def summarize(rows):
    result={}
    for year in sorted({r["year"] for r in rows}):
        cohort=[r for r in rows if r["year"]==year]
        if not cohort:continue
        y=np.asarray([r["actual"] for r in cohort]);b=np.asarray([r["base"] for r in cohort]);d=np.asarray([r["adjust"] for r in cohort])
        rec={"n":len(cohort),"all_18_rated":sum(min(r["rated"])==9 for r in cohort),"metrics":{}}
        dates=np.array([r["day"] for r in cohort]);_,idx=np.unique(dates,return_inverse=True);n=np.bincount(idx)
        draws=np.random.default_rng(311).integers(0,len(n),size=(1500,len(n)))
        for metric,w in (("margin",np.array([1,-1])),("total",np.array([1,1]))):
            target=y@w;base=b@w;delta=d@w
            old=base-target
            rec["metrics"][metric]={"baseline":{"mae":float(np.mean(abs(old))),"rmse":float(np.sqrt(np.mean(old**2)))}}
            for name,z in (("half_lineup",.5),("full_lineup",1.)):
                e=old+z*delta;gain=np.bincount(idx,weights=old**2-e**2)
                ci=np.quantile(gain[draws].sum(axis=1)/n[draws].sum(axis=1),[.025,.975]).tolist()
                rec["metrics"][metric][name]={"mae":float(np.mean(abs(e))),"rmse":float(np.sqrt(np.mean(e**2))),"paired_mse_gain_ci95":ci,"mean_abs_change":float(np.mean(abs(z*delta)))}
        result[year]=rec
    return result

def main():
    p=argparse.ArgumentParser();p.add_argument("--first",type=int,default=2022);p.add_argument("--last",type=int,default=2026);p.add_argument("--local");p.add_argument("--out",type=Path,required=True)
    a=p.parse_args();years={}
    for year in range(a.first,a.last+1):
        years[year]=prepare(get_year(year,a.local));print(year,len(years[year]),flush=True)
        if len(years[year])<1000:raise ValueError(f"Insufficient complete regular-season games for {year}")
    rows,coverage=replay(years)
    out={"source":NOTICE,"method":"Date-batched prior player/team OPS and opponent scoring ratings; fixed full and half lineup_delta; actual batting orders are retrospective proxies, not timestamped pregame confirmations. 2025/2026 separate chronological comparisons. Score-only baseline (not exact production pitching/park/weather model). No live promotion.","coverage":coverage,"seasons":summarize(rows)}
    a.out.parent.mkdir(parents=True,exist_ok=True);a.out.write_text(json.dumps(out,indent=2)+"\n")

if __name__=="__main__":main()
