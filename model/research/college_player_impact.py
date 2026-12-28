"""Conditional lineup-impact backtest; never feeds live forecasts.
Current game's realized lineup is an ORACLE, not a pregame source. Only identity
and explicit DNP labels from that game are used, never its player production.
"""
from __future__ import annotations
import argparse
import io
import json
from pathlib import Path
import numpy as np
import pandas as pd
from college_player_context import clean_box, norm
from models import college_rating as ratings

BASE="https://github.com/sportsdataverse/sportsdataverse-data/releases/download/"
BOX=BASE+"espn_cfb_player_box/player_box_{year}.parquet"
ROSTER=BASE+"espn_cfb_game_rosters/game_rosters_{year}.parquet"
ROSTER_COLS=["game_id","team_id","athlete_id","starter","did_not_play"]


def read(url,columns=None):
    from data import http
    return pd.read_parquet(io.BytesIO(http.get(url,as_json=False,timeout=90,cache_seconds=86400)),columns=columns)


def roster_groups(raw):
    """Explicit participation only; null flags stay unknown. Reject duplicate contradictions."""
    d=raw.copy()
    for old,new in (("game_id","gid"),("team_id","team"),("athlete_id","player")):
        d[new]=pd.to_numeric(d[old],errors="coerce")
    d=d.dropna(subset=["gid","team","player"])
    for k in ("gid","team","player"): d[k]=d[k].astype(int).astype(str)
    for k in ("starter","did_not_play"):
        d[k]=d[k].astype(str).str.lower().map({"true":True,"false":False,"1":True,"0":False})
    out={}
    for k,x in d.groupby(["gid","team"]):
        if x.player.duplicated().any() or len(x)<22: continue
        dnp=x.did_not_play.dropna()
        starts=int(x.starter.eq(True).sum())
        # Provider quality gate: enough explicit records and a plausible starting
        # lineup. All-false DNP rows are not proof that everyone played.
        if len(dnp)<22 or not 16<=starts<=28 or not dnp.eq(True).any(): continue
        if x[x.starter.eq(True)].did_not_play.eq(True).any(): continue
        out[k]=dict(zip(x.loc[x.did_not_play.notna(),"player"],dnp.astype(bool)))
    return out


def roster_diagnostics(raw):
    """Show why source flags cannot support a participation inference."""
    f=raw.copy()
    for k in ("starter","did_not_play"):
        f[k]=f[k].astype(str).str.lower().map({"true":True,"false":False,"1":True,"0":False})
    g=f.groupby(["game_id","team_id"])
    starts=g.starter.agg(lambda x:int(x.eq(True).sum()))
    absent=g.did_not_play.agg(lambda x:int(x.eq(True).sum()))
    explicit=g.did_not_play.count()
    size=g.size()
    return {"raw_team_games":int(len(size)), "raw_rows":int(len(f)),
            "at_least_22_rows":int((size>=22).sum()),
            "plausible_starter_counts":int(starts.between(16,28).sum()),
            "any_explicit_dnp":int((absent>0).sum()),"at_least_22_explicit_dnp_flags":int((explicit>=22).sum()),
            "all_dnp_flags_missing":int((explicit==0).sum()),
            "usable_roster_groups":len(roster_groups(raw))}


def qb_feature(hist,current):
    """Replacement quality from prior games, using realized passer identity
    only as a historical lineup oracle. No defensive roster dependence."""
    if len(hist)<3 or current is None or current.att.sum()<5:return None
    keys=["att","pass_yds","pass_td","pass_int"]
    weighted=[]
    for i,x in enumerate(hist):
        t=x.set_index("player")[keys]*.85**(len(hist)-1-i); weighted.append(t)
    h=pd.concat(weighted).groupby(level=0).sum()
    if h.att.sum()<40:return None
    lead=str(h.att.idxmax()); actual=str(current.set_index("player").att.idxmax())
    # Realized identity only. Passing volume in the current game is never a power input.
    actual_ids=set(current.loc[current.att>0,"player"])
    share=float(h.loc[lead,"att"]/h.att.sum())
    generic=share if share>.4 and lead not in actual_ids else 0.
    def rate(p):
        if p not in h.index:return 6.5
        x=h.loc[p]; return float((x.pass_yds+20*x.pass_td-45*x.pass_int+6.5*60)/(x.att+60))
    avg=sum(float(row.att)*rate(str(p)) for p,row in h.iterrows())/float(h.att.sum())
    # Prior expectation already reflects multiple prior starts/absences.
    attempts=float(h.loc[actual,"att"]) if actual in h.index else 0.
    return {"generic":generic,"quality":rate(actual)-avg,
            "changed":actual!=lead,"small_sample":actual!=lead and attempts<40}


