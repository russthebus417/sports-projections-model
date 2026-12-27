"""Opponent-adjusted sack/QB-hit proxy; research only, not charted pressure."""
from __future__ import annotations
import math
import numpy as np
import pandas as pd

MIN_DROPBACKS = 100
HALF_WEEKS = 6
RIDGE_DROPBACKS = 150
OL_POS = {"OT","T","G","OG","C","OL","LT","RT","LG","RG"}

def weekly_pressure(pbp):
    """Only recorded dropbacks with valid hit/sack flags; no penalty plays."""
    required={"season","week","posteam","defteam","qb_dropback","qb_hit","sack"}
    if not required.issubset(pbp.columns): return pd.DataFrame(columns=["season","week","off","def","n","hits"])
    mask=(pbp.qb_dropback==1)&pbp.posteam.notna()&pbp.defteam.notna()
    if "play_type" in pbp: mask &= ~pbp.play_type.isin(["no_play","qb_kneel","qb_spike"])
    if "two_point_attempt" in pbp: mask &= pbp.two_point_attempt.fillna(0).eq(0)
    if "wp" in pbp: mask &= pbp.wp.isna()|pbp.wp.between(.05,.95)
    d=pbp.loc[mask,["season","week","posteam","defteam","qb_hit","sack"]].copy()
    d=d[d.qb_hit.isin([0,1])&d.sack.isin([0,1])]
    d["hits"]=((d.qb_hit==1)|(d.sack==1)).astype(int)
    d["n"]=1
    return d.rename(columns={"posteam":"off","defteam":"def"}).groupby(["season","week","off","def"],as_index=False)[["n","hits"]].sum()

def ratings(rows, season, week):
    """Fit offense vulnerability and defense disruption simultaneously, prior weeks only."""
    d=rows[(rows.season==season)&(rows.week<week)].copy()
    if d.empty: return {}
    teams=sorted(set(d.off)|set(d["def"])); idx={k:i for i,k in enumerate(teams)}; k=len(teams)
    x=np.zeros((len(d),1+2*k)); x[:,0]=1
    x[np.arange(len(d)),1+d.off.map(idx).to_numpy()]=1
    x[np.arange(len(d)),1+k+d["def"].map(idx).to_numpy()]=1
    n=d.n.to_numpy(float); rate=d.hits.to_numpy(float)/n
    w=n*.5**((week-d.week.to_numpy(float)-1)/HALF_WEEKS)
    prior=float(np.average(rate,weights=w))
    # Center team effects at zero; don't penalize league intercept.
    penalty=np.diag([0.01]+[RIDGE_DROPBACKS]*(2*k))
    target=np.zeros(1+2*k);target[0]=.01*prior
    b=np.linalg.solve(x.T@(w[:,None]*x)+penalty,x.T@(w*rate)+target)
    off_n=d.groupby("off").n.sum();def_n=d.groupby("def").n.sum()
    return {t:{"vulnerability":float(b[1+i]),"disruption":float(b[1+k+i]),
               "league_rate":float(b[0]),"off_n":int(off_n.get(t,0)),"def_n":int(def_n.get(t,0))}
            for t,i in idx.items()}

def effects(r, home, away, ol_home=0.,ol_away=0.):
    """Fixed small point hypotheses, not additive production adjustments.

    Use a matchup interaction rather than charging an offense a second time for
    its average protection. OL is the existing priced injury impact, not another
    full injury penalty. Extra vulnerability is considered only against stronger fronts.
    """
    h,a=r.get(home),r.get(away)
    if not h or not a or min(h["off_n"],h["def_n"],a["off_n"],a["def_n"])<MIN_DROPBACKS:return None
    def side(o,d,ol):
        scale=max(.10,o["league_rate"])
        # 35 dropbacks, 0.5 point per additional hit/sack, scaled interaction.
        interaction=-17.5*o["vulnerability"]*d["disruption"]/scale
        # Opponent pressure effect conditional on existing OL injury penalty.
        injury=-min(2.,max(0.,ol)) * min(.5,max(0.,d["disruption"])/scale)
        return max(-.75,min(.75,interaction)),max(-.75,min(0.,injury))
    hp,hi=side(h,a,ol_home);ap,ai=side(a,h,ol_away)
    return {"pressure_margin":hp-ap,"pressure_total":hp+ap,
            "ol_margin":hi-ai,"ol_total":hi+ai,"home":h,"away":a}

def ol_penalty(details):
    """Only the already-applied current OL injury impact, never raw injury counts."""
    total=0.
    for r in details or []:
        v=r.get("applied_pts")
        if str(r.get("position","")).upper() in OL_POS and isinstance(v,(int,float)) and math.isfinite(v) and v>=0:
            total+=v
    return min(2.,total)
