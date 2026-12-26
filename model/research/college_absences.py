"""What missing players have been worth in college football (2019-26). Sets the numbers in college_outs.py.
Uses who actually played, so live lists, which are less complete, will capture less of it."""
import numpy as np,pandas as pd
from college_outs import BOX
from models import college_rating as C
g=pd.concat([C.tidy('ncaaf',pd.read_csv(C.FILES['ncaaf'].format(season=y))) for y in range(2019,2027)]);w,_=C.walk('ncaaf',g);w=w[w.own].copy()
raw=pd.concat([pd.read_csv(C.FILES['ncaaf'].format(season=y))[['game_id','season_type']] for y in range(2019,2027)]);w['post']=w.gid.map(dict(zip(raw.game_id.astype(str),raw.season_type)))
d=pd.concat([pd.read_csv(BOX.format(season=y),low_memory=False) for y in range(2019,2027)]);n=lambda c:pd.to_numeric(d[c],errors='coerce').fillna(0)
d['att']=pd.to_numeric(d['completions/passingAttempts'].astype(str).str.split('/').str[1],errors='coerce').fillna(0)
d['sk']=n('rushingYards').clip(lower=0)+n('receivingYards').clip(lower=0);d['tk']=n('totalTackles')
d=d[d.athlete_id.notna()&d.game_id.notna()];d['gid']=d.game_id.astype(int).astype(str);d['t']=d.team_id.astype(int).astype(str);d['p']=d.athlete_id.astype(int)
# rushing yards by quarterbacks shouldn't count as skill
b=d.groupby(['gid','t','p'],as_index=False)[['att','sk','tk']].sum();b.loc[b.att>=5,'sk']=0
box={k:v.set_index('p') for k,v in b.groupby(['gid','t'])}
day=dict(zip(g.gid,g.day));seas=dict(zip(g.gid,g.season));gt={}
for (gid,t) in box:
    if gid in day: gt.setdefault((seas[gid],t),[]).append((day[gid],gid))
rows={}
for (y,t),L in gt.items():
    L.sort();hist=[]
    for dd,gid in L:
        now=box[(gid,t)]
        if len(hist)>=4 and now.att.sum()>=5:
            f={}
            for c in('att','sk','tk'):
                H=pd.concat([h[c]*.85**(len(hist)-1-i) for i,h in enumerate(hist)]).groupby(level=0).sum();tot=H.sum()
                act=set(now.index[(now.att>0)|(now.sk>0)|(now.tk>0)]) if c!='att' else set(now.index[now.att>0])
                if c=='att': q=H.idxmax();f['qb']=H[q]/tot if q not in act and H[q]/tot>.4 else 0.
                else: f[c]=H[[p for p in H.nlargest(12 if c=='tk' else 6).index if p not in act]].sum()/tot if tot else 0
            rows[(gid,t)]=f
        hist.append(now)
F=pd.DataFrame(rows).T;print(F.describe().loc[['count','mean','75%','max']])
for c in('qb','sk','tk'): w[c]=[ (F[c].get((i,a),np.nan)-F[c].get((i,h),np.nan)) for i,h,a in zip(w.gid,w.h,w.a)]
for c in('qb','sk','tk'): w['s'+c]=[ (F[c].get((i,a),np.nan)+F[c].get((i,h),np.nan)) for i,h,a in zip(w.gid,w.h,w.a)]
w=w.dropna(subset=['qb','sk','tk']);w['e']=w.hs-w.as_-w.pm;w['et']=w.hs+w.as_-w.pt
R=lambda x:round(float(np.sqrt(np.mean(x**2))),3)
def fit(X,y,z): A=z[X].values;return np.linalg.lstsq(A,z[y].values,rcond=None)[0]
def se(X,y,z):
    A=z[X].values;b=fit(X,y,z);r=z[y].values-A@b;return np.sqrt(np.diag(np.linalg.inv(A.T@A))*r.var())
tr=w[w.season<=2024]
for X in(['qb'],['qb','sk'],['qb','sk','tk']):
    b=fit(X,'e',tr);print('margin',X,b.round(2),'+-',se(X,'e',tr).round(2),{f'{s}{"post" if p else ""}':(len(z),R(z.e),R(z.e-z[X].values@b)) for s in(2025,2026) for p in(0,1) for z in[w[(w.season==s)&((w.post==3) if p else True)]]},'per season',{s:fit(X,'e',z).round(1).tolist() for s,z in w.groupby('season')})
X=['sqb','ssk'];tr2=tr.assign(one=1.);b=fit(['one']+X,'et',tr2);print('total',b.round(2),se(['one']+X,'et',tr2).round(2))
for s in(2025,2026): z=w[w.season==s].assign(one=1.);print(s,R(z.et-b[0]),R(z.et-z[['one']+X].values@b))
print('qb out games',int((w.qb.abs()>0).sum()),'post',int(((w.qb.abs()>0)&(w.post==3)).sum()))
zz=w[(w.qb!=0)&(w.season>=2025)];bq=fit(['qb'],'e',tr);print('only games with a QB out 2025-26',len(zz),R(zz.e),R(zz.e-zz.qb*bq[0]))
