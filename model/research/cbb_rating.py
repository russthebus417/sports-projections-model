"""College basketball: what does a rating built from more than final scores add? Settings are picked on seasons to 2024-25; 2025-26 and 2026-27 are only reported.
Pieces: shooting luck (3s and free throws pulled toward normal), offence/defence per possession with pace, home court by team, rest, and absent players."""
import io, json, time
from pathlib import Path
import numpy as np, pandas as pd
import college_rosters as B
from data import http
from models import college_rating as C
from research import college_study as S

TEAM="https://github.com/sportsdataverse/sportsdataverse-data/releases/download/espn_mens_college_basketball_team_boxscores/team_box_{season}.csv"
D=Path("research/data"); YEARS=range(2021,2028); T0=time.time()
def say(*a): print("PROP",*a,flush=True)
def team_box(y):
    f=D/f"cbb_team_{y}.csv"
    if y<2027 and f.exists(): return pd.read_csv(f,dtype={"gid":str,"t":str})
    d=pd.read_csv(io.BytesIO(http.get(TEAM.format(season=y),as_json=False,timeout=120)),low_memory=False)
    if y==2027: say("columns",list(d.columns)[:60])
    n=lambda c:pd.to_numeric(d[c],errors="coerce") if c in d else np.nan
    o=pd.DataFrame({"gid":d.game_id.astype(int).astype(str),"t":d.team_id.astype(int).astype(str),"fga":n("field_goals_attempted"),"fgm":n("field_goals_made"),"m3":n("three_point_field_goals_made"),"a3":n("three_point_field_goals_attempted"),
        "ftm":n("free_throws_made"),"fta":n("free_throws_attempted"),"orb":n("offensive_rebounds"),"tov":n("total_turnovers").fillna(n("turnovers")) if "total_turnovers" in d else n("turnovers")})
    o.to_csv(f,index=False); return o
def games():
    out=[]
    for y in YEARS:
        g=C.tidy("ncaab",C.read("ncaab",y)); b=team_box(y).drop_duplicates(["gid","t"])
        for s in "ha": g=g.merge(b.rename(columns={c:f"{s}_{c}" for c in b.columns if c!="gid"}).rename(columns={f"{s}_t":s}),on=["gid",s],how="left")
        out.append(g)
    g=pd.concat(out,ignore_index=True)
    ph,pa=[g[f"{s}_fga"]-g[f"{s}_orb"]+g[f"{s}_tov"]+.44*g[f"{s}_fta"] for s in "ha"]; g["pos"]=((ph+pa)/2).where(lambda x:x.between(45,110))
    say("games",g.groupby("season").agg(n=("gid","size"),box=("pos","count"),pos=("pos","mean")).round(1).to_dict("index")); return g
def luck(g,k3,kf,kd):
    """Scores with 3-point and free-throw makes moved part of the way to what those shooters usually make (earlier games only)."""
    hs,as_=g.hs.astype(float).copy(),g.as_.astype(float).copy()
    if not (k3 or kf): return hs,as_
    for s,x in(("h",hs),("a",as_)):
        for m,a,pr,n0,k,v in(("m3","a3",.34,250.,k3,3),("ftm","fta",.71,120.,kf,1)):
            mk,at=g[f"{s}_{m}"],g[f"{s}_{a}"]; x-=(k*v*(mk-at*RATE[(s,m)])).fillna(0)
    return hs,as_
RATE={}
def rates(g):
    long=pd.concat([g[["season","day","gid",s]].rename(columns={s:"t"}).assign(s=s,**{c:g[f"{s}_{c}"].fillna(0) for c in("m3","a3","ftm","fta")}) for s in "ha"]).sort_values(["day","gid"])
    for m,a,pr,n0 in(("m3","a3",.34,250.),("ftm","fta",.71,120.)):
        c=long.groupby(["season","t"])[[m,a]].cumsum()-long[[m,a]]; long["r"]=(c[m]+pr*n0)/(c[a]+n0)
        for s in "ha": RATE[(s,m)]=long[long.s==s]["r"].sort_index()
