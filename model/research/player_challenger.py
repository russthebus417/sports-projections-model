"""Pregame player-production and external FPI challengers (research only).
No target-game player appearances, actual starting lineup, or retrospective ratings.
"""
from __future__ import annotations
from collections import defaultdict, deque
import re
import numpy as np
import pandas as pd

BASE="https://github.com/sportsdataverse/sportsdataverse-data/releases/download/"
PLAYER={"ncaab":BASE+"espn_mens_college_basketball_player_boxscores/player_box_{season}",
        "ncaaf":BASE+"espn_cfb_player_box/player_box_{season}"}
FPI=BASE+"cfb_fpi_weekly/cfb_fpi_weekly_{season}.csv"

def ident(x): return str(x).removesuffix(".0")
def num(x): return pd.to_numeric(x,errors="coerce")
def minutes(x):
    if isinstance(x,str) and ":" in x:
        m,s=x.split(":",1)
        return num(m)+num(s)/60.
    return num(x)
def attempts(x):
    m=re.fullmatch(r"\s*\d+\s*[/–-]\s*(\d+)\s*",str(x))
    return float(m[1]) if m else np.nan
def canonical(frame):
    def normalized(c):
        snake=re.sub(r"(?<=[a-z0-9])(?=[A-Z])","_",str(c)).lower()
        return re.sub(r"[^a-z0-9]+","_",snake).strip("_")
    return frame.rename(columns={c:normalized(c) for c in frame if normalized(c)!=c and normalized(c) not in frame})

def player_rows(sport,frame):
    """Reduce source to validated (game, team, player, opportunities, production) rows."""
    frame=canonical(frame)
    required={"game_id","team_id","athlete_id"}
    if not required<=set(frame): raise ValueError("missing player ID columns "+str(required-set(frame)))
    if sport=="ncaaf":
        cols={"category","passing_yards","passing_touchdowns","interceptions"}
        if not cols<=set(frame): raise ValueError("missing football passing stats "+str(cols-set(frame))+"; columns="+str(list(frame)))
        frame=frame[frame.category.astype(str).str.lower().eq("passing")].copy()
        # The documented raw archive key is "completions/passingAttempts";
        # some releases expose separate passingAttempts or completionAttempts instead.
        use=pd.Series(np.nan,index=frame.index,dtype=float)
        candidates=("completions_passing_attempts","completion_attempts","completions_attempts","passing_attempts","pass_attempts")
        if not any(k in frame for k in candidates): raise ValueError("missing pass attempt column; columns="+str(list(frame)))
        for k in candidates:
            if k in frame:
                parsed=frame[k].map(attempts)
                if k in ("passing_attempts","pass_attempts"): parsed=parsed.fillna(num(frame[k]))
                use=use.fillna(parsed)
        use=use.where((use>0)&(use<=85)&(use%1==0))
        points=num(frame.passing_yards)
        value=points+20*num(frame.passing_touchdowns)-45*num(frame.interceptions)
    else:
        cols={"minutes","points","assists","offensive_rebounds","defensive_rebounds","steals","blocks","turnovers","field_goals_attempted","field_goals_made"}
        if not cols<=set(frame): raise ValueError("missing basketball stats "+str(cols-set(frame)))
        use=frame.minutes.map(minutes); points=num(frame.points)
        value=(points+.7*num(frame.assists)+.7*(num(frame.offensive_rebounds)+num(frame.defensive_rebounds))
               +num(frame.steals)+num(frame.blocks)-num(frame.turnovers)
               -.7*(num(frame.field_goals_attempted)-num(frame.field_goals_made)))
    out=frame[list(required)].copy().assign(use=use,value=value,points=points)
    out=out.dropna(); out=out[np.isfinite(out[["use","value","points"]]).all(axis=1)&(out.use>0)]
    for c in required: out[c]=out[c].map(ident)
    out=out.drop_duplicates(["game_id","team_id","athlete_id"],keep=False)
    return {(g,t):list(zip(k.athlete_id,k.use,k.value,k.points)) for (g,t),k in out.groupby(["game_id","team_id"])}

def read_players(sport,season):
    path=PLAYER[sport].format(season=season)
    try: return pd.read_parquet(path+".parquet")
    except Exception: return pd.read_csv(path+".csv",low_memory=False)