def qb_rows(games,boxes):
    groups={(g,t):x for (g,t),x in boxes.groupby(["gid","team"])}
    hist={}; rows=[]
    for (season,day),batch in games.groupby(["season","day"],sort=True):
        pending=[]
        for r in batch.itertuples():
            data=[]
            for t in (str(r.h),str(r.a)):
                key=(int(season),t); current=groups.get((str(r.gid),t))
                data.append(qb_feature(hist.get(key,[])[-5:],current))
                pending.append((key,current))
            if all(x is not None for x in data):
                h,a=data; rows.append({"gid":str(r.gid),"season":int(season),"day":day,
                  "generic_diff":h["generic"]-a["generic"],"generic_sum":h["generic"]+a["generic"],
                  "quality_diff":h["quality"]-a["quality"],"quality_sum":h["quality"]+a["quality"],
                  "qb_changed":h["changed"] or a["changed"],"small_sample":h["small_sample"] or a["small_sample"]})
        for key,current in pending:
            if current is None:hist[key]=[]
            else:hist.setdefault(key,[]).append(current)
    return pd.DataFrame(rows)


def qb_evaluate(w):
    """Independent QB-only study; all matching holdout games retained."""
    train=(w.season<=2024).to_numpy()
    if train.sum()<100:raise ValueError("fewer than 100 QB training matches")
    result={"oracle_lineup":True,"train_n":int(train.sum()),"targets":{}}
    for name,k,sign,coefficient in (("margin","pm","diff",-3.85),("total","pt","sum",-2.1)):
        y=(w.hs-w.as_ if name=="margin" else w.hs+w.as_).to_numpy()
        base=w[k].to_numpy(); g=w["generic_"+sign].to_numpy(); x=w["quality_"+sign].to_numpy()
        generic=base+coefficient*g
        # Fixed ridge penalty, trained only through 2024; separate alternatives.
        variations={"no_qb_adjustment":base,"generic_absence":generic}; fit={}
        for key,anchor,columns in (("replacement_only",base,[x]),("generic_plus_replacement",generic,[x]),
                                    ("replacement_and_refit_absence",base,[x,g])):
            X=np.column_stack(columns); Z=X[train]; beta=np.linalg.solve(Z.T@Z+10*np.eye(X.shape[1]),Z.T@(y-anchor)[train])
            variations[key]=anchor+X@beta;fit[key]=[float(v) for v in beta]
        result["targets"][name]={"coefficients":fit,"holdout":{}}
        for year in (2025,2026):
            for group,condition in (("all",w.season==year),("qb_changed",(w.season==year)&w.qb_changed),
                ("inexperienced_replacement",(w.season==year)&w.small_sample)):
                ix=condition.to_numpy();n=int(ix.sum())
                if n:
                    result["targets"][name]["holdout"][f"{year}_{group}"]={"n":n,"models":{
                        key:{"rmse":round(float(np.sqrt(np.mean((v[ix]-y[ix])**2))),3),
                             "mae":round(float(np.mean(abs(v[ix]-y[ix]))),3)} for key,v in variations.items()}}
    return result


