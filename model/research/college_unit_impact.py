"""Alternative historical starter continuity and pace tests.

Realized starting lineup is an oracle, NOT historical availability news.
No DNP field or postgame performance from the predicted game is a feature.
Position-group start-share loss is relative to the trailing lineup; it does
not establish that a nonstarter was injured or that a backup was worse.
"""
from __future__ import annotations
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import re
import numpy as np
import pandas as pd

from college_units import unit, CORE
UNITS=("offensive_line","defensive_line","linebackers","secondary")
FEATURES=(*UNITS,"quarterback","skill")
 

def position_catalog(raw,fetch=None):
    """Resolve only observed ESPN position IDs using documented public catalog.
    No guessing position from numeric ID or from tackle totals."""
    from data import http
    fetch=fetch or http.get
    refs=set()
    if "position_href" in raw:
        for x in raw.position_href.dropna().unique():
            m=re.search(r"/positions/(\d+)(?:[/?]|$)",str(x))
            if m:refs.add(m.group(1))
    if "position_id" in raw:
        refs.update(str(x).removesuffix(".0") for x in raw.position_id.dropna().unique() if str(x).removesuffix(".0").isdigit())
    def one(i):
        try:
            v=fetch(f"{CORE}/positions/{i}",timeout=4,cache_seconds=30*86400)
            if str(v.get("id"))==i:return i,unit(v.get("abbreviation"))
        except Exception:pass
        return i,None
    with ThreadPoolExecutor(max_workers=8) as pool:return {k:v for k,v in pool.map(one,sorted(refs)[:90]) if v}


def starter_groups(raw,catalog=None):
    """Build actual starting lineups from positive flags. A complete enough
    role distribution is mandatory; no DNP, snap or zero-stat inference."""
    d=raw.copy(); catalog=catalog or {}
    for old,new in (("game_id","gid"),("team_id","team"),("athlete_id","player")):
        d[new]=pd.to_numeric(d[old],errors="coerce")
    d=d.dropna(subset=["gid","team","player"])
    for k in ("gid","team","player"):d[k]=d[k].astype(int).astype(str)
    d=d[d.starter.astype(str).str.lower().isin(("true","1"))].copy()
    if "position_abbreviation" in d:d["group"]=d.position_abbreviation.map(unit)
    else:d["group"]=None
    if "position_href" in d:
        ids=d.position_href.astype(str).str.extract(r"/positions/(\d+)(?:[/?]|$)")[0]
        d["group"]=d["group"].fillna(ids.map(catalog))
    if "position_id" in d:d["group"]=d["group"].fillna(d.position_id.astype(str).str.replace(r"\.0$","",regex=True).map(catalog))
    out={}
    for key,x in d.groupby(["gid","team"]):
        if not 18<=len(x)<=28 or x.player.duplicated().any():continue
        counts=x.group.value_counts()
        if x.group.notna().sum()<len(x)-2 or not 4<=counts.get("offensive_line",0)<=6 or counts.get("quarterback",0)!=1:continue
        if not 8<=sum(counts.get(u,0) for u in UNITS[1:])<=12:continue
        out[key]=dict(zip(x.player,x.group))
    return out


def unit_feature(history,current):
    """Expected starts lost TODAY; trailing weighted starting probability
    discounts rotations and players already displaced in earlier lineups."""
    if len(history)!=5 or any(h is None for h in history) or current is None:return None
    weights=[.85**(4-i) for i in range(5)]; total=sum(weights)
    groups=defaultdict(float)
    for w,ss in zip(weights,history):
        for p,group in ss.items():
            if group in FEATURES and p not in current:groups[group]+=w/total
    return {k:float(groups[k]) for k in FEATURES}


def unit_rows(games,rosters):
    hist={};rows=[]
    for (season,day),batch in games.groupby(["season","day"],sort=True):
        pending=[]
        for r in batch.itertuples():
            f=[]
            for t in (str(r.h),str(r.a)):
                key=(season,t);current=rosters.get((str(r.gid),t))
                f.append(unit_feature(hist.get(key,[])[-5:],current));pending.append((key,current))
            if all(x is not None for x in f):
                h,a=f; row={"gid":str(r.gid),"season":int(season),"day":day}
                for k in FEATURES:row[k+"_diff"]=h[k]-a[k];row[k+"_sum"]=h[k]+a[k]
                row["multiple_unit_changes"]=any(sum(f[i][k] for k in UNITS)>=2 for i in (0,1))
                rows.append(row)
        for key,current in pending:hist.setdefault(key,[]).append(current)
    return pd.DataFrame(rows)


