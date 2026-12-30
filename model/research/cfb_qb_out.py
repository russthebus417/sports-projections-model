import sys; sys.path[:0]=["/home/claude/sports-projections-model/model"]
import numpy as np, pandas as pd
from collections import defaultdict
from college_player_context import clean_box
d=pd.read_pickle("/tmp/cfp/base.pkl"); d=d[d.own].sort_values("start"); fr=[]
for y in range(2015,2027): x=clean_box(pd.read_csv(f"/tmp/cfp/pb_{y}.csv",low_memory=False)); x=x[x.att>0]; fr.append(x[["gid","team","player","att","pass_yds","pass_td","pass_int","rush_yds"]].assign(y=y))
b=pd.concat(fr); b["v"]=b.pass_yds+20*b.pass_td-45*b.pass_int; box={k:list(zip(v.player,v.att,v.v)) for k,v in b.groupby(["gid","team"])}
S=defaultdict(list); car=defaultdict(lambda:[0.,0.]); rows=[]; season=None
for r in d.itertuples():
    if r.season!=season: S=defaultdict(list); season=r.season
    for t,sg in((r.h,1),(r.a,-1)):
        G=S[t][-5:]; now=box.get((r.gid,t))
        if len(G)>=3 and now:
            A=defaultdict(float); V=defaultdict(float)
            for i,x in enumerate(reversed(G)):
                for p,a,v in x: A[p]+=a*.85**i; V[p]+=v*.85**i
            tot=sum(A.values()); lead=max(A,key=A.get); st=max(now,key=lambda z:z[1])[0]
            if tot>=60 and A[lead]/tot>=.55:
                rate=lambda p,k=60:(V[p]+6.5*k)/(A[p]+k); mix=sum(rate(p)*A[p] for p in A)/tot; c=car[st]; crate=(c[1]+6.5*100)/(c[0]+100); lc=car[lead]; lrate=(lc[1]+6.5*100)/(lc[0]+100)
                rows.append(dict(season=r.season,sg=sg,out=lead not in{p for p,_,_ in now},same=st==lead,share=A[lead]/tot,batt=A.get(st,0.),catt=c[0],dr=rate(st)-mix,dc=crate-lrate,lead=lrate,res=sg*(r.ym-r.full),line=sg*(r.cm-r.full) if r.cm==r.cm else np.nan))
    for t in(r.h,r.a):
        x=box.get((r.gid,t))
        if x:
            S[t].append(x)
            for p,a,v in x: car[p][0]+=a; car[p][1]+=v
z=pd.DataFrame(rows); o=z[z.out]; print(len(z),len(o),"avg result",o.res.mean().round(2),"line",o.line.mean().round(2),"all",z[~z.out].res.mean().round(2))
for n,m in(("backup threw <15 lately",o.batt<15),("15-40",o.batt.between(15,40)),(">40",o.batt>40),("career<30",o.catt<30),("career 30-150",o.catt.between(30,150)),("career>150",o.catt>150)): q=o[m]; print(n,len(q),"result",q.res.mean().round(2),"+-",(q.res.std()/len(q)**.5).round(2),"line",q.line.mean().round(2))
def ols(X,y): X=np.c_[np.ones(len(X)),X]; w=np.linalg.lstsq(X,y,rcond=None)[0]; e=y-X@w; return w.round(3),(w/np.sqrt(np.diag(np.linalg.inv(X.T@X))*e.var())).round(1)
q=o.dropna(subset=["line"])
q=q.assign(ev=q.batt/(q.batt+40),cv=q.catt/(q.catt+100))
for c in(["dr"],["dc"],["ev"],["cv"],["dc","ev"],["dc","cv","lead"],["dr","ev"]): print(c,"line",*ols(q[c].values,q.line.values),"result",*ols(q[c].values,q.res.values))
q.to_pickle("/tmp/cfp/qbout.pkl")