def team_features(hist, current, roster, past_rosters):
    """hist contains only preceding team game boxes, oldest first.
    Current box is used solely to identify the primary passer (oracle proxy).
    Defensive role derived from earlier recorded production, not future roster.
    """
    if len(hist)<4 or current is None or not roster:return None
    weights=np.array([.85**(len(hist)-1-i) for i in range(len(hist))])
    weighted=[]
    for w,x in zip(weights,hist):
        y=x.copy(); y["w"]=w
        for k in ("att","pass_yds","pass_td","pass_int","tackles","sacks","tfl","pd","hurries","def_int","rush_yds","rec_yds"):
            y[k]=y[k]*w
        weighted.append(y)
    h=pd.concat(weighted).groupby("player").sum(numeric_only=True)
    if h.att.sum()<20 or current.att.sum()<5:return None
    lead=str(h.att.idxmax()); actual=str(current.set_index("player").att.idxmax())
    if lead not in roster or actual not in roster or roster[actual]:return None
    share=float(h.loc[lead,"att"]/h.att.sum())
    # The old QB heuristic only credits an explicit new missing regular QB.
    old_qb=share if share>.4 and roster[lead] else 0.
    # Shrunk passing quality (yards + 20/TD -45/INT per attempt), BEFORE game.
    def quality(p):
        if p not in h.index:return 6.5
        x=h.loc[p]; return float((x.pass_yds+20*x.pass_td-45*x.pass_int+6.5*60)/(x.att+60))
    avg=sum(float(x.att)*quality(str(p)) for p,x in h.iterrows())/float(h.att.sum())
    qb_quality=quality(actual)-avg
    # Skill proxy, same legacy yardage family, only explicit DNP.
    skill=(h.rush_yds.clip(lower=0)+h.rec_yds.clip(lower=0)).where(h.att<5,0)
    if not skill.sum():return None
    top=skill.nlargest(6)
    if not all(str(p) in roster for p in top.index):return None
    legacy_skill=float(sum(v for p,v in top.items() if roster[str(p)])/skill.sum())
    # Measure defensive production again relative to what prior team ratings
    # have already seen. No row/no tackle does NOT indicate an absence.
    defense=h.tackles+2*h.sacks+h.tfl+h.pd+.5*h.hurries+2*h.def_int
    top=defense[defense>0].nlargest(14)
    if len(top)<8 or top.sum()<=0:return None
    known=0.; delta=0.; new_count=0
    for p,v in top.items():
        p=str(p)
        if p not in roster:continue
        observed=[(w,r[p]) for w,r in zip(weights,past_rosters) if r and p in r]
        if len(observed)<3:continue
        prior=sum(w*absent for w,absent in observed)/sum(w for w,_ in observed)
        known+=float(v); delta+=float(v)*(float(roster[p])-prior)
        if roster[p] and prior<.25:new_count+=1
    if known/float(top.sum())<.8:return None
    return {"legacy_qb":old_qb,"legacy_skill":legacy_skill,"qb_quality":qb_quality,
            "defense_delta":delta/float(top.sum()),"new_defenders":new_count,
            "replacement_attempts":float(h.loc[actual,"att"]) if actual in h.index else 0.,
            "coverage":known/float(top.sum())}


def feature_rows(games, boxes, rosters):
    groups={(g,t):x for (g,t),x in boxes.groupby(["gid","team"])}
    hist={}; prior_rosters={}; rows=[]; counters={"games":len(games),"both_rosters":0,"eligible":0}
    for (season,day),batch in games.groupby(["season","day"],sort=True):
        pending=[]
        for r in batch.itertuples():
            sides=[(str(r.gid),str(t)) for t in (r.h,r.a)]
            if all(k in rosters for k in sides): counters["both_rosters"]+=1
            f=[]
            for k in sides:
                key=(int(season),k[1]); old=hist.get(key,[]); pr=prior_rosters.get(key,[])
                cur=groups.get(k); rr=rosters.get(k)
                f.append(team_features(old[-5:],cur,rr,pr[-5:]))
                # Box feed may be missing; reset the trailing window rather than
                # silently skipping gaps and claiming a five-game history.
                pending.append((key,cur,rr))
            if all(x is not None for x in f):
                h,a=f; row={"gid":str(r.gid),"season":int(season),"day":day}
                for x in ("legacy_qb","legacy_skill","qb_quality","defense_delta","new_defenders"):
                    row[x+"_diff"]=h[x]-a[x];row[x+"_sum"]=h[x]+a[x]
                row["replacement_changed"]=bool(h["legacy_qb"] or a["legacy_qb"] or abs(h["qb_quality"])>.05 or abs(a["qb_quality"])>.05)
                row["defensive_absence"]=bool(h["new_defenders"] or a["new_defenders"])
                rows.append(row);counters["eligible"]+=1
        # No outcome or player statistics from an earlier same-day game used.
        for key,cur,rr in pending:
            if cur is None: hist[key]=[];prior_rosters[key]=[]
            else:
                hist.setdefault(key,[]).append(cur);prior_rosters.setdefault(key,[]).append(rr)
    return pd.DataFrame(rows),counters


