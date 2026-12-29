"""Every college basketball player rated, and what missing ones are worth. Sets SAT, SPARE, LAST, LONG, REPORTED and THIN in models/college_hoops.py.

Player value = box-score points a game above a replacement, from earlier games only, times the share of the season he has played. "auto" uses only how many games in a row
he has already missed, so it needs no injury report. Fitted on 2020-21 to 2023-24 (18,060 games), judged on 2024-25 to 2026-27 (11,760).
Run the parts in order from model/: walk, features (argument: 0, 2 or 4), fit. Expects sportsdataverse player_box_<season>.csv saved as /tmp/cbb/p<season>.csv."""
import sys
PART = {}
PART['walk'] = r'''
import pandas as pd
from models import college_rating as C
g=[]
for y in range(2020,2028):
    try: g.append(C.tidy('ncaab',pd.read_csv(C.FILES['ncaab'].format(season=y),low_memory=False)))
    except Exception as e: print(y,repr(e)[:100])
g=pd.concat(g); w,_=C.walk('ncaab',g); w.to_pickle('/tmp/cbb/w.pkl'); g.to_pickle('/tmp/cbb/g.pkl'); print(len(g),len(w),w.columns.tolist(),w.season.value_counts().to_dict(), w.own.mean())
'''
PART['features'] = r'''
import pandas as pd, numpy as np
from collections import defaultdict
C=['game_id','team_id','athlete_id','athlete_display_name','minutes','field_goals_made','field_goals_attempted','three_point_field_goals_made','free_throws_made','free_throws_attempted','offensive_rebounds','defensive_rebounds','assists','steals','blocks','turnovers','fouls','points']
fr=[]
for y in range(2020,2028):
    d=pd.read_csv(f'/tmp/cbb/p{y}.csv',usecols=C,low_memory=False); fr.append(d)
d=pd.concat(fr).dropna(subset=['game_id','team_id','athlete_id']); d=d.fillna(0)
d['gid']=d.game_id.astype('int64').astype(str); d['t']=pd.to_numeric(d.team_id,errors='coerce').fillna(0).astype(int).astype(str); d['p']=d.athlete_id.astype('int64')
d['gs']=d.points-.75*(d.field_goals_attempted-d.field_goals_made)-.4*(d.free_throws_attempted-d.free_throws_made)+.7*d.offensive_rebounds+.3*d.defensive_rebounds+.7*d.assists+1.2*d.steals+.8*d.blocks-d.turnovers-.4*d.fouls
d['gs_']=d.points+.4*d.field_goals_made-.7*d.field_goals_attempted-.4*(d.free_throws_attempted-d.free_throws_made)+.7*d.offensive_rebounds+.3*d.defensive_rebounds+d.steals+.7*d.assists+.7*d.blocks-.4*d.fouls-d.turnovers
d=d[d.minutes>0].drop_duplicates(['gid','t','p'])
box={k:dict(zip(v.p,zip(v.minutes,v.gs))) for k,v in d.groupby(['gid','t'])}
w=pd.read_pickle('/tmp/cbb/w.pkl').sort_values('start')
LG=d.gs.sum()/d.minutes.sum(); print('LG',LG*40)
RATE=LG; import sys; SPARE=float(sys.argv[1])     # game score a minute: average, replacement
prior={}; hist=defaultdict(dict); order=defaultdict(list); season=None; F={}; auto=[]
print('avg gs/min',d.gs.sum()/d.minutes.sum(),'games with box',len(box))
for day,q in w.groupby('day',sort=True):
    s=q.season.iloc[0]
    if s!=season:
        if season is not None: prior={p:(g/max(m,1),m) for t in hist for p,(n,m,g,l) in hist[t].items() for m,g in [(m,g)]}
        hist=defaultdict(dict); order=defaultdict(list); season=s
    for r in q.itertuples():
        for t in (r.h,r.a):
            n=len(order[t]); now=box.get((r.gid,t))
            if n<4: continue
            f=defaultdict(float)
            lastb=box[(order[t][-1],t)]; near=set().union(*(box[(x,t)] for x in order[t][-4:-1])); ten=[box[(x,t)] for x in order[t][-10:]]
            for p in near-set(lastb):
                ms=[b[p][0] for b in ten if p in b]
                if len(ms)<3 or np.mean(ms)<15: continue
                gp,m,g,_=hist[t][p]; rr=(g+200*LG)/(m+200); wv=np.mean(ms)*(rr-LG+3/40)
                if wv>0: f['cur']+=wv
            for p,(gp,m,g,last) in hist[t].items():
                mpg=m/gp
                if gp<3 or mpg<8: continue
                pr=prior.get(p); pm=min(pr[1],400)*.5 if pr else 0; rate=(g+100*RATE+(pm*pr[0] if pr else 0))/(m+100+pm)
                v=mpg*max(0,rate-LG+SPARE/40); part=gp/n; away=n-1-last      # games in a row he has just missed
                miss=now is not None and p not in now
                x=part*miss
                f['v']+=x*v; f['min']+=x*mpg/40; f['pts0']+=x*mpg*rate
                if away==0: f['v_new']+=x*v
                else: f['v_known']+=x*v
                f['back']+=(1-part)*(not miss)*v; f['old']+=x*max(0,min(4,.075*mpg+.05*mpg*rate*1.3))
                k=min(away,6); auto.append((s,k,min(int(part*4),3),miss,now is not None))
                f['a%d'%k]+=part*v; 
            if now is not None: F[(r.gid,t)]=dict(f)
        
    for r in q.itertuples():
        for t in (r.h,r.a):
            now=box.get((r.gid,t))
            if now is None: continue
            n=len(order[t]); order[t].append(r.gid)
            for p,(m,g) in now.items():
                o=hist[t].get(p,(0,0,0,0)); hist[t][p]=(o[0]+1,o[1]+m,o[2]+g,n)
a=pd.DataFrame(auto,columns=['s','k','part','miss','ok']); a=a[a.ok]
print(a.groupby('k').miss.agg(['mean','size']).round(3)); print(a[a.k>0].groupby(['k','part']).miss.agg(['mean','size']).round(2))
P=a.groupby('k').miss.mean().to_dict()
names=sorted({c for v in F.values() for c in v})
for c in names:
    h=[F.get((g,t),{}).get(c,0.) if (g,t) in F else np.nan for g,t in zip(w.gid,w.h)]; b=[F.get((g,t),{}).get(c,0.) if (g,t) in F else np.nan for g,t in zip(w.gid,w.a)]
    w[c]=np.array(b)-np.array(h); w['s'+c]=np.array(b)+np.array(h)
w['auto']=sum(P[k]*w[f'a{k}'] for k in range(1,7)); w['sauto']=sum(P[k]*w[f'sa{k}'] for k in range(1,7))
w=w[w.own].dropna(subset=['v']); w['e']=w.hs-w.as_-w.pm; w['et']=w.hs+w.as_-w.pt; w.to_pickle('/tmp/cbb/f%s.pkl'%sys.argv[1]+''); print(len(w))
'''
PART['helpers'] = r'''
import pandas as pd, numpy as np
w=pd.read_pickle('/tmp/cbb/f.pkl'); w=w[w.season>=2021]; o,n=w[w.season<=2024],w[w.season>=2025]
def fit(X,y): X1=np.c_[np.ones(len(X)),X]; A=np.linalg.pinv(X1.T@X1); b=A@X1.T@y; e=y-X1@b; return b,b/np.sqrt(np.diag(A)*(e@e)/(len(y)-X1.shape[1]))
def boot(v,days): u,ix=np.unique(days,return_inverse=True); r=np.random.default_rng(2).integers(0,len(u),(3000,len(u))); s,m=np.bincount(ix,v),np.bincount(ix); q=s[r].sum(1)/m[r].sum(1); return np.percentile(q,[5,95])
'''
PART['fit'] = r'''
import warnings; warnings.filterwarnings('ignore')
src=PART['helpers']
for c in '024':
    exec(src.replace('f.pkl',f'f{c}.pkl')); print('== spare',c,'avg side',round(w.sv.mean()/2,2))
    for z,l in ((o,'old'),(n,'new')):
        for X in (['v'],['auto'],['cur'],['cur','auto']): b,t=fit(z[X].values,z.e.values); print(l,X,b[1:].round(2),t[1:].round(1),end=' | ')
        b,t=fit(z[['sauto']].values,z.et.values); b2,t2=fit(z[['sv']].values,z.et.values); print('tot auto',b[1].round(2),t[1].round(1),'v',b2[1].round(2),t2[1].round(1))
    y=n.e.values-o.e.mean()
    def cmp(lab,new,ref):
        a=(y-ref)**2-(y-new)**2; lo,hi=boot(a,n.day.values); print('  ',lab,f'{a.mean():+.3f} ({lo:+.3f} to {hi:+.3f})',pd.Series(a).groupby(n.season.values).mean().round(2).to_dict())
    k=fit(o[['auto']].values,o.e.values)[0][1]; cmp('auto vs live',k*n.auto.values,.2439*n.cur.values); q=fit(o[['cur','auto']].values,o.e.values)[0][1:]; cmp('both vs live',n[['cur','auto']].values@q,.2439*n.cur.values)
    k=fit(o[['v']].values,o.e.values)[0][1]; cmp('v vs none',k*n.v.values,0*y); cmp('v vs report size',k*n.v.values,n.old.values); cmp('v vs half report size',k*n.v.values,.5*n.old.values)
    print('   all',[np.round(fit(w[X].values,w.e.values)[0][1:],3).tolist() for X in (['v'],['auto'],['cur','auto'])],np.round(fit(w[['sauto']].values,w.et.values)[0][1:],3),np.round(fit(w[['sv']].values,w.et.values)[0][1:],3))
'''
if __name__ == '__main__':
    part = sys.argv.pop(1); exec(PART[part])
