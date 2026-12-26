"""Does "one book pays more than the others say is fair" hold for college? Same rule as price_watch.find, on the last pregame quotes."""
import json, sys, numpy as np, pandas as pd
import price_watch as P, dashboard as D
from datetime import datetime, timezone
from data import multibook_free as M
from models import college_rating as C
from research import college_study as S
CUT={"ncaaf":["2024","2025","2026"],"ncaab":["2025","2026","2027"]}
now=datetime(2000,1,1,tzinfo=timezone.utc)
def games(sport):
    if sport=="ncaaf": urls=[f"{M.BASE}/ncaaf?bookIds={M.REQUEST_IDS}&period=game&season={y}&seasonType={t}&week={k}&division=FBS" for y in(2024,2025,2026) for t,W in(("reg",range(0,17)),("post",range(1,4))) for k in W]
    else: urls=[f"{M.BASE}/ncaab?bookIds={M.REQUEST_IDS}&period=game&division=D1&date={d:%Y%m%d}" for d in list(pd.date_range("2025-01-05","2025-04-08"))+list(pd.date_range("2025-11-03","2026-04-07"))+list(pd.date_range("2026-11-02","2026-12-24"))]
    from concurrent.futures import ThreadPoolExecutor
    out={}
    def one(u):
        j=S.get(u); return M.parse_games({**j,"_captured_utc":"2026-01-01T00:00:00+00:00"},sport=sport) if j else []
    with ThreadPoolExecutor(6) as p:
        for r in p.map(one,urls):
            for g in r: out[g["id"]]=g
    return list(out.values())
def main():
    for sport,years in(("ncaaf",(2024,2025,2026)),("ncaab",(2025,2026,2027))):
        g=pd.concat([C.tidy(sport,pd.read_csv(C.FILES[sport].format(season=y),low_memory=False)) for y in years])
        by={}
        for r in g.itertuples():
            for n in(r.hn,r.an): by.setdefault(S.nm(n),[]).append(r)
        L=[x for x in games(sport) if x["lines"]];bets=[];hit=0
        for x in L:
            c=[r for n in(x["home_team"],x["away_team"]) for r in by.get(S.nm(n),[]) if abs((r.start-pd.Timestamp(x["commence_time"])).total_seconds())<14*3600]
            if not c: continue
            r=c[0];hh,aa=S.nm(x["home_team"]),S.nm(x["away_team"])
            if hh==S.nm(r.an) or aa==S.nm(r.hn): continue      # sides swapped
            hit+=1;mk=[{"market":m,"side_labels":{"a":"a","b":"b"},"books":D._book_quotes(x["lines"],m,"h",now,1e9)} for m in("moneyline","spread","total")]
            for f in P.find({"markets":mk}):
                res=P.grade(f,{"result":{"home_score":r.hs,"away_score":r.as_}})
                bets.append(dict(season=r.season,market=f["market"],ev=f["ev"],others=f["others"],u=P.dec(f["price"])-1 if res=="W" else 0 if res=="P" else -1,book=f["book"],day=r.day))
        b=pd.DataFrame(bets);print("PROP",sport,"games with lines",len(L),"matched",hit,"flags",len(b),"per game",round(len(b)/max(hit,1),2),flush=True)
        def show(t,d):
            if len(d)>=25: print("PROP",sport,t,"n",len(d),"roi",round(float(d.u.mean()),4),"ci",S.ci(d.u.values),flush=True)
        show("all",b)
        for k in("season","market","others","book"):
            for v,d in b.groupby(k): show(f"{k}={v}",d)
        for a,z in((.01,.02),(.02,.03),(.03,.05)): show(f"ev {a}-{z}",b[(b.ev>=a)&(b.ev<z)])
if __name__=="__main__": main()
