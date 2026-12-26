"""Research-only, chronological college forecast tournament. Never writes live weights."""
from __future__ import annotations
import argparse
from collections import defaultdict
import json
import re
from pathlib import Path
from math import erf, sqrt
import numpy as np
import pandas as pd

BASE = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/"
BOX = {"ncaaf": BASE+"espn_cfb_team_box/team_box_{season}.csv",
       "ncaab": BASE+"espn_mens_college_basketball_team_boxscores/team_box_{season}.csv"}
GROUPS = {"efficiency": ["eff", "pass", "rush", "efg", "orb", "ft"],
          "pace": ["pace"], "turnovers": ["to"], "context": ["rest", "neutral"]}
FIRST = {"ncaaf": 2021, "ncaab": 2021}
TRAIN_END, DEV = 2024, 2025

def number(row, key):
    return pd.to_numeric(row.get(key, np.nan), errors="coerce")

def box_features(sport, row, opp, score):
    """Only called when updating completed prior-day games."""
    def ratio(a,b): return float(a/b) if pd.notna(a) and pd.notna(b) and b>0 else np.nan
    if sport=="ncaaf":
        # ESPN archives can present completions/attempts as either 18/29 or 18-29.
        pa=number(row,"passing_attempts")
        if pd.isna(pa): pa=number(row,"pass_attempts")
        if pd.isna(pa):
            match=re.search(r"^\s*\d+\s*[/–-]\s*(\d+)\s*$",str(row.get("completion_attempts","")))
            pa=float(match.group(1)) if match else np.nan
        rush=number(row,"rushing_attempts"); plays=pa+rush
        py=number(row,"net_passing_yards")
        if pd.isna(py): py=number(row,"passing_yards")
        ry=number(row,"rushing_yards"); yards=number(row,"total_yards")
        if pd.isna(yards): yards=py+ry
        p_eff=ratio(py,pa); r_eff=ratio(ry,rush)
        if pd.isna(p_eff): p_eff=number(row,"yards_per_pass")
        if pd.isna(r_eff): r_eff=number(row,"yards_per_rush_attempt")
        return dict(eff=ratio(yards,plays),pace=plays,pass_=p_eff,rush=r_eff,
                    to=ratio(number(row,"turnovers"),plays))
    fga=number(row,"field_goals_attempted"); fta=number(row,"free_throws_attempted")
    orb=number(row,"offensive_rebounds"); to=number(row,"total_turnovers")
    if pd.isna(to): to=number(row,"turnovers")
    poss=fga+0.44*fta-orb+to
    return dict(eff=ratio(score,poss), pace=poss,
                efg=ratio(number(row,"field_goals_made")+.5*number(row,"three_point_field_goals_made"),fga),
                orb=ratio(orb,orb+number(opp,"defensive_rebounds")), ft=ratio(fta,fga), to=ratio(to,poss))

def idstr(x):
    return str(x).removesuffix(".0")

def box_lookup(sport, raw):
    # Normalize camelCase archive field names without overwriting canonical fields.
    canonical=lambda c: re.sub(r"(?<=[a-z0-9])(?=[A-Z])","_",str(c)).lower()
    rename={c:canonical(c) for c in raw if canonical(c)!=c and canonical(c) not in raw}
    raw=raw.rename(columns=rename)
    cols={"game_id","team_id"}
    if not cols<=set(raw): raise ValueError(f"{sport}: absent box ID columns: {cols-set(raw)}")
    raw=raw.dropna(subset=list(cols)).copy()
    raw["game_id"]=raw.game_id.map(idstr); raw["team_id"]=raw.team_id.map(idstr)
    raw=raw.drop_duplicates(["game_id","team_id"],keep=False)
    return {(r["game_id"],r["team_id"]):r for r in raw.to_dict("records")}

