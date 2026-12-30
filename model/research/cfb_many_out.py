"""College football: do several missing regulars cost more than the sum of each? No. Run cfb_many_out_data.py first (same data as cfb_bowl_qb.py)."""
import pandas as pd,numpy as np
d=pd.read_pickle('/tmp/w2/many.pkl'); rng=np.random.default_rng(0)
for bowl in (True,False):
    x=d[d.bowl==bowl].copy(); Q=6.0 if bowl else 2.86
    A={s:Q*x['qb_'+s]-x['rel_'+s]+8*x['sk_'+s]+2*x['df_'+s] for s in 'ah'}; N={s:x['ns_'+s]+x['nd_'+s] for s in 'ah'}; qb={s:(x['qb_'+s]>0)*1. for s in 'ah'}
    x['base']=A['a']-A['h']; f=lambda g:g('a')-g('h')
    F={'big total (points past 5)':f(lambda s:(A[s]-5).clip(lower=0)),'skill men x QB out':f(lambda s:qb[s]*x['sk_'+s]),'count past 3':f(lambda s:(N[s]-3).clip(lower=0)),'count past 6':f(lambda s:(N[s]-6).clip(lower=0)),'2+ skill men':f(lambda s:(x['ns_'+s]-1).clip(lower=0)),'defenders past 3':f(lambda s:(x['nd_'+s]-3).clip(lower=0)),'just count':f(lambda s:N[s])}
    print('\nBOWLS' if bowl else '\nOCT 15 ON',len(x),'games; sides with 6+ regulars missing',int((N['a']>=6).sum()+(N['h']>=6).sum()))
    for t in('line','res'):
        r=x[t]-x.base; m=np.maximum(N['a'],N['h']); top=np.where((N['a']-N['h'])>=3,1,np.where((N['h']-N['a'])>=3,-1,0)); print(t,'left over toward the healthier side when 3+ more men are missing:',round((r*top)[top!=0].mean(),2),'+-',round((r*top)[top!=0].std()/np.sqrt((top!=0).sum()),2),'n',(top!=0).sum())
    for k,v in F.items():
        o=[]
        for t in('line','res'):
            r=(x[t]-x.base); b=(v*r).sum()/(v*v).sum(); se=np.sqrt(((r-b*v)**2).mean()/(v*v).sum()); g=[]
            for y in x.y.unique():    # coefficient always from the closing line in the other seasons
                w=x.y!=y; rl=x.line-x.base; bb=(v[w]*rl[w]).sum()/(v[w]**2).sum(); g.append((r[~w]**2-(r[~w]-bb*v[~w])**2))
            g=pd.concat(g); bs=[g.values[rng.integers(0,len(g),len(g))].mean() for _ in range(1000)]; o.append(f"{t}: size {b:+.2f}+-{se:.2f}, unseen gain {g.mean():+.2f} ({np.percentile(bs,5):+.2f},{np.percentile(bs,95):+.2f}) seasons better {sum(g.groupby(x.y).mean()>0)}/{x.y.nunique()}")
        print(f'{k:27}',' | '.join(o))
