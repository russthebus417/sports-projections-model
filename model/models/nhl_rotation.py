"""Research-only NHL position-aware rotation and replacement minutes."""
from __future__ import annotations
from collections import defaultdict
import math

VERSION="nhl_rotation_v1"


def normalize(game):
    """Return 300-minute share for a complete all-situations skater box."""
    if not 16<=len(game)<=20:
        return {}
    if any(k not in ("F","D") or not math.isfinite(m) or not 0<m<=60 for k,m in game.values()):
        return {}
    total=sum(m for _,m in game.values())
    d=sum(k=="D" for k,_ in game.values())
    if not 260<=total<=360 or not 4<=d<=9:
        return {}
    return {p:(k,300*m/total) for p,(k,m) in game.items()}


def distribute(raw, positions, budgets):
    out={}
    for role,budget in budgets.items():
        available={p:m for p,m in raw.items() if positions.get(p)==role and m>0}
        total=sum(available.values())
        if total <= 0:
            return None
        out.update({p:m*budget/total for p,m in available.items()})
    if any(m>48 for m in out.values()):
        return None
    return out


def predict(history, unavailable=()):
    """Season and recently weighted position rotations; actual lineup not used.

    history contains prior complete normalized team boxes, oldest first.
    An unavailable set may be supplied from a pregame report; absent evidence
    yields identical recent/analog estimates. Preserve the F/D minute budgets.
    """
    if len(history)<8:
        return None
    out=set(unavailable)
    positions={}
    for g in history[-15:]:
        for p,(role,_) in g.items():
            positions[p]=role
    pool=set(positions)-out
    if len(pool)<12:
        return None
    budgets={role:sum(sum(m for k,m in g.values() if k==role) for g in history[-12:])/len(history[-12:]) for role in ("F","D")}
    sums=defaultdict(float)
    weighted=defaultdict(float)
    recent=history[-20:]
    weight_total=0.
    for g in history:
        for p,(_,m) in g.items():
            if p in pool:
                sums[p]+=m
    for age,g in enumerate(reversed(recent)):
        w=.5**(age/5)
        weight_total+=w
        for p,(_,m) in g.items():
            if p in pool:
                weighted[p]+=w*m
    baseline=distribute({p:sums[p]/len(history) for p in pool},positions,budgets)
    rec=distribute({p:.4*sums[p]/len(history)+.6*weighted[p]/weight_total for p in pool},positions,budgets)
    if baseline is None or rec is None:
        return None
    evidence={"games":0,"weight":0.}
    analogue=rec
    if out:
        analogs=[]
        for age,g in enumerate(reversed(history[-25:])):
            if out.intersection(g) or sum(g.get(p,("",0))[1] for p in pool)<270:
                continue
            m=distribute({p:g.get(p,("",0))[1] for p in pool},positions,budgets)
            if m:
                analogs.append((.5**(age/10),m))
        if len(analogs)>=2:
            total_w=sum(w for w,_ in analogs)
            ess=total_w**2/sum(w*w for w,_ in analogs)
            if ess>=1.75:
                blend=min(.65,ess/(ess+5))
                analogue={p:(1-blend)*rec.get(p,0.)+blend*sum(w*g.get(p,0.) for w,g in analogs)/total_w for p in pool}
                evidence={"games":len(analogs),"weight":round(blend,4)}
    return {"season":baseline,"recent":rec,"replacement":analogue,"evidence":evidence}


def established_absences(history, roster):
    """Hindsight scenario helper: not a live signal. Only established players."""
    regular=defaultdict(list)
    for game in history[-10:]:
        for p,(_,m) in game.items():
            regular[p].append(m)
    return {p for p,v in regular.items() if len(v)>=3 and sum(v)/len(v)>=12 and p not in roster}
