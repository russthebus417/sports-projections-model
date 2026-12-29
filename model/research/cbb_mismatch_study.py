"""Walk-forward, rating-only ablation of the college hoops mismatch-total term.

2024 and 2025 are prior-building seasons, not scored (weights were fitted
through 2025). Evaluate 2026 and completed 2027 games. Daily ratings use
only earlier days; no bookmaker prices, future roster data, or refitting.
This does not recreate archived live availability/transfer adjustments.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import numpy as np
import pandas as pd
from models import college_rating as C, college_hoops as H


def walk(g, prior):
    rows, ratings = [], {}
    for day, games in g.groupby("day", sort=True):
        r = H.HoopsRating(g, day, prior)
        ratings[day] = r
        # Keep the production recent scoring-level calculation, using only
        # past mornings' independent predictions.
        r.level = H.scoring_level(g, day, ratings.__getitem__)
        for x in games.itertuples():
            if min(r.games.get(x.h, 0), r.games.get(x.a, 0)) < 10:
                continue
            _, t = r.features(x.h, x.a, x.neutral)
            forecast = float(np.dot(t, H.TOTAL))
            delta = float(t[3]*H.TOTAL[3])
            rows.append(dict(day=day, gid=x.gid, actual=x.hs+x.as_,
                             full=forecast, half=forecast-.5*delta,
                             none=forecast-delta, gap=delta))
    return pd.DataFrame(rows)


def summarize(rows):
    n=len(rows)
    if not n: return {"n":0}
    scores={}
    for key in ("full","half","none"):
        e=rows[key]-rows["actual"]
        scores[key]={"mae":round(float(e.abs().mean()),4),"bias":round(float(e.mean()),4),
                     "rmse":round(float(np.sqrt((e**2).mean())),4)}
    # Resample whole dates, preserving the within-slate dependence.
    daily=rows.assign(half_gain=(rows.full-rows.actual).abs()-(rows.half-rows.actual).abs(),
                      none_gain=(rows.full-rows.actual).abs()-(rows.none-rows.actual).abs()).groupby("day").agg(
                          n=("gid","count"),half=("half_gain","sum"),none=("none_gain","sum"))
    rng=np.random.default_rng(20261229)
    ids=rng.integers(0,len(daily),size=(2000,len(daily)))
    count=daily.n.to_numpy()[ids].sum(axis=1)
    ci={k:[round(float(v),4) for v in np.percentile(daily[k].to_numpy()[ids].sum(axis=1)/count,[2.5,97.5])] for k in ("half","none")}
    return {"n":n,"days":len(daily),"scores":scores,"gain_mae_95ci":ci}


def main():
    p=argparse.ArgumentParser();p.add_argument("--out",type=Path,required=True); args=p.parse_args()
    prior=None; results={}
    for season in (2024,2025,2026,2027):
        g=H.enrich(C.tidy("ncaab",C.read("ncaab",season)),H.read_team_box(season))
        if len(g)<1000 or g.pos.notna().mean()<.8:
            raise RuntimeError(f"Incomplete schedule/box data for {season}; not scoring")
        if season>=2026:
            rows=walk(g,prior)
            if rows.empty: raise RuntimeError(f"No comparable games in {season}")
            results[str(season)]={"all":summarize(rows),"boost_applied":summarize(rows[rows.gap>0]),
                                  "large_boost":summarize(rows[rows.gap>=1.2])}
            print(season,json.dumps(results[str(season)]),flush=True)
        end=(pd.Timestamp(g.day.max())+pd.Timedelta(days=1)).strftime("%Y-%m-%d")
        prior={**H.HoopsRating(g,end,prior).state(),"season":season}
    report={"method":"rating-only walk-forward, 2024-25 warmup; 2026-27 holdouts; no market prices or roster adjustments; positive gain means reduced MAE.", "seasons":results}
    args.out.write_text(json.dumps(report,indent=2,allow_nan=False)+"\n")


if __name__=="__main__":
    main()