def evaluate(w):
    """Never fit on 2026. If early years are sparse, use 2025 as additional
    training only, and report its usage expressly. No automatic promotion."""
    train=w.season<=2024; train_end=2024
    if train.sum()<100:train=w.season<=2025;train_end=2025
    if train.sum()<100 or (w.season>train_end).sum()<50:raise ValueError("insufficient chronological starter coverage")
    result={"train_through":train_end,"training_games":int(train.sum()),"oracle_lineup":True,"live_promotion":False,"targets":{}}
    for target,base,suffix in (("margin","pm","diff"),("total","pt","sum")):
        y=(w.hs-w.as_ if target=="margin" else w.hs+w.as_).to_numpy(); b=w[base].to_numpy()
        candidates={"score_only":b}; coefficients={}
        # Compare whether line/defense information adds to QB/skill continuity.
        for name,groups in (("qb_skill",("quarterback","skill")),("all_units",FEATURES)):
            cols=[k+"_"+suffix for k in groups]
            X=w[cols].to_numpy(float);Z=X[train]; beta=np.linalg.solve(Z.T@Z+25*np.eye(len(cols)),Z.T@(y-b)[train])
            coefficients[name]=dict(zip(cols,map(float,beta)));candidates[name]=b+X@beta
        hold={}
        for year in (2025,2026):
            if year<=train_end:continue
            for label,mask in (("all",w.season==year),("multiple_unit_changes",(w.season==year)&w.multiple_unit_changes)):
                if mask.sum():
                    hold[f"{year}_{label}"]={"n":int(mask.sum()),"models":{k:{"rmse":round(float(np.sqrt(np.mean((v[mask]-y[mask])**2))),3),"mae":round(float(np.mean(abs(v[mask]-y[mask]))),3)} for k,v in candidates.items()}}
        result["targets"][target]={"coefficients":coefficients,"holdout":hold}
    return result


def pace_rows(games,raw):
    """Walk prior games only; the last 3 versus previous 5 offensive play
    volume measures whether old season scores might be missing a pace shift."""
    from research.college_tournament import box_lookup,box_features
    boxes=box_lookup("ncaaf",raw);hist={};rows=[]
    for (season,day),batch in games.groupby(["season","day"],sort=True):
        pending=[]
        for g in batch.itertuples():
            values=[]
            for t,opp in ((str(g.h),str(g.a)),(str(g.a),str(g.h))):
                k=(season,t); prior=hist.get(k,[])[-8:]
                if len(prior)==8 and all(v is not None for v in prior):
                    last=np.array(prior[-3:]);old=np.array(prior[:-3])
                    values.append((float(last[:,0].mean()-old[:,0].mean()),float(last.sum(1).mean()-old.sum(1).mean())))
                else:values.append(None)
                x,y=boxes.get((str(g.gid),t)),boxes.get((str(g.gid),opp));v=None
                if x is not None and y is not None:
                    a,b=box_features("ncaaf",x,y,0)["pace"],box_features("ncaaf",y,x,0)["pace"]
                    if np.isfinite(a) and np.isfinite(b) and 25<=a<=130 and 25<=b<=130:v=(float(a),float(b))
                pending.append((k,v))
            if all(v is not None for v in values):
                h,a=values;rows.append({"gid":str(g.gid),"season":int(season),"day":day,"offensive_play_shift":h[0]+a[0],"combined_play_shift":(h[1]+a[1])/2})
        for k,v in pending:hist.setdefault(k,[]).append(v)
    return pd.DataFrame(rows)


def evaluate_pace(w):
    """True pregame features; fixed ridge fit through 2024, both holdouts
    retained. Assess a conservative half-sized candidate separately."""
    train=w.season<=2024
    if train.sum()<100 or any((w.season==y).sum()<50 for y in (2025,2026)):raise ValueError("insufficient prior pace coverage")
    y=(w.hs+w.as_).to_numpy();base=w.pt.to_numpy()
    X=w[["offensive_play_shift","combined_play_shift"]].to_numpy(float);Z=X[train]
    beta=np.linalg.solve(Z.T@Z+25*np.eye(2),Z.T@(y-base)[train])
    variants={"score_only":base,"pace_shift":base+X@beta,"pace_shift_half":base+.5*(X@beta)}
    return {"train_n":int(train.sum()),"oracle_lineup":False,"coefficients":list(map(float,beta)),
            "holdout":{str(year):{"n":int((w.season==year).sum()),"models":{k:{"rmse":round(float(np.sqrt(np.mean((v[w.season==year]-y[w.season==year])**2))),3),"mae":round(float(np.mean(abs(v[w.season==year]-y[w.season==year]))),3)} for k,v in variants.items()}} for year in (2025,2026)}}