def evaluate(w):
    """Train <=2024; 2025 and 2026 reported separately, identical matched games.
    No promotion decision based solely on retrospective actual-lineup information.
    """
    result={}; tr=w[w.season<=2024]
    if len(tr)<100:raise ValueError("fewer than 100 matched training games; no fit")
    for target,base,sign in (("margin","pm","diff"),("total","pt","sum")):
        y=(w.hs-w.as_) if target=="margin" else (w.hs+w.as_)
        legacy=(w.pm-3.85*w.legacy_qb_diff-8*w.legacy_skill_diff if target=="margin" else
                w.pt-2.1*w.legacy_qb_sum-7.8*(w.legacy_skill_sum-.107).clip(lower=0))
        outcome=y.to_numpy(); base_values=w[base].to_numpy(); legacy=legacy.to_numpy()
        candidates={"score_only":base_values,"legacy_proxy":legacy}
        features={"replacement_qb":[f"qb_quality_{sign}"],"defense":[f"defense_delta_{sign}"],
                  "combined":[f"qb_quality_{sign}",f"defense_delta_{sign}",f"new_defenders_{sign}"]}
        coeff={}
        mask=(w.season<=2024).to_numpy()
        for name,cols in features.items():
            X=w[cols].to_numpy(float); Z=X[mask]; residual=(outcome-legacy)[mask]
            b=np.linalg.solve(Z.T@Z+np.eye(len(cols))*10.,Z.T@residual)
            coeff[name]=dict(zip(cols,map(float,b)));candidates[name]=legacy+X@b
        report={"coefficients":coeff,"holdout":{}}
        for year in (2025,2026):
            for sub,sel in (("all",w.season==year),("qb_change",(w.season==year)&w.replacement_changed),
                            ("defensive_absence",(w.season==year)&w.defensive_absence)):
                mask=sel.to_numpy(); n=int(mask.sum())
                if not n:continue
                report["holdout"][f"{year}_{sub}"]={"n":n,"models":{k:{
                    "rmse":round(float(np.sqrt(np.mean((p[mask]-outcome[mask])**2))),3),
                    "mae":round(float(np.mean(abs(p[mask]-outcome[mask]))),3)} for k,p in candidates.items()}}
        result[target]=report
    return result