class History:
    """Shrunk, decaying offense and allowed-stat histories; no same-day updates."""
    def __init__(self):
        self.sums=defaultdict(float); self.count=defaultdict(float); self.last={}
    def mean(self, key, fallback=0., shrink=0.):
        n=self.count[key]
        return (self.sums[key]+shrink*fallback)/(n+shrink) if n+shrink else fallback
    def add(self,key,value):
        if not np.isfinite(value): return
        self.sums[key]=.94*self.sums[key]+value; self.count[key]=.94*self.count[key]+1
    def season(self):
        for k in list(self.count):
            self.count[k]*=.35; self.sums[k]*=.35
        self.last.clear()
    def get(self,team,side,stat):
        league=self.mean(("league",stat))
        return self.mean((team,side,stat),league,4.)
    def features(self,h,a,day,neutral,stats):
        out={"context_rest_diff": self.rest(h,day)-self.rest(a,day),"context_neutral":float(neutral)}
        for stat in stats:
            group=next((g for g,v in GROUPS.items() if stat.removesuffix("_") in v),"efficiency")
            # Offensive strength and defensive allowance are distinct, relative to league.
            league=self.mean(("league",stat))
            ho,ao=self.get(h,"off",stat),self.get(a,"off",stat)
            hd,ad=self.get(h,"def",stat),self.get(a,"def",stat)
            pre=f"{group}_{stat}"
            out[pre+"_offdiff"]=ho-ao
            out[pre+"_defdiff"]=ad-hd
            out[pre+"_offsum"]=ho+ao-2*league
            out[pre+"_defsum"]=hd+ad-2*league
        return out
    def rest(self,t,day):
        return min(14,(pd.Timestamp(day)-self.last[t]).days) if t in self.last else 7
    def update(self,team,opp,stats,day):
        for k,v in stats.items():
            if pd.notna(v) and np.isfinite(v):
                league=self.mean(("league",k),v)
                # Opponent adjustments were frozen before incorporating this game/day.
                yield (team,"off",k),v-(self.get(opp,"def",k)-league) if self.count[("league",k)] else v
                yield (opp,"def",k),v-(self.get(team,"off",k)-league) if self.count[("league",k)] else v
                yield ("league",k),v

def build_features(sport,games,boxes,audit=None):
    hist=History(); rows=[]; matched=0; valid=defaultdict(int); available=defaultdict(int)
    stats=["eff","pace","pass_","rush","to"] if sport=="ncaaf" else ["eff","pace","efg","orb","ft","to"]
    for season,sg in games.sort_values(["season","day","gid"]).groupby("season"):
        hist.season()
        for day,dg in sg.groupby("day"):
            pending=[]; played=set()
            for r in dg.itertuples(index=False):
                h,a=idstr(r.h),idstr(r.a); gid=idstr(r.gid)
                rows.append({"gid":gid,**hist.features(h,a,day,r.neutral,stats),
                             "box_history":min(hist.count[(h,"off","eff")],hist.count[(a,"off","eff")])})
                hb,ab=boxes.get((gid,h)),boxes.get((gid,a))
                if hb is not None and ab is not None:
                    matched+=1
                    hf=box_features(sport,hb,ab,r.hs); af=box_features(sport,ab,hb,r.as_)
                    for values in (hf,af):
                        for k,v in values.items():
                            key=(str(season),k); available[key]+=1
                            if pd.notna(v) and np.isfinite(v): valid[key]+=1
                    pending+=list(hist.update(h,a,hf,day)); pending+=list(hist.update(a,h,af,day))
                played.update((h,a))
            for key,value in pending: hist.add(key,value)
            for t in played: hist.last[t]=pd.Timestamp(day)
    if audit is not None:
        audit["stat_coverage_by_season"]={s:{k:{"valid":valid[(s,k)],"rows":n,"fraction":round(valid[(s,k)]/n,4)}
                                           for (ss,k),n in available.items() if s==ss}
                                          for s in sorted({s for s,k in available})}
    return pd.DataFrame(rows),matched

def ridge(train, dev, test, cols, target, base, lam):
    x=train[cols].to_numpy(float); mu=x.mean(0); sd=x.std(0); sd[sd<1e-8]=1.
    z=(x-mu)/sd; y=(train[target]-train[base]).to_numpy(float)
    bias=y.mean()
    coef=np.linalg.solve(z.T@z+np.eye(z.shape[1])*lam*len(z),z.T@(y-bias))
    def predict(d): return d[base].to_numpy(float)+bias+((d[cols].to_numpy(float)-mu)/sd)@coef
    return predict(dev),predict(test)

def mse(y,p): return float(np.mean((np.asarray(y)-np.asarray(p))**2))
def metrics(y,p):
    y,p=np.asarray(y),np.asarray(p)
    return {"n":len(y),"rmse":round(sqrt(mse(y,p)),4),"mae":round(float(np.mean(abs(y-p))),4),
            "bias":round(float(np.mean(p-y)),4)}