def solve_od(h,a,yh,ya,w,home,O0,D0,lam,n):
    """yh = O_h - D_a + home/2, ya = O_a - D_h - home/2 (points per 100 above average)."""
    rh=yh-(O0[h]-D0[a])-home/2; ra=ya-(O0[a]-D0[h])+home/2
    M=np.zeros((2*n,2*n)); b=np.zeros(2*n)
    for o,d,r in((h,a+n,rh),(a,h+n,ra)):
        np.add.at(M,(o,o),w);np.add.at(M,(d,d),w);np.add.at(M,(o,d),-w);np.add.at(M,(d,o),-w);b+=np.bincount(o,w*r,2*n)-np.bincount(d,w*r,2*n)
    x=np.linalg.solve(M+np.eye(2*n)*lam,b); return O0+x[:n],D0+x[n:]
def walk_od(g,starts,hs,as_,half=110.,lam=3.,carry=.85,home=3.4,clip=40.,plam=4.,pcarry=.6,few=10):
    """Offence, defence and pace, solved each day. starts[(season,day)] = roster-based margin ratings."""
    out=[];prior=None
    for season,k in g.groupby("season"):
        n=pd.concat([k.h,k.a]).value_counts(); K=set(n.index[n>=few]); names=sorted(K)+["0"]; ix={t:i for i,t in enumerate(names)}; N=len(names)
        # who counts as a listed team is decided from earlier games (or last season's list), as in the live model
        h=k.h.map(ix).fillna(N-1).astype(int).values;a=k.a.map(ix).fillna(N-1).astype(int).values
        pos=k.pos.values;Y=pos.copy();mu_e,mu_p=(prior["mu"] if prior else (102.,69.))
        H,A=hs[k.index].values,as_[k.index].values;raw=H-A;sh=(np.clip(raw,-clip,clip)-raw)/2;H,A=H+sh,A-sh
        day=k.day.values;dn=pd.to_datetime(k.day).values.astype("datetime64[D]").astype(int)
        P=lambda key,c,low:np.array([prior[key].get(t,low)*c if prior else 0. for t in names])
        lo=prior["O"].get("0",-8.)*.6 if prior else -8.;ld=prior["D"].get("0",-8.)*.6 if prior else -8.
        O0,D0,P0=P("O",carry,lo),P("D",carry,ld),P("P",pcarry,0.)
        for d in list(dict.fromkeys(day))+[None]:
            use=(np.ones(len(k),bool) if d is None else day<d)&~((h==N-1)&(a==N-1)); t=dn.max()+1 if d is None else dn[day==d][0]
            w=.5**((t-dn[use])/half);hu,au=h[use],a[use];p=pos[use];ok=~np.isnan(p)
            mp=(mu_p*60+(w[ok]*p[ok]).sum())/(60+w[ok].sum())
            M=np.zeros((N,N));q=np.zeros(N)
            if ok.any():
                x,y,ww=hu[ok],au[ok],w[ok];r=ww*(p[ok]-mp-P0[x]-P0[y])
                for i,j in((x,x),(y,y),(x,y),(y,x)): np.add.at(M,(i,j),ww)
                q=np.bincount(x,r,N)+np.bincount(y,r,N)
            pace=P0+np.linalg.solve(M+np.eye(N)*plam,q); pf=np.where(ok,p,np.nan_to_num(mp+pace[hu]+pace[au]))
            o0,d0=O0,D0
            st=starts.get((season,d)) if d is not None else starts.get((season,"end"))
            if st:
                sm=np.array([st.get(x,np.nan) for x in names])*100/mp; diff=np.where(np.isnan(sm),0,sm-(O0+D0)); o0,d0=O0+diff/2,D0+diff/2
            eh,ea=H[use]/pf*100,A[use]/pf*100; hm=home*100/mp*(~k.neutral.values[use])
            me=(mu_e*60+(w*(eh+ea)/2).sum())/(60+w.sum())
            O,De=solve_od(hu,au,eh-me,ea-me,w,hm,o0,d0,lam,N) if len(hu) else (o0,d0)
            if d is None: break
            z=day==d;pp=mp+pace[h[z]]+pace[a[z]];nh=home*100/mp*(~k.neutral.values[z])
            sH=(me+O[h[z]]-De[a[z]]+nh/2)*pp/100;sA=(me+O[a[z]]-De[h[z]]-nh/2)*pp/100
            out.append(pd.DataFrame({"pm":sH-sA,"pt":sH+sA,"pp":pp},index=k.index[z]))
        prior={"mu":(me,mp),"O":dict(zip(names,O)),"D":dict(zip(names,De)),"P":dict(zip(names,pace))}
    return pd.concat(out).reindex(g.index)
