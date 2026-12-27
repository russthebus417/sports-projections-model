"""Exploratory MLB totals replay: fixed 25% residual-factor block atop pitcher/team model.
No production configuration is changed. Reuses prior historical sources and holdout.
"""
from __future__ import annotations
import argparse, json
from pathlib import Path
import numpy as np
import pandas as pd

FACTORS = ("ref_total", "day_game", "after_night_h", "after_night_a", "opener",
           "getaway", "turf", "summer", "september", "miles_sum", "a_east", "busy_sum")
WEIGHT = .25
CUT = "2026-08-16"

def fit_residual(x, y, test, lam=20.):
    """Standardize on training only, shrink coefficients including intercept."""
    center=x.mean(0); scale=x.std(0); scale=np.where(scale>1e-9,scale,1.)
    a=(x-center)/scale; b=(test-center)/scale
    coef=np.linalg.solve(a.T@a+lam*np.eye(a.shape[1]), a.T@(y-y.mean()))
    # Do not add a second intercept adjustment to the calibrated live total.
    return np.clip(b@coef,-2.,2.)

def paired(base, candidate, actual, dates):
    old=(actual-base)**2; new=(actual-candidate)**2; gain=old-new
    _,ix=np.unique(dates,return_inverse=True)
    s=np.bincount(ix,gain); n=np.bincount(ix)
    w=np.random.default_rng(20261227).integers(0,len(n),(4000,len(n)))
    q=s[w].sum(1)/n[w].sum(1)
    return {"rmse":float(np.sqrt(new.mean())), "mae":float(np.abs(actual-candidate).mean()),
            "mse_gain":float(gain.mean()), "gain_pct":float(100*gain.mean()/max(old.mean(),1e-12)),
            "gain_ci90":[float(v) for v in np.quantile(q,[.05,.95])],
            "positive_bootstrap_fraction":float((q>0).mean())}

def evaluate(frame, cut=CUT):
    cols=["day","actual","baseline","market_total",*FACTORS]
    d=frame.dropna(subset=cols).copy().sort_values("day")
    train=d[d.day<cut]; test=d[d.day>=cut]
    if len(train)<500 or len(test)<200 or test.day.nunique()<20:
        raise ValueError(f"insufficient matched history: {len(train)} train, {len(test)} test, {test.day.nunique()} test days")
    x=train[list(FACTORS)].to_numpy(float); z=test[list(FACTORS)].to_numpy(float)
    base=test.baseline.to_numpy(float); actual=test.actual.to_numpy(float); day=test.day.to_numpy()
    delta=fit_residual(x,(train.actual-train.baseline).to_numpy(float),z)
    fixed=base+WEIGHT*delta
    return {"cut":cut,"training":len(train),"test":len(test),"test_days":int(test.day.nunique()),
            "baseline":paired(base,base,actual,day), "market":paired(base,test.market_total.to_numpy(float),actual,day),
            "challenger":paired(base,fixed,actual,day), "mean_abs_adjustment":float(np.abs(WEIGHT*delta).mean()),
            "factors":list(FACTORS),"weight":WEIGHT,
            "limitations":["Historical closing totals, not the same-time live prices.",
                           "Pitcher/team carryover and current total calibration; no historical bullpen usage, platoon or confirmed lineup snapshots.",
                           "Observed weather is not a timestamped forecast; wind direction is approximated. Rain and park roof history unavailable.",
                           "Replay inherits historical same-day update assumptions from the original study; no independent promotion evidence.",
                           "Prior study reused this holdout; factor selection and historic park factors are not fully independent. No automatic promotion."]}

def extract():
    from research import full_model_study as F, factor_lab as L
    from models.distributions import mlb_game_distribution, total_shift, load_quant_defaults
    import config
    # Existing replay already joins gamePk to historical odds and reconstructs pitcher/team ratings.
    old_p, old_r, old_w, old_j = F.probs,F.record,L.walk,L.judge
    captures=[]
    def p(sport,mh,ma,odds):
        return {**old_p(sport,mh,ma,odds),"mu":(mh,ma)}
    def r(day,odds,hs,as_,models):
        return {**old_r(day,odds,hs,as_,models),"actual":hs+as_}
    def w(sport,g,where,officials,k,extra=None,**kwargs):
        if sport!="mlb": raise ValueError("expected MLB only")
        def tagged(row,dt):
            return {**(extra(row,dt) if extra else {}),"game_id":str(row.pk),
                    "home":row.h,"observed_temp":pd.to_numeric(row.temp,errors="coerce"),"weather_known":pd.notna(row.temp) and pd.notna(row.wind)}
        return old_w(sport,g,where,officials,k,tagged,**kwargs)
    def j(sport,d,target,*args,**kwargs):
        if sport=="mlb" and target=="total": captures.append(d.copy())
    try:
        F.probs,F.record=p,r
        rows=F.mlb_rows()
        L.walk,L.judge=w,j
        L.mlb()
    finally:
        F.probs,F.record,L.walk,L.judge=old_p,old_r,old_w,old_j
    if len(captures)!=1: raise ValueError("no unique context dataset")
    context=captures[0]
    if context.game_id.duplicated().any(): raise ValueError("duplicate context game id")
    replay=pd.DataFrame({"game_id":str(r["game_id"]),"day":str(r["date"]),"actual":r["actual"],
                         "market_total":r["odds"].get("total"),
                         "mh":r["models"]["pitcher+team last season"]["mu"][0],
                         "ma":r["models"]["pitcher+team last season"]["mu"][1]} for r in rows)
    d=replay.merge(context.drop(columns=["day","total","margin"]),on="game_id",validate="one_to_one")
    if len(d)<.8*len(replay): raise ValueError(f"low game ID join coverage {len(d)}/{len(replay)}")
    cfg=load_quant_defaults()["weather"]["MLB"]
    def baseline(row):
        mh,ma=row.mh,row.ma
        shift=total_shift("mlb",mlb_game_distribution(mh,ma)["mean_total"])
        venue=config.MLB_STADIUMS.get(config.norm_mlb(row.home))
        indoor=bool(row.roof) or bool(venue and venue.roof in ("retractable","dome"))
        wind=float(row.wind_out); temp=float(row.observed_temp)
        weather=0.
        if not indoor and row.weather_known and np.isfinite(temp):
            weather=(temp-cfg["temp_ref_f"])*cfg["b_temp_per_f"]
            weather+=max(0,abs(wind)-cfg["wind_threshold_mph"])*(cfg["b_wind_out_per_mph"] if wind>=0 else cfg["b_wind_in_per_mph"])
        weather=float(np.clip(weather,-2.5,2.5))
        h,a=np.clip([mh+shift+weather/2,ma+shift+weather/2],1.8,9.5)
        return mlb_game_distribution(h,a)["mean_total"]
    d["baseline"]=d.apply(baseline,axis=1)
    return d, len(replay)

def main():
    p=argparse.ArgumentParser();p.add_argument("--out",required=True);a=p.parse_args()
    d,n=extract(); report=evaluate(d);report.update(joined=len(d),replay_rows=n)
    Path(a.out).write_text(json.dumps(report,indent=2,allow_nan=False)+"\n")
    print(json.dumps(report,indent=2),flush=True)
if __name__=="__main__": main()
