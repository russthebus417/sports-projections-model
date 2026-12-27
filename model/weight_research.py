"""Compare model A/B weights on identical games; never changes live weights."""
from __future__ import annotations
import math
from statistics import mean

TRIALS=(0.,.25,.5,.65,.8,1.)
METRICS=("margin","total","win")

def finite(v):
    return isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v)

def mix(a,b,w,metric,temperature=1.,mode="logit"):
    if not all(finite(v) for v in (a,b,w)) or not 0<=w<=1:
        return None
    if metric!="win":
        return w*a+(1-w)*b
    if not (0<=a<=1 and 0<=b<=1 and finite(temperature) and .25<=temperature<=4):
        return None
    if mode=="prob":
        return w*a+(1-w)*b
    def logit(p):
        p=max(1e-6,min(1-1e-6,p))
        return math.log(p/(1-p))
    return 1/(1+math.exp(-(w*logit(a)+(1-w)*logit(b))/temperature))

def error(pred,actual,metric):
    return (pred-actual)**2 if metric=="win" else abs(pred-actual)

def evaluate(rows, incumbent, metric, selected=None, temperature=1., mode="logit"):
    """Paired complete cases. Candidate weights apply to Model A, the rest to Elo."""
    rr=[r for r in rows if all(finite(r.get(k)) for k in ("a","b","actual","market"))]
    if not rr:
        return {"n":0}
    variants={"incumbent":incumbent,**{f"a_{round(w*100)}":w for w in TRIALS}}
    if selected is not None:
        variants["selected_on_development"]=selected
    scores={name:round(mean(error(mix(r["a"],r["b"],w,metric,temperature,mode),r["actual"],metric) for r in rr),6) for name,w in variants.items()}
    scores["market"]=round(mean(error(r["market"],r["actual"],metric) for r in rr),6)
    return {"n":len(rr),"incumbent_a_weight":incumbent,"metric":"brier" if metric=="win" else "mae","scores":scores}

def choose(rows,incumbent,metric,temperature=1.,mode="logit"):
    report=evaluate(rows,incumbent,metric,temperature=temperature,mode=mode)
    if report["n"]<100:
        return None
    # Fixed coarse grid selected only on development; prefer incumbent on ties.
    choices=[(incumbent,"incumbent")]+[(w,f"a_{round(w*100)}") for w in TRIALS]
    return min(choices,key=lambda pair:(report["scores"][pair[1]],abs(pair[0]-incumbent)))[0]