def walk_base(g,starts,hs,as_,s=None):
    """The live model, optionally on adjusted scores."""
    old=dict(C.SET["ncaab"]);C.SET["ncaab"].update(s or {});gg=g.assign(hs=hs,as_=as_);out=[];prior=None;ends={}
    for season,k in gg.groupby("season"):
        for day,z in k.groupby("day"):
            r=C.CollegeRating("ncaab",k,day,prior,starts.get((season,day)));p=[r.predict(*x) for x in zip(z.h,z.a,z.neutral)]
            out.append(pd.DataFrame(p,columns=["pm","pt"],index=z.index).assign(own=(z.h.isin(r.m)&z.a.isin(r.m)).values))
        r=C.CollegeRating("ncaab",k,"9999-01-01" if False else (pd.Timestamp(k.day.max())+pd.Timedelta(days=1)).strftime("%Y-%m-%d"),prior);prior=r.state();ends[season]=r.m
    C.SET["ncaab"].clear();C.SET["ncaab"].update(old);return pd.concat(out).reindex(g.index),ends
def absent(g,box):
    """Points per game of value missing: usual rotation players who sat the team's last game (known beforehand) and who sat this one (hindsight)."""
    rows=[]
    b=box.sort_values(["day","gid"])
    for (sea,t),x in b.groupby(["season","t"]):
        order=list(dict.fromkeys(x.gid));mins=x.pivot_table(index="gid",columns="p",values="min",aggfunc="sum").reindex(order).fillna(0).values;val=x.pivot_table(index="gid",columns="p",values="v",aggfunc="sum").reindex(order).fillna(0).values
        for i,gid in enumerate(order):
            if i<4: continue
            lo=max(0,i-10);m=mins[lo:i];pl=m>0;c=pl.sum(0);avg=np.where(c>0,m.sum(0)/np.maximum(c,1),0);reg=(c>=3)&(avg>=15)
            sm=mins[:i].sum(0);rel=(val[:i].sum(0)+LG/40*200)/(sm+200)*40-LG;v=(rel+3.)*avg/40     # 3 = how far a bench player sits below average
            wasin=(mins[max(0,i-4):i-1]>0).any(0) if i>1 else pl.any(0)
            rows.append((gid,t,float((v*(reg&(mins[i-1]==0)&wasin)).clip(0).sum()),float((v*(reg&(mins[i]==0)&(m[-3:]>0).any(0))).clip(0).sum()),float((v*(reg&(mins[i]==0)&(mins[i-1]==0)&wasin)).clip(0).sum())))
    return pd.DataFrame(rows,columns=["gid","t","out_last","out_now","out_both"])
