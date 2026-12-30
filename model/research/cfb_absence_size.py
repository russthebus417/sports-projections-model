"""College football: how much is a missing player worth? Sets SKILL_MARGIN and SEASON in college_outs.py and lets backup_relief() charge more for a star quarterback.

Needs the data folders of cfb_start.py and base.pkl, then:  python model/research/cfb_absence_size.py
"Missing" is hindsight: a regular with no stat in the game. Sizes read on 2015-21, judged on 2,364 games from 2022 to 2026 (from late September), against the closing
line first and the result second. FADE .85 is the old way to count a man's share of his team's yards, .97 fades as slowly as the team ratings do."""
import sys; sys.path[:0]=["model"]
import numpy as np,pandas as pd,college_outs as O,college_player_context as P,warnings; warnings.filterwarnings("ignore")
from collections import defaultdict
from models import college_rating as C
b=pd.read_pickle('/tmp/cfp/base.pkl'); b=b[b.own&b.cm.notna()]; 
def carry(upto):
    car=defaultdict(lambda:[0.,0.])
    for y in range(2015,upto):
        x=P.clean_box(pd.read_csv(f'/tmp/cfp/pb_{y}.csv',low_memory=False)); x=x[x.att>0]; x=x.assign(v=x.pass_yds+20*x.pass_td-45*x.pass_int)
        for i,v in x.groupby('player')[['att','v']].sum().iterrows(): car[i][0]+=v.att; car[i][1]+=v.v
    return car
def year(job):
    y,O.FADE=job; O.SEASON=O.FADE
    car=carry(y); R=[]
    p=pd.read_csv(f'/tmp/cfp/pb_{y}.csv',low_memory=False); g=C.tidy('ncaaf',pd.read_csv(f'/tmp/cfb/cfb_schedule_{y}.csv',low_memory=False)); order=dict(zip(g.gid,g.day)); x=P.clean_box(p); x['day']=x.gid.map(order); p['gid']=p.game_id.astype(int).astype(str); p['day']=p.gid.map(order); p['tm']=p.team_id.astype(int).astype(str)
    who={k:set(v.athlete_name.astype(str)) for k,v in p.groupby(['gid','tm'])}
    pre=x[x.att>0].assign(v=lambda z:z.pass_yds+20*z.pass_td-45*z.pass_int)
    # absolute production per game too
    x['yd']=x.rush_yds.clip(lower=0)+x.rec_yds.clip(lower=0)
    s=b[(b.season==y)&(b.day>=f'{y}-09-25')]
    for day,k in s.groupby('day'):
        use=O.usage(p[p.day<day],order); q=pre[pre.day<day].groupby(['team','player'])[['att','v','rush_yds']].sum(); past=x[x.day<day]; ng=past.groupby('team').gid.nunique()
        for r in k.itertuples():
            for sd,tm,sg in (('h',r.h,1),('a',r.a,-1)):
                u=use.get(tm); w=who.get((r.gid,tm))
                if not u or not w or len(w)<15: continue
                lead=max(u,key=lambda z:z[1]); f=dict(y=y,gid=r.gid,day=day,tm=tm,sg=sg,line=sg*(r.cm-r.full),res=sg*(r.ym-r.full),our=sg*r.full,share=0.,bowl=day>=f'{y}-12-14')
                if lead[1]>.4 and lead[0] not in w:
                    t=pre[(pre.gid==r.gid)&(pre.team==tm)].sort_values('att'); old=pre[(pre.team==tm)&(pre.name.astype(str)==lead[0])].player
                    if len(t) and len(old):
                        n,o=t.player.iloc[-1],old.iloc[0]; rec=lambda i:(car[i][0]+q.att.get((tm,i),0),car[i][1]+q.v.get((tm,i),0)); a,c=rec(n),rec(o)
                        f.update(share=lead[1],na=a[0],nv=a[1],oa=c[0],ov=c[1],osa=q.att.get((tm,o),0),osv=q.v.get((tm,o),0),orush=q.rush_yds.get((tm,o),0)/max(ng.get(tm,1),1),nsa=q.att.get((tm,n),0),nsv=q.v.get((tm,n),0),rel=P.backup_relief(a,c))
                    else: f['share']=np.nan
                top=sorted(u,key=lambda z:-z[2])[:6]; gone=[z for z in top if z[0] not in w]
                f['sk']=sum(z[2] for z in gone); f['nsk']=sum(z[2]>=.08 for z in gone); f['big']=max([z[2] for z in gone],default=0)
                f['df']=sum(z[3] for z in sorted(u,key=lambda z:-z[3])[:12] if z[0] not in w); R.append(f)

    print(y,len(R),flush=True); return R
if __name__=="__main__":
    from multiprocessing import Pool
    import os
    for f in (.85,.97):
      with Pool(os.cpu_count()) as pool: out=pool.map(year,[(y,f) for y in range(2026,2014,-1)],chunksize=1)
      pd.DataFrame([r for q in out for r in q]).to_pickle(f'/tmp/w3/t{int(f*100)}.pkl')
    f0=lambda a,v:(v+650)/(a+100); G=None
    for f in (85,97):
        d=pd.read_pickle(f'/tmp/w3/t{f}.pkl'); d=d[d.share.notna()].fillna({c:0 for c in ('na','nv','oa','ov','rel')}); s=d.share; flat=s*np.where(d.bowl,6.,2.86)
        r=.86*(f0(d.na,d.nv)-f0(d.oa,d.ov)).clip(-2.5,2.5)+2.81*d.na/(d.na+100); d['floor']=flat-s*r.clip(0,3.61)*(s>0); d['free']=flat-s*r.clip(upper=3.61)*(s>0)
        g=pd.DataFrame({c+str(f):-(lambda p:p[1]-p[-1])(d.pivot_table(index='gid',columns='sg',values=c,aggfunc='first').dropna()) for c in ('floor','free','sk','df')}); G=g if G is None else G.join(g,how='inner')
    b=d.drop_duplicates('gid').set_index('gid').loc[G.index]; L,R,bowl,qb=b.sg*b.line,b.sg*b.res,b.bowl.values,(d.groupby('gid').share.max().loc[G.index]>0).values; rms=lambda x:round(float(np.sqrt((x**2).mean())),3)
    ways={'old':G.floor85+8*G.sk85+2*G.df85,'quarterback only':G.floor85,'skill 3, 8 in bowls':G.floor85+np.where(bowl,8,3)*G.sk85+2*G.df85,'and stars cost more':G.free85+np.where(bowl,8,3)*G.sk85+2*G.df85,'and season-long shares':G.free85+np.where(bowl,8,3)*G.sk97+2*G.df97}
    new=(b.y>2021).values
    for n,p in ways.items(): print(f'{n:24}',*[f'{lab} n{(new&m).sum()} close {rms((L-p)[new&m])} result {rms((R-p)[new&m])}' for lab,m in (('all',new),('QB out',qb),('QB plays',~qb),('bowls',bowl))],sep=' | ')
