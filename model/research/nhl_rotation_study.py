"""Historical NHL minutes/production replay. Actual-absence scenario is explicitly hindsight."""
from __future__ import annotations
import argparse
from collections import defaultdict
import json
from pathlib import Path

import numpy as np
import pandas as pd
from backtest import historical_data as H
from data import advanced
from models import nhl_rotation as R

STATS=("shots_on_goal","points","assists")
MODELS=("season","recent","replacement")


def load(season):
    schedule=H.load_multiseason_nhl((season,)).drop_duplicates("game_id",keep=False)
    raw=advanced.nhl_skater_boxscores(season).copy()
    raw["team"]=raw.team_abbrev.map(lambda v:H.norm_team("nhl",str(v)))
    t=raw.toi.astype(str).str.extract(r"^(\d+):(\d{2})$").astype(float)
    raw["minutes"]=t[0]+t[1]/60
    raw["role"]=raw.position.astype(str).str.upper().map(lambda p:"D" if p=="D" else "F" if p in ("C","L","R","LW","RW","F") else "")
    for c in STATS:
        raw[c]=pd.to_numeric(raw[c],errors="coerce")
    raw=raw.dropna(subset=["game_id","player_id"])
    games={}
    for (gid,team),g in raw.groupby(["game_id","team"]):
        g=g[g.minutes>0]
        if g.empty or g.player_id.duplicated().any() or not np.isfinite(g[list(STATS)].to_numpy(float)).all() or (g[list(STATS)]<0).any().any():
            continue
        box={int(r.player_id):(r.role,float(r.minutes)) for r in g.itertuples()}
        norm=R.normalize(box)
        if norm:
            games[int(gid),team]=(norm,{int(r.player_id):(float(r.minutes),np.asarray([getattr(r,c) for c in STATS],dtype=float)) for r in g.itertuples()})
    out=[]
    for r in schedule.itertuples():
        a,h=r.away_abbr,r.home_abbr
        if (int(r.game_id),a) in games and (int(r.game_id),h) in games:
            out.append((str(r.game_date)[:10],int(r.game_id),[(a,games[int(r.game_id),a]),(h,games[int(r.game_id),h])]))
    return out,len(schedule)


def stat_rate(history, index):
    recent=[(index-i,m,v) for i,m,v in history if 0<index-i<=20]
    if len(recent)<3 or sum(m for _,m,_ in recent)<40:
        return None
    w=np.array([.5**(a/10) for a,_,_ in recent])
    return (np.array([v for _,_,v in recent])*w[:,None]).sum(axis=0)/sum(a*m for a,(_,m,_) in zip(w,recent))


def replay(games):
    hist=defaultdict(list)
    stats=defaultdict(list)
    cases=defaultdict(list)
    by=defaultdict(list)
    for day,gid,sides in games:
        by[day].append((gid,sides))
    for day,batch in sorted(by.items()):
        for gid,sides in batch:
            for team,(actual,box) in sides:
                prior=hist[team]
                if len(prior)<8:continue
                past=R.predict(prior)
                out=R.established_absences(prior,set(actual))
                scenario=R.predict(prior,out) if out else None
                for label,pred in (("prior_only",past),("actual_absence_oracle",scenario)):
                    if pred is None:continue
                    actual_m={p:m for p,(_,m) in actual.items()}
                    errors=[.5*sum(abs(pred[k].get(p,0.)-actual_m.get(p,0.)) for p in set(pred[k])|set(actual_m)) for k in MODELS]
                    player_errors=[]
                    # No eligibility based on realized attendance, even in the
                    # oracle case except for the explicitly withheld absences.
                    for p,m in pred["season"].items():
                        rate=stat_rate(stats[team,p],len(prior))
                        if m<5 or rate is None:continue
                        y=box.get(p,(0,np.zeros(3)))[1]
                        player_errors.append([np.abs(pred[k].get(p,0.)*rate-y) for k in MODELS])
                    row={"day":day,"minutes":errors,"player":player_errors,"analog":pred["evidence"]["weight"]>0}
                    cases[label].append(row)
                    if row["analog"]:
                        cases[label+"_analog_changed"].append(row)
        # Strictly prior dates: no same-day outcome information.
        for gid,sides in batch:
            for team,(norm,box) in sides:
                prior=hist[team]
                for p,(minutes,v) in box.items():
                    stats[team,p].append((len(prior),minutes,v))
                prior.append(norm)
    return cases


def summarize(rows):
    if not rows:
        return {"team_games":0}
    vals=np.asarray([r["minutes"] for r in rows])
    by=defaultdict(list)
    for r in rows:
        by[r["day"]].append(r["minutes"])
    blocks=np.asarray([np.asarray(x).sum(axis=0).tolist()+[len(x)] for x in by.values()])
    rng=np.random.default_rng(481)
    draws=blocks[rng.integers(0,len(blocks),size=(1000,len(blocks)))].sum(axis=1)
    delta=(draws[:,1:3]-draws[:,[0]])/draws[:,3,None]
    out={"team_games":len(rows),"minute_reallocation_mae":dict(zip(MODELS,np.round(vals.mean(axis=0),4).tolist())),
         "recent_vs_season_ci95":np.round(np.quantile(delta[:,0],[.025,.975]),4).tolist(),
         "replacement_vs_season_ci95":np.round(np.quantile(delta[:,1],[.025,.975]),4).tolist()}
    p=[x for r in rows for x in r["player"]]
    out["player_games"]=len(p)
    if p:
        a=np.asarray(p).mean(axis=0)
        out["player_stat_mae"]={s:dict(zip(MODELS,np.round(a[:,i],5).tolist())) for i,s in enumerate(STATS)}
    return out


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--seasons",nargs="+",type=int,default=[2024,2025,2026])
    p.add_argument("--out",default="output/nhl-rotation-study.json")
    a=p.parse_args()
    result={"version":R.VERSION,"market_inputs":False,
            "method":"Prior-only season vs recent position-normalized minutes; conditional actual-absence scenario is hindsight, not a pregame test. Actual minutes normalized to 300, stats include OT. Not a game-score model.",
            "results":[]}
    for season in a.seasons:
        games,total=load(season)
        cases=replay(games)
        row={"season_end":season,"schedule_finals":total,"matched_games":len(games),
             **{k:summarize(cases[k]) for k in ("prior_only","actual_absence_oracle","actual_absence_oracle_analog_changed")}}
        result["results"].append(row)
        print("Completed NHL",season,len(games),flush=True)
    if sum(x["matched_games"] for x in result["results"])<500 or not any(x["actual_absence_oracle_analog_changed"]["team_games"] for x in result["results"]):
        raise RuntimeError("Insufficient historical data or comparable absences")
    path=Path(a.out);path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(result,indent=2,allow_nan=False)+"\n")
    print(path.read_text())


if __name__=="__main__":
    main()