def paired_ci(day,y,p,base):
    # Cluster by calendar week to preserve some schedule/team dependence.
    loss=(np.asarray(y)-np.asarray(base))**2-(np.asarray(y)-np.asarray(p))**2
    blocks=pd.DataFrame({"day":pd.to_datetime(np.asarray(day)).to_period("W"),"loss":loss}).groupby("day").loss.agg(["sum","count"])
    if len(blocks)<5: return None
    rng=np.random.default_rng(417); idx=rng.integers(0,len(blocks),(1000,len(blocks)))
    means=blocks["sum"].to_numpy()[idx].sum(1)/blocks["count"].to_numpy()[idx].sum(1)
    return [round(float(v),4) for v in np.percentile(means,[2.5,97.5])]

def league_tournament(d,target,base,external_cols=()):
    train=d[d.season<=TRAIN_END]; dev=d[d.season==DEV]; test=d[d.season>DEV]
    if min(len(train),len(dev),len(test))<50: raise ValueError("insufficient chronological data")
    y=dev[target]; ref=test[base].to_numpy(); candidates={"score_only":(dev[base].to_numpy(),ref,{})}
    for group in [*GROUPS,"all"]:
        cols=[c for c in d if any(c.startswith(g+"_") for g in (GROUPS if group=="all" else [group]))]
        cols=[c for c in cols if train[c].std()>1e-8]
        if not cols: continue
        best=None
        for lam in (.01,.1,1.):
            dp,tp=ridge(train,dev,test,cols,target,base,lam)
            for w in (.25,.5,.75,1.):
                dv=dev[base].to_numpy()+w*(dp-dev[base].to_numpy()); tv=ref+w*(tp-ref)
                err=mse(y,dv)
                if best is None or err<best[0]: best=(err,dv,tv,{"ridge":lam,"adjustment_weight":w,"features":cols})
        candidates[group]=best[1:]
    best_name=min(candidates,key=lambda k:mse(y,candidates[k][0]))
    records={}
    for name,(dp,tp,settings) in candidates.items():
        records[name]={"settings":settings,"validation":metrics(y,dp),"holdout":metrics(test[target],tp),
                       "holdout_mse_gain_ci":paired_ci(test.day,test[target],tp,ref)}
    result={"train_n":len(train),"validation_n":len(dev),"holdout_n":len(test),"validation_winner":best_name,"candidates":records}
    # Compare market/open and external projections only on their exact common cohort.
    # Choose weights on validation, never on holdout. Closing is reference only.
    market={}
    for col in external_cols:
        dp,tp,_=candidates[best_name]
        dv=dev[col].notna().to_numpy(); tv=test[col].notna().to_numpy()
        if dv.sum()<50 or tv.sum()<50:
            market[col]={"validation_n":int(dv.sum()),"holdout_n":int(tv.sum()),"status":"insufficient"}; continue
        yd=y.to_numpy()[dv]; yt=test[target].to_numpy()[tv]; md=dev[col].to_numpy()[dv]; mt=test[col].to_numpy()[tv]
        w=min(np.linspace(0,1,21),key=lambda w:mse(yd,w*dp[dv]+(1-w)*md))
        blend=w*tp[tv]+(1-w)*mt
        item={"model_weight":float(w),"validation_n":int(dv.sum()),"holdout_n":int(tv.sum()),
              "reference":metrics(yt,mt),"score_only":metrics(yt,ref[tv]),"challenger":metrics(yt,tp[tv]),
              "blend":metrics(yt,blend),"blend_mse_gain_vs_reference_ci":paired_ci(test.day[tv],yt,blend,mt)}
        close={"om":"cm","ot":"ct"}.get(col)
        if close and close in test:
            cv=tv & test[close].notna().to_numpy()
            if cv.any():
                cy=test[target].to_numpy()[cv]; co=test[col].to_numpy()[cv]; cl=test[close].to_numpy()[cv]
                item["close_comparison"]={"opening":metrics(cy,co),"closing":metrics(cy,cl),
                    "challenger":metrics(cy,tp[cv]),"blend":metrics(cy,w*tp[cv]+(1-w)*co)}
        market[col]=item
    result["reference_comparisons"]=market
    return result

