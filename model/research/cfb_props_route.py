"""College football: a backup named only by passing props, sized as a missing regular (listed) or by comparing records (compare). Sets replaced() in college_starters.py.
Needs the data of cfb_absence_size.py with its unit losses (d.pkl) and the starters saved by cfb_starters.py."""
import sys; sys.path[:0]=["/home/claude/sports-projections-model/model"]
import numpy as np,pandas as pd,college_player_context as P,college_starters as S,college_outs as O,warnings; warnings.filterwarnings("ignore")
from collections import defaultdict
from models import college_rating as C
b=pd.read_pickle('/tmp/cfp/base.pkl'); b=b[b.own&b.cm.notna()]; rms=lambda x:np.sqrt(np.mean(np.square(x)))
PQ={(a,t):n for a,t,n in (l.strip().split(',') for l in open('/tmp/aud/props_qb.csv') if l.count(',')==2)}
D=pd.read_pickle('/tmp/w3/d.pkl').set_index(['gid','sg'])
car=defaultdict(lambda:[0.,0.]); R=[]; f0=lambda r:(r[1]+650)/(r[0]+100)
for y in range(2015,2027):
    g=C.tidy('ncaaf',pd.read_csv(f'/tmp/cfb/cfb_schedule_{y}.csv',low_memory=False)); order=dict(zip(g.gid,g.day)); x=P.clean_box(pd.read_csv(f'/tmp/cfp/pb_{y}.csv',low_memory=False)); x['day']=x.gid.map(order); x=x[x.att>0].dropna(subset=['day']); x['v']=x.pass_yds+20*x.pass_td-45*x.pass_int
    G=defaultdict(dict); nm={}
    for r in x.itertuples(): G[r.team].setdefault((r.day,r.gid),{})[r.player]=(r.att,r.v); nm[r.player]=r.name
    for r in b[(b.season==y)&(b.day>=f'{y}-09-10')].itertuples():
        for t,sg in((r.h,1),(r.a,-1)):
            now=G[t].get((r.day,r.gid)); past=sorted((k,v) for k,v in G[t].items() if k[0]<r.day)
            if not now or len(past)<3: continue
            w=[.85**(len(past)-1-i) for i in range(len(past))]; A=defaultdict(float); ses=defaultdict(lambda:[0.,0.])
            for wi,(_,m) in zip(w,past):
                for p,(a,v) in m.items(): A[p]+=wi*a; ses[p][0]+=a; ses[p][1]+=v
            lead=max(A,key=A.get); sh=A[lead]/sum(A.values()); act=max(now,key=lambda p:now[p][0]); pq=None
            if (r.gid,t) in PQ:
                z=[p for p in set(now)|set(A) if P.name_key(nm[p])==PQ[(r.gid,t)]]; pq=z[0] if len(z)==1 else None
            rec=lambda p:(car[p][0]+ses[p][0],car[p][1]+ses[p][1])
            def listed(new): c=O.QB_BOWL if r.day>=f'{y}-12-14' else O.QB_MARGIN; return sh*(c-P.backup_relief(rec(new),rec(lead)))
            def comp(new):
                ww=np.array([.5**((pd.Timestamp(r.day)-pd.Timestamp(k[0])).days/200) for k,_ in past]); mix=defaultdict(float)
                for wi,(_,m) in zip(ww/ww.sum(),past):
                    tot=sum(a for a,_ in m.values())
                    for p,(a,_) in m.items(): mix[p]+=wi*a/tot
                val=lambda p:S.value(rec(p)); n=val(new); q,e=(n[i]-sum(s*val(p)[i] for p,s in mix.items()) for i in(0,1)); return -max(-5,min(5,S.QUALITY*q+S.EXPERIENCE*e))
            one=pq or act
            if one==lead: continue
            try: q=D.loc[(r.gid,sg)]
            except KeyError: continue
            o=8*q.sk if q.bowl else 3*q.sk
            R.append(dict(y=y,gid=r.gid,bowl=bool(q.bowl),sh=sh,props=pq is not None,present=lead in now,listed=listed(one) if sh>.4 else 0.,comp=comp(one),line=q.u_line-o-2*q.df,res=q.u_res-o-2*q.df,right=one==act,lastlead=max(past[-1][1],key=lambda p:past[-1][1][p][0])==lead))
    for p,k in x.groupby('player')[['att','v']].sum().iterrows(): car[p][0]+=k.att; car[p][1]+=k.v
z=pd.DataFrame(R); z.to_pickle('/tmp/w3/pr.pkl')
def show(n,q):
    if len(q)<15: print(n,len(q)); return
    s=(q.sh>.4); mx=q[['listed','comp']].max(axis=1)
    print(f'{n:44} n{len(q):4} books {q.line.mean():5.2f} listed {q.listed.mean():5.2f} compare {q.comp.mean():5.2f} | to close none {rms(q.line):.2f} listed {rms(q.line-q.listed):.2f} compare {rms(q.line-q.comp):.2f} half {rms(q.line-(q.listed+q.comp)/2):.2f} max {rms(q.line-mx):.2f} | result listed {rms(q.res-q.listed):.2f} compare {rms(q.res-q.comp):.2f}')
q=z[z.props]; show('props say someone else, regular share>.4',q[q.sh>.4]); show('  he did not play at all',q[(q.sh>.4)&~q.present]); show('  he played some',q[(q.sh>.4)&q.present]); show('  he led last game (new change)',q[(q.sh>.4)&q.lastlead]); show('  someone else led last game too',q[(q.sh>.4)&~q.lastlead]); show('  share .4-.6',q[q.sh.between(.4,.6)]); show('  share>.6',q[q.sh>.6])
for yy in(2024,2025,2026): show(f'  {yy}',q[(q.sh>.4)&(q.y==yy)])
h=z[~z.props&(z.y>2021)&z.bowl]; show('bowls 22-26 by who played',h[h.sh>.4]); show('  regular absent',h[(h.sh>.4)&~h.present])