def main():
    p=argparse.ArgumentParser();p.add_argument("--first",type=int,default=2019);p.add_argument("--last",type=int,default=2026)
    p.add_argument("--output",type=Path,required=True);args=p.parse_args()
    schedules=[]; features=[]; qb_features=[]; unit_features=[]; pace_features=[]; coverage={}; position_cache={}
    for year in range(args.first,args.last+1):
        print("Loading historical player and roster data",year,flush=True)
        schedule=ratings.tidy("ncaaf",ratings.read("ncaaf",year));schedules.append(schedule)
        try:
            raw=read(BOX.format(year=year))
            schema={norm(c) for c in raw.columns}
            required=[("passingYards",),("passingTouchdowns",),("interceptions",),("totalTackles",),("sacks",),("tacklesForLoss",),("passesDefended",),("rushingYards",),("receivingYards",),
                      ("completions/passingAttempts","completion_attempts","completions_attempts","passing_attempts","pass_attempts")]
            if any(not schema.intersection(norm(x) for x in opts) for opts in required):
                raise ValueError("missing required football production fields")
            b=clean_box(raw)
            q=qb_rows(schedule,b);coverage[str(year)]={"qb_matches":len(q)}
            if not q.empty:qb_features.append(q)
            try:
                rr=read(ROSTER.format(year=year),ROSTER_COLS); r=roster_groups(rr)
                f,c=feature_rows(schedule,b,r);coverage[str(year)].update(c);coverage[str(year)]["roster_diagnostics"]=roster_diagnostics(rr)
                if not f.empty:features.append(f)
                # Independent starting-lineup study: usable even when every
                # did_not_play flag is false. Position dictionary is explicit.
                try:
                    import pyarrow.parquet as pq
                    from data import http
                    from research.college_unit_impact import position_catalog,starter_groups,unit_rows
                    path=io.BytesIO(http.get(ROSTER.format(year=year),as_json=False,timeout=90,cache_seconds=86400))
                    pf=pq.ParquetFile(path)
                    cols=[c for c in ["game_id","team_id","athlete_id","starter","position_href","position_abbreviation","position_id"] if c in pf.schema_arrow.names]
                    pos=pf.read(columns=cols).to_pandas()
                    if coverage[str(year)]["roster_diagnostics"]["plausible_starter_counts"]>=40:
                        if not position_cache:position_cache=position_catalog(pos)
                        starters=starter_groups(pos,position_cache)
                        uf=unit_rows(schedule,starters)
                        coverage[str(year)]["starter_position_groups"]=len(starters)
                        coverage[str(year)]["starter_continuity_matches"]=len(uf)
                        if not uf.empty:unit_features.append(uf)
                    else:coverage[str(year)]["starter_continuity_matches"]=0
                except Exception as e:coverage[str(year)]["starter_continuity_error"]=str(e)
            except Exception as e:
                coverage[str(year)]["roster_error"]=str(e);print("Roster study unavailable",year,repr(e),flush=True)
        except Exception as e:
            coverage[str(year)]={"error":str(e)}; print("Roster research unavailable",year,repr(e),flush=True)
        try:
            from research.college_unit_impact import pace_rows
            from data import http
            team_box=pd.read_csv(io.BytesIO(http.get(BASE+f"espn_cfb_team_box/team_box_{year}.csv",as_json=False,cache_seconds=86400)),low_memory=False)
            pf=pace_rows(schedule,team_box)
            coverage[str(year)]["pace_matches"]=len(pf)
            if not pf.empty:pace_features.append(pf)
        except Exception as e:coverage[str(year)]["pace_error"]=str(e)
    result={"research_only":True,"oracle_lineup":True,"live_promotion":False,
            "note":"Realized primary passer and explicit DNP are retrospective, not proof of a pregame report. No market features.",
            "coverage":coverage}
    if features or qb_features or unit_features or pace_features: walk,_=ratings.walk("ncaaf",pd.concat(schedules,ignore_index=True))
    if qb_features:
        qw=walk.merge(pd.concat(qb_features),on=["gid","season","day"],validate="one_to_one");qw=qw[qw.own].reset_index(drop=True)
        try: result["qb_evaluation"]=qb_evaluate(qw)
        except ValueError as e:result["qb_evaluation_unavailable"]=str(e)
    if features:
        w=walk.merge(pd.concat(features),on=["gid","season","day"],validate="one_to_one")
        w=w[w.own].reset_index(drop=True)
        try:result["evaluation"]=evaluate(w)
        except ValueError as e:result["evaluation_unavailable"]=str(e)
    else:result["evaluation_unavailable"]="No valid roster/box join"
    if unit_features:
        from research.college_unit_impact import evaluate as evaluate_units
        uw=walk.merge(pd.concat(unit_features),on=["gid","season","day"],validate="one_to_one")
        uw=uw[uw.own].reset_index(drop=True)
        try:result["starter_continuity_evaluation"]=evaluate_units(uw)
        except ValueError as e:result["starter_continuity_unavailable"]=str(e)
    else:result["starter_continuity_unavailable"]="No valid position-group starter histories"
    if pace_features:
        from research.college_unit_impact import evaluate_pace
        pw=walk.merge(pd.concat(pace_features),on=["gid","season","day"],validate="one_to_one")
        try:result["pace_shift_evaluation"]=evaluate_pace(pw[pw.own].reset_index(drop=True))
        except ValueError as e:result["pace_shift_unavailable"]=str(e)
    else:result["pace_shift_unavailable"]="No valid pace histories"
    args.output.parent.mkdir(parents=True,exist_ok=True);args.output.write_text(json.dumps(result,indent=2,allow_nan=False)+"\n")
    print(json.dumps(result,indent=2))

if __name__=="__main__":main()