def ensemble_tournament(d,target,base,opening):
    from research.ensemble import combine
    # Candidate hyperparameters use first half of validation; weights and clusters use second.
    d=d.sort_values(["day","gid"]).copy(); d["_zero"]=0.
    train=d[d.season<=TRAIN_END]; dev=d[d.season==DEV]; test=d[d.season>DEV]
    days=sorted(dev.day.unique()); cutoff=days[len(days)//2]
    tune=dev[dev.day<cutoff]; weight=dev[dev.day>=cutoff]
    if min(len(train),len(tune),len(weight),len(test))<30: raise ValueError("insufficient ensemble splits")
    future=pd.concat([weight,test]); n=len(weight)
    wd={"score_only":weight[base].to_numpy()}; td={"score_only":test[base].to_numpy()}
    chosen={}; active={}
    for group in [*GROUPS,"all","direct_box","player","direct_player"]:
        groups=list(GROUPS) if group in ("all","direct_box") else ["player"] if group=="direct_player" else [group]
        cols=[c for c in train if any(c.startswith(g+"_") for g in groups) and train[c].std()>1e-8]
        active[group]=cols
        if not cols or (group=="direct_box" and not any(c.startswith("efficiency_") for c in cols)): continue
        is_player=group in ("player","direct_player")
        if is_player:
            if "player_history_min" not in train or (train.player_history_min>=2).sum()<100 or (tune.player_history_min>=2).sum()<30: continue
            fit_train=train[train.player_history_min>=2]
        else: fit_train=train
        anchor="_zero" if group in ("direct_box","direct_player") else base
        best=None
        for lam in (.01,.1,1.):
            vp,fp=ridge(fit_train,tune,future,cols,target,anchor,lam)
            for a in ((1.,) if group in ("direct_box","direct_player") else (.25,.5,.75,1.)):
                v=tune[anchor].to_numpy()+a*(vp-tune[anchor].to_numpy())
                f=future[anchor].to_numpy()+a*(fp-future[anchor].to_numpy())
                if is_player:
                    v=np.where(tune.player_history_min>=2,v,tune[base].to_numpy())
                    f=np.where(future.player_history_min>=2,f,future[base].to_numpy())
                err=mse(tune[target],v)
                if best is None or err<best[0]: best=(err,f,{"ridge":lam,"adjustment_weight":a})
        wd[group]=best[1][:n]; td[group]=best[1][n:]; chosen[group]=best[2]
    report,rows,validation_pred=combine(wd,td,weight[target],test[target],test.day,paired_ci)
    report.update({"tuning_n":len(tune),"weight_validation_n":len(weight),"holdout_n":len(test),
                   "weight_validation_starts":str(cutoff),"candidate_settings":chosen,"active_features":active})
    if "player" in wd or "direct_player" in wd:
        no_player={k:v for k,v in wd.items() if k not in ("player","direct_player")}
        no_player_test={k:td[k] for k in no_player}
        without,old_rows,_=combine(no_player,no_player_test,weight[target],test[target],test.day,paired_ci)
        old=old_rows.ensemble.to_numpy(); p=rows.ensemble.to_numpy()
        report["player_ablation"]={"without_players":metrics(test[target],old),"with_players":metrics(test[target],p),
                                     "mse_gain_ci":paired_ci(test.day,test[target],p,old)}
        rows["ensemble_without_players"]=old
        rows["player_history_min"]=test.player_history_min.to_numpy()
    # FPI is independent of the internal score-based models. Keep a separate combined forecast on matched games only.
    if target=="margin" and "fpi_margin" in d:
        vp=weight.fpi_margin.to_numpy(); tp=test.fpi_margin.to_numpy()
        vm=np.isfinite(vp); tm=np.isfinite(tp)
        rows["fpi_margin"]=tp
        rows["fpi_as_of"]=test.fpi_as_of.to_numpy()
        report["fpi_comparison"]={"validation_n":int(vm.sum()),"holdout_n":int(tm.sum())}
        if vm.sum()>=30 and tm.sum()>=30:
            p=rows.ensemble.to_numpy(); y=test[target].to_numpy()[tm]
            a=min(np.linspace(0,1,21),key=lambda w:mse(weight[target].to_numpy()[vm],w*validation_pred[vm]+(1-w)*vp[vm]))
            blend=a*p[tm]+(1-a)*tp[tm]
            rows["ensemble_with_fpi"]=np.where(tm,a*p+(1-a)*tp,np.nan)
            report["fpi_comparison"].update({"internal_weight":float(a),"fpi_weight":float(1-a),
                "internal":metrics(y,p[tm]),"fpi":metrics(y,tp[tm]),"blend":metrics(y,blend),
                "gain_vs_internal_ci":paired_ci(test.day[tm],y,blend,p[tm]),
                "gain_vs_fpi_ci":paired_ci(test.day[tm],y,blend,tp[tm])})
            if opening in test:
                mm=tm & test[opening].notna().to_numpy()
                if mm.any():
                    yy=test[target].to_numpy()[mm]
                    report["fpi_comparison"]["market_open_common_cohort"]={"opening":metrics(yy,test[opening].to_numpy()[mm]),
                        "fpi":metrics(yy,tp[mm]),"blend":metrics(yy,a*p[mm]+(1-a)*tp[mm])}
    rows.insert(0,"gid",test.gid.to_numpy()); rows.insert(1,"day",test.day.to_numpy())
    rows["actual"]=test[target].to_numpy()
    if opening in d:
        vp=weight[opening].to_numpy(); tp=test[opening].to_numpy()
        vm=np.isfinite(vp); tm=np.isfinite(tp)
        rows["market_open"]=tp; cl={"om":"cm","ot":"ct"}[opening]
        if cl in test: rows["market_close"]=test[cl].to_numpy()
        if vm.sum()>=30 and tm.sum()>=30:
            p=rows.ensemble.to_numpy()
            a=min(np.linspace(0,1,21),key=lambda w:mse(weight[target].to_numpy()[vm],w*validation_pred[vm]+(1-w)*vp[vm]))
            blend=a*p[tm]+(1-a)*tp[tm]; y=test[target].to_numpy()[tm]
            rows["ensemble_market_gap"]=p-tp
            rows["market_blend"]=np.where(tm,a*p+(1-a)*tp,np.nan)
            report["market_comparison"]={"model_weight":float(a),"n":int(tm.sum()),"opening":metrics(y,tp[tm]),
                "independent_ensemble":metrics(y,p[tm]),"blend":metrics(y,blend),
                "blend_gain_vs_open_ci":paired_ci(test.day[tm],y,blend,tp[tm])}
            if cl in test:
                cm=tm & test[cl].notna().to_numpy(); yy=test[target].to_numpy()[cm]
                if cm.any():
                    report["market_comparison"]["closing_common_cohort"]={"closing":metrics(yy,test[cl].to_numpy()[cm]),
                        "opening":metrics(yy,tp[cm]),"blend":metrics(yy,a*p[cm]+(1-a)*tp[cm])}
    return report,rows

def attach_external(d,path):
    """Optional timestamped, independent historical forecasts, one row/source/game."""
    e=pd.read_csv(path,dtype={"gid":str}); required={"source","gid","as_of","pm","pt"}
    if not required<=set(e): raise ValueError("external CSV requires "+str(sorted(required)))
    e["as_of"]=pd.to_datetime(e.as_of,utc=True,errors="coerce")
    e=e.merge(d[["gid","start"]],on="gid",how="inner")
    # All forecasts must be from before the same local-day cutoff as the internal model.
    cutoff=e.start.dt.tz_convert("America/New_York").dt.normalize()
    e=e[e.as_of<cutoff].sort_values("as_of").drop_duplicates(["source","gid"],keep="last")
    for i,(source,rows) in enumerate(e.groupby("source")):
        for target in ("pm","pt"):
            col=f"external_{i}_{target}"
            d=d.merge(rows[["gid",target]].rename(columns={target:col}),on="gid",how="left")
            d[col]=pd.to_numeric(d[col],errors="coerce")
    return d,{f"external_{i}":str(s) for i,s in enumerate(sorted(e.source.unique()))}

def attach_market(sport,d):
    from research import college_study as S
    from data import multibook_free as M
    # Reuse the existing archive parser, restricted to validation/holdout dates.
    if sport=="ncaaf":
        urls=[f"{M.BASE}/ncaaf?bookIds={M.REQUEST_IDS}&period=game&season={y}&seasonType={t}&week={k}&division=FBS" for y in sorted(d[d.season>=DEV].season.unique()) for t,weeks in (("reg",range(0,17)),("post",range(1,4))) for k in weeks]
    else:
        urls=[f"{M.BASE}/ncaab?bookIds={M.REQUEST_IDS}&period=game&division=D1&date={day.replace('-','')}" for day in sorted(d[d.season>=DEV].day.unique())]
    l=S.lines(sport,urls)
    if l.empty: return d,0
    a=d[["gid","start","hn","an"]].copy(); a["hk"]=a.hn.map(S.nm); a["ak"]=a.an.map(S.nm)
    l["start"]=pd.to_datetime(l.start,utc=True)
    j=a.merge(l,on=["hk","ak"],suffixes=("","_line")); j=j[(j.start-j.start_line).abs()<=pd.Timedelta(hours=6)]
    # Reject ambiguous mappings rather than pick whichever line looks closest.
    j=j[~j.gid.duplicated(keep=False)&~j.id.duplicated(keep=False)].copy(); j["om"]=-j.os; j["cm"]=-j.cs
    return d.merge(j[["gid","om","cm","ot","ct"]],on="gid",how="left"),len(j)

def main():
    from models import college_rating as C
    p=argparse.ArgumentParser(); p.add_argument("--sport",required=True,choices=BOX)
    p.add_argument("--last",type=int,required=True); p.add_argument("--output",required=True)
    p.add_argument("--market",action="store_true"); p.add_argument("--external"); p.add_argument("--players",action="store_true"); p.add_argument("--fpi",action="store_true"); args=p.parse_args()
    sport=args.sport; games=[]; boxes={}; coverage={}
    for season in range(FIRST[sport],args.last+1):
        print("loading",sport,season,flush=True)
        g=C.tidy(sport,pd.read_csv(C.FILES[sport].format(season=season),low_memory=False)); games.append(g)
        b=pd.read_csv(BOX[sport].format(season=season),low_memory=False)
        boxes.update(box_lookup(sport,b)); coverage[str(season)]={"games":len(g),"box_rows":len(b),"box_columns":list(b.columns)}
    g=pd.concat(games,ignore_index=True); w,_=C.walk(sport,g)
    audit={}; f,matched=build_features(sport,g,boxes,audit)
    if matched<.5*len(g): raise ValueError(f"box matches too few: {matched}/{len(g)}")
    d=w.merge(f,on="gid",validate="one_to_one"); d=d[d.own].copy()
    d["margin"]=d.hs-d.as_; d["total"]=d.hs+d.as_
    result={"sport":sport,"research_only":True,"baseline":"score-only chronological replay, not live availability model",
            "coverage":coverage,"box_feature_audit":audit,"box_game_matches":matched,"total_games":len(g),"eligible_games":len(d),
            "split":{"training_through":TRAIN_END,"validation":DEV,"holdout_after":DEV},
            "warning":"Previously studied historical seasons; exploratory, not fresh prospective evidence. Archive opening quotes are not certified timestamped executable prices."}
    if args.market:
        try: d,n=attach_market(sport,d); result["market_matches"]=n
        except Exception as ex: result["market_error"]=str(ex); print("market unavailable",ex,flush=True)
    if args.players:
        from research import player_challenger as P
        player_boxes={}; errors={}
        for season in range(FIRST[sport],args.last+1):
            try:
                print("loading player boxes",sport,season,flush=True)
                player_boxes.update(P.player_rows(sport,P.read_players(sport,season)))
            except Exception as ex: errors[str(season)]=str(ex)
        pf,player_coverage=P.build_player_features(sport,g,player_boxes)
        result["player_coverage"]=player_coverage; result["player_errors"]=errors
        d=d.merge(pf,on="gid",validate="one_to_one")
    if args.fpi and sport=="ncaaf":
        from research import player_challenger as P
        fpi=[]; errors={}
        for season in range(DEV,args.last+1):
            try: fpi.append(pd.read_csv(P.FPI.format(season=season),low_memory=False))
            except Exception as ex: errors[str(season)]=str(ex)
        result["fpi_errors"]=errors
        if fpi:
            try:
                ff,result["fpi_coverage"]=P.fpi_forecasts(d,pd.concat(fpi,ignore_index=True))
                d=d.merge(ff,on="gid",how="left",validate="one_to_one")
                d["fpi_margin"]=pd.to_numeric(d.fpi_margin,errors="coerce")
            except Exception as ex: result["fpi_error"]=str(ex)
    if args.external: d,result["external_sources"]=attach_external(d,args.external)
    out=Path(args.output); out.parent.mkdir(parents=True,exist_ok=True)
    for target,base,op in (("margin","pm","om"),("total","pt","ot")):
        cols=[c for c in d if c==op or (c.startswith("external_") and c.endswith("_"+base))]
        result[target]=league_tournament(d,target,base,cols)
        result[target]["ensemble"],forecasts=ensemble_tournament(d,target,base,op)
        forecasts.to_csv(out.with_name(out.stem+"-"+target+"-forecasts.csv"),index=False)
    out.write_text(json.dumps(result,indent=2,allow_nan=False)+"\n")
    print(json.dumps(result,indent=2),flush=True)
if __name__=="__main__": main()