def build_player_features(sport,games,boxes):
    """Forecast rotation from last five observed team games, player rates from earlier appearances.
    No future roster membership assumed. Football is QB production only, not full 22-player impact.
    """
    rotation=defaultdict(lambda:deque(maxlen=5)); career={}; rows=[]; coverage=defaultdict(lambda:[0,0])
    prior_rate,prior_points,prior_use=(6.5,6.5,60.) if sport=="ncaaf" else (0.6,.35,100.)
    def forecast(team):
        hist=rotation[team]; used=defaultdict(float)
        if not hist: return dict(value=0.,points=0.,depth_gap=0.,concentration=0.,continuity=0.,history=0.)
        for i,g in enumerate(reversed(hist)):
            tot=sum(g.values())
            for p,u in g.items(): used[p]+=(.75**i)*u/tot
        total=sum(used.values()); shares={p:u/total for p,u in used.items()}
        def rate(p,j,prior):
            n,v,pts=career.get(p,(0.,0.,0.)); return ((v if j==1 else pts)+prior_use*prior)/(n+prior_use)-prior
        top=max(shares,key=shares.get); others=1-shares[top]
        depth=sum(w*rate(p,1,prior_rate) for p,w in shares.items() if p!=top)/others if others>1e-8 else 0.
        last=set(hist[-1]); older=set().union(*list(hist)[:-1]) if len(hist)>1 else last
        return dict(value=sum(w*rate(p,1,prior_rate) for p,w in shares.items()),
                    points=sum(w*rate(p,2,prior_points) for p,w in shares.items()),
                    depth_gap=rate(top,1,prior_rate)-depth,
                    concentration=sum(w*w for w in shares.values()),
                    continuity=sum(w for p,w in shares.items() if p in last and p in older),history=len(hist))
    for season,sg in games.sort_values(["season","day","gid"]).groupby("season"):
        rotation.clear()
        career={p:tuple(.55*v for v in stats) for p,stats in career.items()}
        for day,dg in sg.groupby("day"):
            pending=[]
            for r in dg.itertuples(index=False):
                g,h,a=map(ident,(r.gid,r.h,r.a)); hh,aa=forecast(h),forecast(a)
                row={"gid":g,"player_history_min":min(hh["history"],aa["history"])}
                for k in hh:
                    row["player_"+k+"_diff"]=hh[k]-aa[k]; row["player_"+k+"_sum"]=hh[k]+aa[k]
                rows.append(row)
                for team in (h,a):
                    coverage[str(season)][1]+=1
                    box=boxes.get((g,team),[])
                    total=sum(r[1] for r in box)
                    # Partial/missing games must not masquerade as absences.
                    if sport=="ncaab" and not (175<=total<=300): continue
                    if sport=="ncaaf" and not (5<=total<=85): continue
                    coverage[str(season)][0]+=1
                    pending.append((team,box))
            for team,box in pending:
                rotation[team].append({p:u for p,u,v,pts in box})
                for p,u,v,pts in box:
                    old=career.get(p,(0.,0.,0.)); career[p]=tuple(.96*a+b for a,b in zip(old,(u,v,pts)))
    return pd.DataFrame(rows),{s:{"usable_team_games":v[0],"team_games":v[1],"fraction":round(v[0]/v[1],4)} for s,v in coverage.items()}

def fpi_forecasts(games,raw,home_adv=2.3):
    """Use FPI strength difference, not ESPN's actual game projection. Both teams must
    share a contemporaneous snapshot with BOTH timestamps strictly before game day."""
    required={"season","team_id","fpi","last_updated","run_date_time_key","snapshot_out_of_sequence","snapshot_is_contemporaneous"}
    if not required<=set(raw): raise ValueError("FPI lacks point-in-time fields: "+str(required-set(raw)))
    raw=raw.copy()
    yes=lambda x:x.astype(str).str.lower().isin(["true","1","1.0"])
    no=lambda x:x.astype(str).str.lower().isin(["false","0","0.0"])
    r=raw[yes(raw.snapshot_is_contemporaneous)&no(raw.snapshot_out_of_sequence)].copy()
    r["stamp"]=pd.to_datetime(r.run_date_time_key.map(ident),format="%Y%m%d%H%M%S",utc=True,errors="coerce")
    r["computed"]=pd.to_datetime(r.last_updated,utc=True,errors="coerce",format="mixed")
    date_only=r.last_updated.astype(str).str.fullmatch(r"\d{4}-\d{2}-\d{2}")
    r.loc[date_only,"computed"]+=pd.Timedelta(days=1)
    r["available"]=r[["stamp","computed"]].max(axis=1)
    r["fpi"]=num(r.fpi); r=r.dropna(subset=["stamp","computed","fpi","season","team_id"])
    r=r[np.isfinite(r.fpi)]
    r["team_id"]=r.team_id.map(ident)
    # Reject conflicting duplicates, tolerate exact duplicate archive rows.
    cols=["season","stamp","computed","team_id","fpi","available"]
    r=r[cols].drop_duplicates()
    r=r.drop_duplicates(["season","stamp","computed","team_id"],keep=False)
    tables=defaultdict(list)
    for (season,stamp,computed),grp in r.groupby(["season","stamp","computed"]):
        tables[int(season)].append((max(stamp,computed),dict(zip(grp.team_id,grp.fpi))))
    for v in tables.values(): v.sort(key=lambda x:x[0],reverse=True)
    rows=[]
    for g in games.itertuples(index=False):
        cutoff=pd.Timestamp(g.day,tz="America/New_York").tz_convert("UTC")
        for asof,ratings in tables[int(g.season)]:
            if asof>=cutoff or cutoff-asof>pd.Timedelta(days=21): continue
            h,a=ident(g.h),ident(g.a)
            if h not in ratings or a not in ratings: continue
            rows.append({"gid":ident(g.gid),"fpi_margin":float(ratings[h]-ratings[a]+(0 if g.neutral else home_adv)),
                         "fpi_as_of":asof.isoformat()});break
    return pd.DataFrame(rows,columns=["gid","fpi_margin","fpi_as_of"]),{"raw_rows":len(raw),"eligible_rows":len(r),"matched_games":len(rows)}
