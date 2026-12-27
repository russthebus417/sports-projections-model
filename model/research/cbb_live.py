"""Tests models/college_hoops.py exactly as it runs live, fits its weights on seasons to 2024-25, and stores last season's ratings.
python -m research.cbb_live"""
import json, time, gzip, base64
from pathlib import Path
import numpy as np, pandas as pd
import college_rosters as B
from models import college_rating as C, college_hoops as K
D=Path("research/data");T0=time.time()
def say(*a): print("PROP",*a,flush=True)
rm=lambda e:round(float(np.sqrt(np.mean(np.square(e)))),3)
def main():
    old=pd.read_csv(D/"cbb_walk.csv.gz",dtype={"gid":str,"h":str,"a":str},low_memory=False);old=old.set_index("gid");coef=B.state()["coef"];prior=base=None;rows=[];last=None
    for y in range(2021,2028):
        g=K.enrich(C.tidy("ncaab",C.read("ncaab",y)),K.read_team_box(y));b=pd.read_csv(D/f"cbb_players_{y}.csv.gz",dtype={"gid":str,"p":str,"t":str});b["day"]=b.gid.map(dict(zip(g.gid,g.day)));b=b.dropna(subset=["day"])
        if y>2021:
            hist=[]
            for i,(day,k) in enumerate(g.groupby("day")):
                st=B.start(B.shares(b[b.day<day],last),base,coef) if i else None;r=K.HoopsRating(g,day,prior,st)
                ol=k.gid.map(old.a_out_last).fillna(0)-k.gid.map(old.h_out_last).fillna(0)
                if i in(20,60,100):
                    so=K.sat_out(b,day);mine=[sum(v for _,_,v in so.get(a,[]))-sum(v for _,_,v in so.get(h,[])) for h,a in zip(k.h,k.a)];say("absent parity",y,day,"max gap",round(float(np.max(np.abs(np.array(mine)-ol.values))),2),"corr",round(float(np.corrcoef(mine,ol)[0,1]),3))
                r.level=sum(x[0] for x in hist[-10:])/(sum(x[1] for x in hist[-10:])+100);miss=0
                for x,o in zip(k.itertuples(),ol):
                    m,t=r.features(x.h,x.a,x.neutral);m[-1]=o;miss+=x.hs+x.as_-t[0];rows.append((x.gid,y,x.hs-x.as_,x.hs+x.as_,*m,*t))
                hist.append((miss,len(k)))
        end=(pd.Timestamp(g.day.max())+pd.Timedelta(days=1)).strftime("%Y-%m-%d")
        if y<2027:
            e=C.CollegeRating("ncaab",g,end,base);base=e.state();last=B.players(b,e.m);prior={**K.HoopsRating(g,end,prior).state(),"season":y}
        say(y,"done",round(time.time()-T0))
    c=["gid","season","y","tot",*["m_"+x for x in K.M_COLS],*["t_"+x for x in K.T_COLS]];d=pd.DataFrame(rows,columns=c);d=d.join(old[["own","live","live_t"]],on="gid");d=d[d.own.astype(str).eq("True")]
    MX,TX=c[4:4+len(K.M_COLS)],c[4+len(K.M_COLS):];dev=d.season<=2025
    for name,X,y,l,live in(("margin",MX,"y",20.,"live"),("total",TX,"tot",.1,"live_t")):
        f=lambda q:np.linalg.solve(q[X].values.T@q[X].values+np.eye(len(X))*l,q[X].values.T@q[y].values);w=f(d[dev]);out={}
        for s,q in d.groupby("season"): b=w if s>2025 else f(d[dev&(d.season!=s)]);out[int(s)]=(rm(q[y]-q[live]),rm(q[y]-q[X].values@b),round(float((q[X].values@b-q[y]).mean()),2))
        q=d[~dev];say(name,"season:(before, new, bias)",json.dumps(out),"unseen",rm(q[y]-q[live]),"->",rm(q[y]-q[X].values@w));say("WEIGHTS",name,json.dumps([round(float(v),4) for v in w]))
    s=base64.b64encode(gzip.compress(json.dumps(prior,separators=(",",":")).encode(),9)).decode()
    for i in range(0,len(s),1000): say("STATE",f"{i//1000:03d}",s[i:i+1000])
if __name__=="__main__": main()
