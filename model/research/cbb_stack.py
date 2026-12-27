"""College basketball, part 2: put the pieces from cbb_rating together, then see how the result does against the sportsbooks' lines.
Weights are fitted on seasons to 2024-25 only (each season predicted from the others while choosing); 2025-26 and 2026-27 are unseen."""
import json, sys
from pathlib import Path
import numpy as np, pandas as pd
from data import multibook_free as M
from research import college_study as S
D=Path("research/data")
def say(*a): print("PROP",*a,flush=True)
rm=lambda e:round(float(np.sqrt(np.mean(np.square(e)))),3)
def fit(X,y,l=0.): return np.linalg.solve(X.T@X+np.eye(X.shape[1])*l,X.T@y)
def main():
    g=pd.read_csv(D/"cbb_walk.csv.gz",dtype={"gid":str,"h":str,"a":str},low_memory=False);g["start"]=pd.to_datetime(g.start,utc=True,format="ISO8601");g["y"]=g.hs-g.as_;g["tot"]=g.hs+g.as_
    off=[c[:-2] for c in g if c.startswith("offdef luck 0.3") and c.endswith("|m")][0];A,B="live luck 0.3/0.3",off
    # rest: days since each side's last game
    long=pd.concat([g[["gid","season","day",s]].rename(columns={s:"t"}).assign(s=s) for s in"ha"]);long["d"]=pd.to_datetime(long.day);long=long.sort_values("d");long["rest"]=long.groupby(["season","t"]).d.diff().dt.days.clip(upper=8).fillna(8)
    for s in"ha": g=g.merge(long[long.s==s][["gid","rest"]].rename(columns={"rest":s+"r"}),on="gid",how="left")
    g["b2b"]=((g.ar<=1).astype(float)-(g.hr<=1));g["restd"]=(g.hr.clip(upper=5)-g.ar.clip(upper=5))
    # home court by team, from that team's earlier home and road misses (all seasons so far), pulled hard toward average
    e=(g.y-g[A+"|m"]).where(~g.neutral);g["i"]=range(len(g));H={}
    day=g.day.values;hh,aa,ev=g.h.values,g.a.values,e.values;out=np.zeros(len(g));pend=[]
    for i in np.argsort(g.start.values,kind="stable"):
        while pend and day[pend[0]]<day[i]:
            j=pend.pop(0)
            if not np.isnan(ev[j]):
                for t,q in((hh[j],1),(aa[j],-1)): x=H.setdefault(t,[0.,0.,0.,0.]);k=0 if q==1 else 2;x[k]+=ev[j]*q;x[k+1]+=1
        if not g.neutral.values[i]:
            x=H.get(hh[i],[0,0,0,0]);hm,rd=x[0]/(x[1]+40),x[2]/(x[3]+40);out[i]=(hm-rd)/2
        pend.append(i)
    g["hca"]=out
    g["conf"]=0.;c=g.groupby(["season","h","a"]).size()   # late-season games are nearly all conference games
    md=g.day.str[5:7].astype(int);g["early"]=md.isin([11,12]).astype(float);g["home"]=(~g.neutral).astype(float)
    g["ol"]=g.a_out_last.fillna(0)-g.h_out_last.fillna(0);g["ob"]=g.a_out_both.fillna(0)-g.h_out_both.fillna(0);g["on"]=g.a_out_now.fillna(0)-g.h_out_now.fillna(0)
    own=g.own.astype(str).eq("True")&(g.season>=2022);dev=own&(g.season<=2025)
    g["c1"]=g[A+"|m"];g["c2"]=g[B+"|m"];g["c1e"]=g.c1*g.early;g["he"]=g.home*g.early;g["big"]=np.sign(g.c1)*(g.c1.abs()-15).clip(lower=0)
    sets={"live":None,"luck":["c1"],"+offdef":["c1","c2"],"+home/early":["c1","c2","home","he","c1e"],"+blowouts":["c1","c2","home","he","c1e","big"],"+rest":["c1","c2","home","he","c1e","big","b2b","restd"],"+team home":["c1","c2","home","he","c1e","big","b2b","restd","hca"],
          "+absent last game":["c1","c2","home","he","c1e","big","b2b","restd","hca","ol"],"+absent known today":["c1","c2","home","he","c1e","big","b2b","restd","hca","ol","on"]}
    P={}
    for n,cs in sets.items():
        if cs is None: p=g["live"].copy()
        else:
            p=pd.Series(np.nan,index=g.index)
            for s in range(2022,2028):
                tr=dev&(g.season!=s);b=fit(g.loc[tr,cs].values,g.loc[tr,"y"].values,20.);k=g.season==s;p[k]=g.loc[k,cs].values@b
        P[n]=p;d=g[own];r={int(s):rm(x.y-p[x.index]) for s,x in d.groupby("season")};r["to2025"]=rm((g.y-p)[dev]);r["after"]=rm((g.y-p)[own&~dev]);say(f"margin {n:22s}",json.dumps(r),{} if cs is None else dict(zip(cs,np.round(b,3))))
    T={"live":g.live_t};ts={"luck":["t1"],"+offdef":["t1","t2"],"+early":["t1","t2","early"],"+mismatch":["t1","t2","early","mis"],"+b2b":["t1","t2","early","mis","tb"],"+recent level":["t1","t2","early","mis","tb","lvl"]}
    g["t1"]=g[A+"|t"];g["t2"]=g[B+"|t"];g["mis"]=(g.c1.abs()-12).clip(lower=0);g["tb"]=(g.hr<=1).astype(float)+(g.ar<=1);g["one"]=1.
    dl=(g.tot-g.t1).groupby([g.season,g.day]).agg(["sum","count"]).reset_index();dl["s"]=dl.groupby("season")["sum"].transform(lambda x:x.shift().rolling(10,min_periods=1).sum()).fillna(0);dl["c"]=dl.groupby("season")["count"].transform(lambda x:x.shift().rolling(10,min_periods=1).sum()).fillna(0);dl["lvl"]=dl.s/(dl.c+100);g=g.merge(dl[["season","day","lvl"]],on=["season","day"],how="left")
    say("total live",json.dumps({**{int(s):rm(x.tot-x.live_t) for s,x in g[own].groupby("season")},"to2025":rm((g.tot-g.live_t)[dev]),"after":rm((g.tot-g.live_t)[own&~dev])}))
    for n,cs in ts.items():
        cs=cs+["one"];p=pd.Series(np.nan,index=g.index)
        for s in range(2022,2028): tr=dev&(g.season!=s);b=fit(g.loc[tr,cs].values,g.loc[tr,"tot"].values,.1);k=g.season==s;p[k]=g.loc[k,cs].values@b
        T[n]=p;r={int(s):rm(x.tot-p[x.index]) for s,x in g[own].groupby("season")};r["to2025"]=rm((g.tot-p)[dev]);r["after"]=rm((g.tot-p)[own&~dev]);say(f"total {n:14s}",json.dumps(r),dict(zip(cs,np.round(b,3))))
    # sportsbooks' lines
    f=D/"cbb_lines.csv.gz"
    if f.exists(): L=pd.read_csv(f);L["start"]=pd.to_datetime(L.start,utc=True,format="ISO8601")
    else:
        L=S.lines("ncaab",[f"{M.BASE}/ncaab?bookIds={M.REQUEST_IDS}&period=game&division=D1&date={d:%Y%m%d}" for d in list(pd.date_range("2025-01-05","2025-04-08"))+list(pd.date_range("2025-11-03","2026-04-07"))+list(pd.date_range("2026-11-02","2026-12-26"))]);L.to_csv(f,index=False)
    for n in("live","+rest","+team home","+absent last game","+absent known today"): g["M"+n]=P[n].values
    for n in T: g["T"+n]=T[n].values
    g["hk"],g["ak"]=g.hn.map(S.nm),g.an.map(S.nm);j=g[own.values].merge(L,on=["hk","ak"],suffixes=("","_l"));j=j[(j.start-j.start_l).abs()<pd.Timedelta(hours=20)].drop_duplicates("gid").copy();j["cm"],j["om"]=-j.cs,-j.os;say("with lines",j.groupby("season").size().to_dict())
    for s,d in j.groupby("season"):
        for n in("live","+rest","+team home","+absent last game","+absent known today"): S.rep(f"{s} margin [{n}]",d,"M"+n,"om","cm","y")
        for n in("live","+offdef","+mismatch","+recent level"): S.rep(f"{s} total [{n}]",d,"T"+n,"ot","ct","tot")
    g.to_csv(D/"cbb_stack.csv.gz",index=False);j.to_csv(D/"cbb_lined.csv.gz",index=False)
if __name__=="__main__": main()
