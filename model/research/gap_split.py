"""Split our distance to the close: the part the books hold steadily about a team (seen in its other games, before and after, within a window) and the part only about this game."""
from research.deficiencies import *
def split(tag, d, kind, half, win=40):
    d = d.dropna(subset=["o","c","y"]).sort_values("date", kind="stable").reset_index(drop=True); sign = -1 if kind=="margin" else 1; d["g"]=d.c-d.o; p=past(d,"g",half,sign); r=(d.g-p).values; raw=d.g.values
    T={t:i for i,t in enumerate(sorted(set(d.h)|set(d.a)))}; n=len(T); h,a=d.h.map(T).values,d.a.map(T).values; t=pd.to_datetime(d.date).values.astype("datetime64[D]").astype(int); both=np.zeros(len(d)); y=d.g.values
    for day in np.unique(t):
        now=t==day; q=(t!=day)&(abs(t-day)<150)
        if q.sum()<60: continue
        w=.5**(abs(day-t[q])/half); hh,aa,yy=h[q],a[q],y[q]; mu=np.average(yy,weights=w); v=w*(yy-mu); M=np.zeros((n,n)); np.add.at(M,(hh,hh),w); np.add.at(M,(aa,aa),w); np.add.at(M,(hh,aa),sign*w); np.add.at(M,(aa,hh),sign*w)
        s=np.linalg.solve(M+np.eye(n)*.5,np.bincount(hh,v,n)+sign*np.bincount(aa,v,n)); both[now]=mu+s[h[now]]+sign*s[a[now]]
    b=(both*raw).sum()/(both**2).sum(); f=b*both; ms=lambda v:float((v**2).mean()); say(f"{tag}: squared distance to close: before past lines {ms(raw):.3f}, now {ms(r):.3f}, if we knew each team as the books do {ms(raw-f):.3f} -> team strength {1-ms(raw-f)/ms(r):.0%} of what is left, one-game news {ms(raw-f)/ms(r):.0%}")
