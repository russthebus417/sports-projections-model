"""College football: tonight's quarterback against the quarterbacks behind his team's rating. Sets QUALITY and EXPERIENCE in college_starters.py.

Sizes come from 2016-21 closing lines with the real starter known, then 2024-26 is judged with the starter taken from sportsbook props (cfb_starters.py) or the last game.
Data folders as in cfb_start.py; props_qb.csv is the output of cfb_starters.py."""
BASE = r'''import sys; sys.path[:0]=['/tmp/aud','/home/claude/sports-projections-model/model']
from fixes import *
import college_player_context as P, college_outs as O
from models import college_rating as C
b=pd.read_pickle('/tmp/cfp/base.pkl'); b=b[b.own&b.cm.notna()].copy(); b['date']=b.day
d=b.assign(o=b.live,c=b.cm,y=b.ym).sort_values('date',kind='stable').reset_index(drop=True); mu,tm=parts(d,30,-1); d['our']=d.o+.5*mu*(1-d.neutral.astype(float))+.8*tm
car=defaultdict(lambda:[0.,0.]); Q={}
K=100.; BASE=6.5
def val(i,extra=(0,0)):
    a,v=car[i][0]+extra[0],car[i][1]+extra[1]; return (v+BASE*K)/(a+K), a/(a+K)
for y in range(2015,2027):
    p=pd.read_csv(f'/tmp/cfp/pb_{y}.csv',low_memory=False); g=C.tidy('ncaaf',pd.read_csv(f'/tmp/cfb/cfb_schedule_{y}.csv',low_memory=False)); order=dict(zip(g.gid,g.day)); x=P.clean_box(p); x['day']=x.gid.map(order); x=x[(x.att>0)&x.day.notna()].copy(); x['v']=x.pass_yds+20*x.pass_td-45*x.pass_int
    past=defaultdict(list); byday=x.groupby('day')
    for day,k in byday:
        rows={t:q for t,q in k.groupby(['gid','team'])}
        for (gid,t),q in rows.items():
            q=q.sort_values('att',ascending=False); tot=q.att.sum(); st=q.player.iloc[0]
            if tot<8: continue
            # first passer of note tonight against the men behind the rating
            h=past[t]; now=val(st)
            if h:
                w=np.array([.5**((pd.Timestamp(day)-pd.Timestamp(dd)).days/200) for dd,_ in h]); sh=defaultdict(float)
                for wi,(_,m) in zip(w,h):
                    for i,s in m.items(): sh[i]+=wi*s/w.sum()
                old=np.array([val(i) for i in sh]); ws=np.array(list(sh.values())); mix=(old*ws[:,None]).sum(0); lead=max(sh,key=sh.get); r5=defaultdict(float)
                for _,m in h[-5:]:
                    for i,s in m.items(): r5[i]+=s/len(h[-5:])
                reg=max(r5,key=r5.get); Q[(gid,t)]=(now[0]-mix[0],now[1]-mix[1],1-sh.get(st,0.),float(reg!=st and r5[reg]>.4),len(h),1-r5.get(st,0.))
        for (gid,t),q in rows.items():
            tot=q.att.sum(); past[t].append((day,dict(zip(q.player,q.att/tot))))
        for r in k.itertuples(): car[r.player][0]+=r.att; car[r.player][1]+=r.v
c=['dr','du','un','out','n','un5']
for s in 'ha':
    z=[Q.get((g,t),(np.nan,)*6) for g,t in zip(d.gid,d[s])]
    for i,k in enumerate(c): d[k+s]=[v[i] for v in z]
d=d.dropna(subset=['drh','dra']); d=d[(d.season>=2016)].reset_index(drop=True); D=lambda k:(d[k+'h']-d[k+'a']).values; d.to_pickle('/tmp/aud/qbmix.pkl')
r=(d.c-d.our).values; e=(d.y-d.our).values; N=(d.season>=2022).values; bowl=((d.day.str[5:7]=='01')|((d.day.str[5:7]=='12')&(d.day.str[8:]>='14'))).values; any_=((d.outh+d.outa)>0).values
print('games',len(d),'regular QB changed',any_.sum())
sets={'flat: regular out':[D('out')],'regular out + bowl extra':[D('out'),D('out')*bowl],'share of rating from other QBs':[D('un')],'other QBs + bowl':[D('un'),D('un')*bowl],'other QBs, quality, experience':[D('un'),D('dr'),D('du')],'all':[D('un'),D('dr'),D('du'),D('out'),D('un5'),D('un')*bowl]}
for nm,X in sets.items():
    X=np.column_stack(X); w=np.linalg.lstsq(X[~N],r[~N],rcond=None)[0]; w2=np.linalg.lstsq(X[N],r[N],rcond=None)[0]; f=X@w
    for lab,q in (('all newer',N),('QB changed',N&any_),('no change',N&~any_)):
        g=(r**2-(r-f)**2)[q]; h=(e**2-(e-f)**2)[q]; lo,hi=boot(g,d.day.values[q]); l2,h2=boot(h,d.day.values[q]); print(f'{nm:34}{lab:11} n {q.sum()} to close {rms(r[q]):.3f}->{rms((r-f)[q]):.3f} ({lo:+.2f},{hi:+.2f}) result {rms(e[q]):.3f}->{rms((e-f)[q]):.3f} ({l2:+.2f},{h2:+.2f})',end='  ' if lab!='all newer' else f' w {w.round(2)} newer {w2.round(2)}\n'); print() if lab=='no change' else None
'''
import pandas as pd
s=BASE; PQ={(a,t):n for a,t,n in (l.strip().split(',') for l in open('/tmp/aud/props_qb.csv') if l.count(',')==2)}
s=s.replace("st=q.player.iloc[0]\n","st=q.player.iloc[0]; act=st\n").replace("            h=past[t]; now=val(st)\n            if h:\n","""            h=past[t]
            if h:
                L1=h[-1][1]; a=max(L1,key=L1.get); known=False
                if MODE=='actual': st=act
                else:
                    st=a
                    if MODE=='props' and (gid,t) in PQ:
                        z=[p for p,n in zip(q.player,q.name) if P.name_key(n)==PQ[(gid,t)]]
                        if len(z)==1: st=z[0]; known=True
                now=val(st); KN[(gid,t)]=known
""")
head=s[:s.index("print('games',len(d)")]
body='''
new3=(d.season>=2024).values; kn=np.array([KN.get((g,h),False) and KN.get((g,a),False) for g,h,a in zip(d.gid,d.h,d.a)]); 
X=np.column_stack([D('dr'),D('du')]);
if MODE=='actual': W=np.linalg.lstsq(X[~N],r[~N],rcond=None)[0]; print('weights 2016-21 (quality, experience)',W.round(2)); SAVE['d']=d
for wt,lab0 in ((W,'full'),(W*.75,'75%')):
    f=X@wt
    for lab,q in (('2024-26 all',new3),('2024-26 props known',new3&(kn if MODE=='props' else SAVE.get('kn',new3)))):
        if q.sum()<50: continue
        g=(r**2-(r-f)**2)[q]; h=(e**2-(e-f)**2)[q]; lo,hi=boot(g,d.day.values[q]); l2,h2=boot(h,d.day.values[q]); big=q&(np.abs(f)>=1.5); print(f'{MODE:7}{lab0:5}{lab:20} n {q.sum()} to close {rms(r[q]):.3f}->{rms((r-f)[q]):.3f} ({lo:+.2f},{hi:+.2f}) result {rms(e[q]):.3f}->{rms((e-f)[q]):.3f} close {rms((d.y-d.c).values[q]):.3f} ({l2:+.2f},{h2:+.2f}) | moved 1.5+: {big.sum()} games {rms(r[big]):.2f}->{rms((r-f)[big]):.2f}, result {rms(e[big]):.2f}->{rms((e-f)[big]):.2f}', {int(yy):round(float((r**2-(r-f)**2)[q&(d.season==yy).values].mean()),2) for yy in (2024,2025,2026)})
if MODE=='props': SAVE['kn']=kn
'''
SAVE={}; W=None
G={'SAVE':SAVE,'PQ':PQ}
for m in ('actual','props','last'):
    exec(compile("MODE='%s'; KN={}\n"%m+head+body.replace('global W\n','\n').replace("; global W","") ,'q','exec'),G)
