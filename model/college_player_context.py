"""Prior-game CFB player evidence. No point adjustment is made here.

Stats are evidence of recorded involvement, not snap counts or proof of absence.
IDs and matching names stay team-scoped; only finished earlier-day games count.
"""
from __future__ import annotations

import re
import pandas as pd

BOX_COLUMNS = {"game_id", "team_id", "athlete_id", "athlete_name", "category",
               "completions/passingAttempts", "passingYards", "passingTouchdowns",
               "interceptions", "rushingYards", "receivingYards", "receptions",
               "rushingAttempts", "totalTackles", "sacks", "tacklesForLoss",
               "passesDefended", "hurries"}
STATS = ("att","pass_yds","pass_td","pass_int","rush_yds","rec_yds","rec","rush_att",
         "tackles","sacks","tfl","pd","hurries","def_int")


def norm(x):
    return re.sub(r"[^a-z0-9]", "", str(x or "").lower())


def name_key(x):
    words=re.findall(r"[a-z0-9]+",str(x or "").lower())
    while words and words[-1] in ("jr","sr","ii","iii","iv","v"): words.pop()
    return "".join(words)


def clean_box(d):
    cols={norm(c):c for c in d.columns}
    def col(*keys):
        return next((d[cols[norm(k)]] for k in keys if norm(k) in cols),pd.Series(None,index=d.index,dtype=object))
    def n(*keys): return pd.to_numeric(col(*keys),errors="coerce").fillna(0)
    required=("game_id","team_id","athlete_id","category")
    if any(norm(k) not in cols for k in required): raise ValueError("missing player box identity/category")
    pair=col("completions/passingAttempts","completions_passing_attempts","completion_attempts","completions_attempts")
    att=n("passingAttempts","pass_attempts")
    parsed=pd.to_numeric(pair.astype(str).str.extract(r"[/\-]\s*(\d+)")[0],errors="coerce")
    att=parsed.fillna(att)
    cat=col("category").astype(str).str.lower()
    passing=cat.eq("passing"); defensive=cat.eq("defensive"); picks=cat.eq("interceptions")
    # Interceptions thrown and defensive interceptions are distinct.
    f=pd.DataFrame({"gid":n("game_id"),"team":n("team_id"),"player":n("athlete_id"),
                    "name":col("athlete_name","athlete_display_name"),"att":att.where(passing,0),
                    "pass_yds":n("passingYards","passing_yards").where(passing,0),
                    "pass_td":n("passingTouchdowns","passing_touchdowns").where(passing,0),
                    "pass_int":n("interceptions").where(passing,0),
                    "rush_yds":n("rushingYards","rushing_yards"),"rec_yds":n("receivingYards","receiving_yards"),
                    "rec":n("receptions"),"rush_att":n("rushingAttempts","rushing_attempts"),
                    "tackles":n("totalTackles","total_tackles").where(defensive,0),
                    "sacks":n("sacks").where(defensive,0),"tfl":n("tacklesForLoss","tackles_for_loss").where(defensive,0),
                    "pd":n("passesDefended","passes_defended").where(defensive,0),"hurries":n("hurries").where(defensive,0),
                    "def_int":n("interceptions").where(picks,0)})
    f=f[(f.gid>0)&(f.team>0)&(f.player>0)].copy()
    for k in ("gid","team","player"): f[k]=f[k].astype(int).astype(str)
    # Duplicate category rows must not inflate production.
    return f.groupby(["gid","team","player"],as_index=False).agg(name=("name","last"),**{k:(k,"max") for k in STATS})


def profiles(box, games, before, team_ids=None):
    """games is a finished-schedule frame from ratings.tidy. Exclude even same-day games."""
    b=clean_box(box); hist=games[games.day<before]
    if team_ids is not None: b=b[b.team.isin({str(t) for t in team_ids})]
    days=dict(zip(hist.gid,hist.day)); b["day"]=b.gid.map(days); b=b.dropna(subset=["day"])
    # Schedule identity is authoritative, not a team ID appearing in an unrelated box.
    allowed={(str(r.gid),str(t)) for r in hist.itertuples() for t in (r.h,r.a)}
    b=b[[ (g,t) in allowed for g,t in zip(b.gid,b.team)]]
    out={}
    for t,x in b.groupby("team"):
        schedule=hist[(hist.h==t)|(hist.a==t)].sort_values("start")
        ids=list(schedule.gid.tail(5)); covered=set(x.gid)&set(ids)
        recent=x[x.gid.isin(ids)]
        players={}
        for p,y in x.groupby("player"):
            z=y[y.gid.isin(ids)]; last=y.sort_values("day").iloc[-1]
            stats={k:round(float(z[k].sum()),2) for k in STATS}
            players[p]={"name":str(last["name"]),"last_recorded":str(last.day),"recorded_last5":int(z.gid.nunique()),
                        "recorded_season":int(y.gid.nunique()),"recent":stats,
                        "season_pass_attempts":int(y.att.sum()),"season_pass_yards":int(y.pass_yds.sum()),
                        "season_pass_td":int(y.pass_td.sum()),"season_pass_int":int(y.pass_int.sum())}
        out[t]={"team_games":len(ids),"box_games":len(covered),"players":players}
    return out


def describe(game, reports, prof):
    """Evidence for listed players and other prior passers. Names are never matched across teams."""
    if not reports or not prof:return None
    out={"version":1,"research_only":True,"source":"ESPN player box scores via SportsDataverse",
         "players":[],"quarterbacks":[]}
    for side in ("home","away"):
        t=game[side]; data=prof.get(str(t["id"]),{}); players=data.get("players",{})
        listed=[r for r in reports if r.get("team")==t["abbr"]]
        if not listed: continue
        for r in listed:
            matches=[(p,v) for p,v in players.items() if name_key(v["name"])==name_key(r.get("player"))]
            row={"team":t["abbr"],"player":r["player"],"position":r.get("position"),"status":r.get("status"),
                 "box_games":data.get("box_games",0),"team_games":data.get("team_games",0)}
            if len(matches)==1:
                p,v=matches[0]; row.update(v); row["athlete_id"]=p; row["coverage"]="recorded_history"
            else: row["coverage"]="ambiguous_name" if matches else "no_matched_box_history"
            out["players"].append(row)
        if any(str(r.get("position")).upper()=="QB" for r in listed):
            excluded={name_key(r["player"]) for r in listed if str(r.get("status")).lower()=="out"}
            candidates=sorted((v for v in players.values() if v["season_pass_attempts"]>=1 and name_key(v["name"]) not in excluded),
                              key=lambda v:(-v["recent"]["att"],-v["season_pass_attempts"],v["name"]))[:4]
            out["quarterbacks"].append({"team":t["abbr"],"candidates":candidates,"confirmed_starter":False})
    return out if out["players"] else None