rm=lambda e:round(float(np.sqrt(np.mean(np.square(e)))),3)
def main():
    global LG
    g=games();g["y"]=g.hs-g.as_;g["tot"]=g.hs+g.as_;rates(g)
    base0,ends=walk_base(g,{},g.hs,g.as_);say("base done",round(time.time()-T0))
    # roster starts, exactly as live
    coef=B.state()["coef"];starts={};boxes=[]
    for y in YEARS:
        f=D/f"cbb_players_{y}.csv.gz"
        if y<2027 and f.exists(): b=pd.read_csv(f,dtype={"gid":str,"p":str,"t":str})
        else: b=B.read_box(y);b.to_csv(f,index=False)
        k=g[g.season==y];b["day"]=b.gid.map(dict(zip(k.gid,k.day)));b=b.dropna(subset=["day"]);b["season"]=y;boxes.append(b)
        if y>2021:
            pr={"m":{t:v for t,v in ends[y-1].items()}}
            for d in list(dict.fromkeys(k.day))[1:]: starts[(y,d)]=B.start(B.shares(b[b.day<d],last),pr,coef)
            starts[(y,"end")]=B.start(B.shares(b,last),pr,coef)
        last=B.players(b,ends[y])
    box=pd.concat(boxes);LG=box.v.sum()/box["min"].sum()*40;say("rosters done",round(time.time()-T0))
    base,_=walk_base(g,starts,g.hs,g.as_);own=base.own&base0.own&(g.season>=2022)
    def show(tag,p):
        r={}
        for s,d in g[own].groupby("season"): r[int(s)]=(rm(d.y-p.pm[d.index]),rm(d.tot-p.pt[d.index]))
        dv=g[own&(g.season<=2025)];r["to2025"]=(rm(dv.y-p.pm[dv.index]),rm(dv.tot-p.pt[dv.index]));say(f"{tag:34s}",json.dumps(r));return r["to2025"]
    show("live, no rosters",base0);show("live",base);P={"live":base}
    for k3,kf in((.3,.3),(.5,.5),(.7,.7),(.5,0)):
        hs,as_=luck(g,k3,kf,0);P[f"live luck {k3}/{kf}"],_=walk_base(g,starts,hs,as_);show(f"live luck {k3}/{kf}",P[f"live luck {k3}/{kf}"])
    best=None
    for lam in(2.,3.5,6.):
        for carry in(.8,.92):
            t=f"offdef lam{lam} c{carry}";P[t]=walk_od(g,starts,g.hs.astype(float),g.as_.astype(float),lam=lam,carry=carry);e=show(t,P[t])
            if best is None or e[0]<best[0]: best=(e[0],lam,carry)
    lam,carry=best[1:];say("offdef pick",lam,carry,round(time.time()-T0))
    for k3,kf in((.3,.3),(.5,.5),(.7,.7)):
        hs,as_=luck(g,k3,kf,0);t=f"offdef luck {k3}/{kf}";P[t]=walk_od(g,starts,hs,as_,lam=lam,carry=carry);show(t,P[t])
    for half in(60.,200.): t=f"offdef half{half}";P[t]=walk_od(g,starts,*luck(g,.5,.5,0),lam=lam,carry=carry,half=half);show(t,P[t])
    f=pd.DataFrame({"live":base.pm,"live_t":base.pt,"own":own});i=0
    for t,p in P.items(): f[t+"|m"]=p.pm;f[t+"|t"]=p.pt
    ab=absent(g,box)
    for s in "ha": g=g.merge(ab.rename(columns={"t":s,**{c:f"{s}_{c}" for c in("out_last","out_now","out_both")}}),on=["gid",s],how="left")
    for c in("out_last","out_now","out_both"):
        z=g[f"a_{c}"].fillna(0)-g[f"h_{c}"].fillna(0)
        for t,m in(("to2025",g.season<=2025),("after",g.season>2025)):
            k=own.values&m.values&(z!=0).values;r=(g.y-base.pm.values)[k];x=z[k];b=float((x*r).sum()/(x*x).sum());se=float(np.sqrt(((r-b*x)**2).mean()/(x*x).sum()));say("absent",c,t,"n",int(k.sum()),"avg",round(float(x.abs().mean()),2),"points per point",round(b,3),"+/-",round(se,3))
    g=g.drop(columns=[c for c in g if c in f]);pd.concat([g,f.reset_index(drop=True)],axis=1).to_csv(D/"cbb_walk.csv.gz",index=False);say("saved",round(time.time()-T0))
if __name__=="__main__": main()
