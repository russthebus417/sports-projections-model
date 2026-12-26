"""How close college ratings come to the betting line, and whether early gaps pay. Seasons after 2024 were not used to pick settings."""
import json, time, re, sys
from concurrent.futures import ThreadPoolExecutor
import numpy as np, pandas as pd, requests
import config
from data import multibook_free as M
from models import college_rating as C
nm=lambda s: re.sub(r"[^a-z0-9]","",(s or "").lower())
def get(u):
    for i in range(3):
        try:
            r=requests.get(u,headers={"User-Agent":config.USER_AGENT},timeout=40)
            if r.status_code==200: return r.json()
        except Exception: pass
        time.sleep(1+i)
    return {}
def lines(sport,urls):
    out=[]
    def one(u):
        j=get(u);rows=[]
        for g in M.parse_games({**j,"_captured_utc":"2026-01-01T00:00:00+00:00"},sport=sport) if j else []:
            L=g["lines"];f=lambda k:[getattr(l,k) for l in L if getattr(l,k) is not None]
            md=lambda k: float(np.median(f(k))) if f(k) else np.nan
            rows.append(dict(id=g["id"],start=g["commence_time"],hk=nm(g["home_team"]),ak=nm(g["away_team"]),cs=md("spread_home"),ct=md("total"),os=md("open_spread_home"),ot=md("open_total")))
        return rows
    with ThreadPoolExecutor(6) as p:
        for r in p.map(one,urls): out+=r
    return pd.DataFrame(out).drop_duplicates("id") if out else pd.DataFrame()
rng=np.random.default_rng(1)
def ci(x): b=x[rng.integers(0,len(x),(1500,len(x)))].mean(1);return [round(float(v),3) for v in np.percentile(b,[5,95])]
def rep(tag,d,p,op,cl,y):
    d=d.dropna(subset=[op,cl]);e=lambda v:round(float(np.sqrt(np.mean((d[y]-v)**2))),2)
    if len(d)<50: print("PROP",tag,"n",len(d));return
    gap=d[p]-d[op];mv=d[cl]-d[op];x=np.c_[np.ones(len(d)),d[p]-d[cl]];b=np.linalg.lstsq(x,d[y]-d[cl],rcond=None)[0][1];b0=np.linalg.lstsq(np.c_[np.ones(len(d)),gap],d[y]-d[op],rcond=None)[0][1]
    r=dict(n=len(d),rmse=dict(ours=e(d[p]),open=e(d[op]),close=e(d[cl])),bias=round(float((d[p]-d[y]).mean()),2),gap_vs_open=round(float(gap.abs().mean()),2),weight_vs_open=round(float(b0),3),weight_vs_close=round(float(b),3))
    for q in (3,5,7):
        k=gap.abs()>=q;s=np.sign(gap[k]);res=np.sign((d[y][k]-d[op][k])*s);roi=np.where(res>0,100/110,np.where(res<0,-1,0));m=(mv[k]*s)
        rc=np.sign((d[y][k]-d[cl][k])*np.sign(d[p][k]-d[cl][k]))
        if k.sum()>30: r[f"gap{q}"]=dict(n=int(k.sum()),toward=round(float((m>0).sum()/max((m!=0).sum(),1)),3),gain=round(float(m.mean()),2),win=round(float((res>0).sum()/max((res!=0).sum(),1)),3),roi=round(float(roi.mean()),3),ci=ci(roi))
    print("PROP",tag,json.dumps(r),flush=True)
def main():
    for sport,years in(("ncaaf",range(2019,2027)),("ncaab",range(2021,2028))):
        g=pd.concat([C.tidy(sport,pd.read_csv(C.FILES[sport].format(season=y),low_memory=False)) for y in years]);w,st=C.walk(sport,g)
        w["y"]=w.hs-w.as_;w["tot"]=w.hs+w.as_
        for s,d in w[w.own].groupby("season"): print("PROP",sport,s,"n",len(d),"margin rmse",round(float(np.sqrt(np.mean((d.y-d.pm)**2))),2),"bias",round(float((d.pm-d.y).mean()),2),"total rmse",round(float(np.sqrt(np.mean((d.tot-d.pt)**2))),2),"bias",round(float((d.pt-d.tot).mean()),2),flush=True)
        if sport=="ncaaf": urls=[f"{M.BASE}/ncaaf?bookIds={M.REQUEST_IDS}&period=game&season={y}&seasonType={t}&week={k}&division=FBS" for y in(2023,2024,2025,2026) for t,W in(("reg",range(0,17)),("post",range(1,4))) for k in W]
        else: urls=[f"{M.BASE}/ncaab?bookIds={M.REQUEST_IDS}&period=game&division=D1&date={d:%Y%m%d}" for d in list(pd.date_range("2025-01-05","2025-04-08"))+list(pd.date_range("2025-11-03","2026-04-07"))+list(pd.date_range("2026-11-02","2026-12-24"))]
        L=lines(sport,urls);print("PROP",sport,"line rows",len(L),L.groupby(L.start.dt.year).agg({"cs":"count","os":"count","id":"count"}).to_dict() if len(L) else "")
        if not len(L): continue
        w["hk"],w["ak"]=w.hn.map(nm),w.an.map(nm);j=w.merge(L,on=["hk","ak"],how="left",suffixes=("","_l"));j=j[(j.start-j.start_l).abs()<pd.Timedelta(hours=20)].drop_duplicates("gid")
        print("PROP",sport,"matched",len(j),"unmatched lines",L[~L.id.isin(j.id)].query("cs==cs")[["ak","hk"]].head(12).values.tolist())
        j=j[j.own];j["cm"],j["om"]=-j.cs,-j.os
        j.to_csv(f"research/data/college_{sport}.csv",index=False)
        for s,d in j.groupby("season"):
            rep(f"{sport} {s} margin",d,"pm","om","cm","y");rep(f"{sport} {s} total",d,"pt","ot","ct","tot")

if __name__=='__main__': main()
