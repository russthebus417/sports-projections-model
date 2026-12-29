"""Do missing starters matter in college football, linemen included? Sets STARTS in college_outs.py.

ESPN game rosters only flag starters from October 2025 (621 usable games), too few to fit on one part and judge on another, so college_outs.py uses about half of
these estimates. "Out" here means a man who started half or more of the last six games did not start tonight, which is hindsight.
Result, points per lost regular (+- one standard error): margin linemen 0.4 +- 0.7, defenders 0.7 +- 0.4, skill 0.7 +- 0.6; total linemen -1.7 +- 0.7, defenders +0.7 +- 0.4."""
import pandas as pd, numpy as np, warnings; warnings.filterwarnings('ignore')
from collections import defaultdict
from models import college_rating as C
g=pd.concat([C.tidy('ncaaf',pd.read_csv(C.FILES['ncaaf'].format(season=y),low_memory=False)) for y in range(2019,2027)]); w,_=C.walk('ncaaf',g); w=w[(w.season>=2025)&w.own].copy()
R='https://github.com/sportsdataverse/sportsdataverse-data/releases/download/espn_cfb_game_rosters/game_rosters_{}.csv'
d=pd.concat(pd.read_csv(R.format(y),low_memory=False) for y in (2025,2026)); d['pos']=d.position_href.astype(str).str.extract(r'positions/(\d+)')[0]; d=d[(d.season>=2025)&(d.starter==True)]; d['gid']=d.game_id.astype(str); d['t']=d.team_id.astype(int).astype(str); d['p']=d.athlete_id.astype(int)
U={'45':'OL','46':'OL','73':'OL','4':'OL','47':'OL','12':'OL','30':'LB','35':'DB','29':'DB','36':'DB','37':'DL','31':'DL','32':'DL','264':'DL','1':'SK','7':'SK','9':'SK','10':'SK','8':'QB'}; d['u']=d.pos.map(U)
st={k:dict(zip(v.p,v.u)) for k,v in d.groupby(['gid','t']) if 20<=len(v)<=24}
day=dict(zip(g.gid,g.day)); L=defaultdict(list)
for (i,t) in st:
    if i in day: L[t].append((day[i],i))
F={}
for t,x in L.items():
    x.sort()
    for n,(dd,i) in enumerate(x):
        past=[q for q in x[:n] if q[0][:4]==dd[:4] or (dd[5:7]=='01')][-6:]
        if len(past)<3: continue
        wt=[.85**(len(past)-1-k) for k in range(len(past))]; tot=sum(wt); sh=defaultdict(float); u={}
        for q,k in zip(past,wt):
            for p,z in st[(q[1],t)].items(): sh[p]+=k/tot; u[p]=z
        now=st[(i,t)]; f=defaultdict(float)
        for p,v in sh.items():
            if v>=.5 and p not in now: f[u[p]]+=v
        F[(i,t)]=f
for c in ('OL','DL','LB','DB','SK','QB'):
    h=[F[(i,t)][c] if (i,t) in F else np.nan for i,t in zip(w.gid,w.h)]; a=[F[(i,t)][c] if (i,t) in F else np.nan for i,t in zip(w.gid,w.a)]; w[c]=np.array(a)-np.array(h); w['s'+c]=np.array(a)+np.array(h)
w=w.dropna(subset=['OL']); w['e']=w.hs-w.as_-w.pm; w['et']=w.hs+w.as_-w.pt; w['D']=w.DL+w.LB+w.DB; w['sD']=w.sDL+w.sLB+w.sDB
def fit(X,y): X1=np.c_[np.ones(len(X)),X]; A=np.linalg.pinv(X1.T@X1); b=A@X1.T@y; e=y-X1@b; return b,np.sqrt(np.diag(A)*(e@e)/(len(y)-X1.shape[1]))
print('games',len(w),w.season.value_counts().to_dict(),'avg out a side',{c:round(w['s'+c].mean()/2,2) for c in ('OL','DL','LB','DB','SK','QB')})
for y,p in (('e',''),('et','s')):
    for X in (['OL'],['OL','QB','SK'],['OL','DL','LB','DB','SK','QB'],['OL','D','SK','QB']):
        b,s=fit(w[[p+c for c in X]].values,w[y].values); print(y,{c:f'{x:+.2f}±{z:.2f}' for c,x,z in zip(X,b[1:],s[1:])})
