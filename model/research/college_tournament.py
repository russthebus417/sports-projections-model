"""Research-only, chronological college forecast tournament. Never writes live weights."""
from __future__ import annotations
import argparse
from collections import defaultdict
import json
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
        pa = pd.to_numeric(str(row.get("completion_attempts", "")).split("/")[-1], errors="coerce")
        rush=number(row,"rushing_attempts"); plays=pa+rush
        return dict(eff=ratio(number(row,"total_yards"), plays), pace=plays,
                    pass_=ratio(number(row,"net_passing_yards"),pa),
                    rush=ratio(number(row,"rushing_yards"),rush),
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

def build_features(sport,games,boxes):
    hist=History(); rows=[]; matched=0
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
                    pending+=list(hist.update(h,a,box_features(sport,hb,ab,r.hs),day))
                    pending+=list(hist.update(a,h,box_features(sport,ab,hb,r.as_),day))
                played.update((h,a))
            for key,value in pending: hist.add(key,value)
            for t in played: hist.last[t]=pd.Timestamp(day)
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
    p.add_argument("--market",action="store_true"); p.add_argument("--external"); args=p.parse_args()
    sport=args.sport; games=[]; boxes={}; coverage={}
    for season in range(FIRST[sport],args.last+1):
        print("loading",sport,season,flush=True)
        g=C.tidy(sport,pd.read_csv(C.FILES[sport].format(season=season),low_memory=False)); games.append(g)
        b=pd.read_csv(BOX[sport].format(season=season),low_memory=False)
        boxes.update(box_lookup(sport,b)); coverage[str(season)]={"games":len(g),"box_rows":len(b)}
    g=pd.concat(games,ignore_index=True); w,_=C.walk(sport,g)
    f,matched=build_features(sport,g,boxes)
    if matched<.5*len(g): raise ValueError(f"box matches too few: {matched}/{len(g)}")
    d=w.merge(f,on="gid",validate="one_to_one"); d=d[d.own].copy()
    d["margin"]=d.hs-d.as_; d["total"]=d.hs+d.as_
    result={"sport":sport,"research_only":True,"baseline":"score-only chronological replay, not live availability model",
            "coverage":coverage,"box_game_matches":matched,"total_games":len(g),"eligible_games":len(d),
            "split":{"training_through":TRAIN_END,"validation":DEV,"holdout_after":DEV},
            "warning":"Previously studied historical seasons; exploratory, not fresh prospective evidence. Archive opening quotes are not certified timestamped executable prices."}
    if args.market:
        try: d,n=attach_market(sport,d); result["market_matches"]=n
        except Exception as ex: result["market_error"]=str(ex); print("market unavailable",ex,flush=True)
    if args.external: d,result["external_sources"]=attach_external(d,args.external)
    for target,base,op in (("margin","pm","om"),("total","pt","ot")):
        cols=[c for c in d if c==op or (c.startswith("external_") and c.endswith("_"+base))]
        result[target]=league_tournament(d,target,base,cols)
    out=Path(args.output); out.parent.mkdir(parents=True,exist_ok=True)
    out.write_text(json.dumps(result,indent=2,allow_nan=False)+"\n")
    print(json.dumps(result,indent=2),flush=True)
if __name__=="__main__": main()
