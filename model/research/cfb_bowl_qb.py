"""College football: what a missing regular quarterback costs in a bowl. Sets QB_BOWL in college_outs.py.

Needs the data folders of cfb_start.py and base.pkl (every game with our number, the closing line and the result), then:  python model/research/cfb_bowl_qb.py
"Missing" is hindsight: a regular who recorded no stat in the bowl. 236 bowls since 2016, 77 with a regular quarterback missing."""
import sys; sys.path[:0]=["model"]
import numpy as np,pandas as pd,college_outs as O,college_player_context as P
from collections import defaultdict
import warnings; warnings.filterwarnings("ignore")

b=pd.read_pickle('/tmp/cfp/base.pkl'); b=b[b.own&b.cm.notna()]
def ols(X,y):
    X=np.c_[np.ones(len(X)),X]; c,*_=np.linalg.lstsq(X,y,rcond=None); e=y-X@c; se=np.sqrt(np.diag(np.linalg.inv(X.T@X))*(e@e)/(len(y)-X.shape[1])); return c[1:],se[1:]
from models import college_rating as C
car=defaultdict(lambda:[0,0]); R=[]
for y in range(2015,2027):
    p=pd.read_csv(f'/tmp/cfp/pb_{y}.csv',low_memory=False); g=C.tidy('ncaaf',pd.read_csv(f'/tmp/cfb/cfb_schedule_{y}.csv',low_memory=False)); order=dict(zip(g.gid,g.day)); x=P.clean_box(p); x['day']=x.gid.map(order); p['gid']=p.game_id.astype(int).astype(str); p['day']=p.gid.map(order)
    who={k:set(v.athlete_name.astype(str)) for k,v in p.groupby(['gid',p.team_id.astype(int).astype(str)])}; pas=x[x.att>0]
    s=b[(b.season==y)&(b.day>=f'{y}-12-14')]; cut={}
    pre=pas.assign(v=pas.pass_yds+20*pas.pass_td-45*pas.pass_int)
    for day,k in s.groupby('day'):
        use=O.usage(p[p.day<day],order); q=pre[pre.day<day].groupby(['team','player'])[['att','v']].sum()
        for r in k.itertuples():
            f={}; ok=True
            for sd,tm in (('h',r.h),('a',r.a)):
                u=use.get(tm); w=who.get((r.gid,tm))
                if not u or not w or len(w)<15: ok=False;break
                lead=max(u,key=lambda z:z[1]); share=lead[1] if lead[1]>.4 and lead[0] not in w else 0; rel=0
                if share:
                    t=pre[(pre.gid==r.gid)&(pre.team==tm)].sort_values('att'); 
                    old=pre[(pre.team==tm)&(pre.name.astype(str)==lead[0])].player
                    if len(t) and len(old):
                        rec=lambda i:(car[i][0]+(q.att.get((tm,i),0)),car[i][1]+(q.v.get((tm,i),0))); rel=P.backup_relief(rec(t.player.iloc[-1]),rec(old.iloc[0]))
                sk=sum(z[2] for z in sorted(u,key=lambda z:-z[2])[:6] if z[0] not in w); df=sum(z[3] for z in sorted(u,key=lambda z:-z[3])[:12] if z[0] not in w); f[sd]=(share,share*rel,sk,df)
            if ok: R.append((y,r.gid,r.cm-r.full,r.ym-r.full,r.ct-r.full_t if r.ct==r.ct else np.nan,r.yt-r.full_t,*[f['a'][i]-f['h'][i] for i in range(4)],*[f['a'][i]+f['h'][i] for i in (0,2,3)]))
    for i,v in pre.groupby('player')[['att','v']].sum().iterrows(): car[i][0]+=v.att; car[i][1]+=v.v
d=pd.DataFrame(R,columns='y gid line res tline tres qb rel sk df sqb ssk sdf'.split()); d.to_pickle('/tmp/w2/bq.pkl')
d['now']=2.86*d.qb-d.rel+8*d.sk+2*d.df
for nm,q in (('16-21',d[d.y<=2021]),('22-26',d[d.y>2021]),('all',d)):
    print(nm,len(q),'qb-out games',int((q.sqb>0).sum()))
    for t in ('line','res'):
        c,s=ols(q[['qb','rel','sk','df']].values,q[t].values); print('  ',t,[f'{a:.2f}±{b_:.2f}' for a,b_ in zip(c,s)])
    c,s=ols(q.dropna()[['sqb','ssk','sdf']].values,q.dropna().tline.values); print('   total line',[f'{a:.2f}±{b_:.2f}' for a,b_ in zip(c,s)])
rng=np.random.default_rng(0)
n=d[d.y>2021]
for qbm in (2.86,4,5,6,7):
  for skm in (8,10):
    new=qbm*n.qb-n.rel+skm*n.sk+2*n.df; o=[]
    for t in ('line','res'):
        g=((n[t]-n.now)**2-(n[t]-new)**2).values; bs=[g[rng.integers(0,len(g),len(g))].mean() for _ in range(1000)]; o.append(f'{t} rmse {np.sqrt(((n[t]-n.now)**2).mean()):.2f}->{np.sqrt(((n[t]-new)**2).mean()):.2f} gain {g.mean():.2f} ({np.percentile(bs,5):.2f},{np.percentile(bs,95):.2f}) '+str(pd.Series(g,index=n.y).groupby(level=0).mean().round(1).to_dict()))
    print(qbm,skm,*o,sep='\n    ')
