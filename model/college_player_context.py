"""Prior-game CFB player evidence and strictly gated replacement-QB pilot.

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
                        "pass_games_last5":int(z.loc[z.att>0,"gid"].nunique()),"season_pass_attempts":int(y.att.sum()),"season_pass_yards":int(y.pass_yds.sum()),
                        "season_pass_td":int(y.pass_td.sum()),"season_pass_int":int(y.pass_int.sum())}
        # Same prior-five feature used in the independently held-out QB study.
        weights={gid:.85**(len(ids)-1-i) for i,gid in enumerate(ids)}
        keys=["att","pass_yds","pass_td","pass_int"]
        passing_games=set(recent.loc[recent.att>0,"gid"])
        weighted=recent[keys].mul(recent.gid.map(weights),axis=0).groupby(recent.player).sum()
        quality={}
        if len(ids)>=3 and passing_games==set(ids) and weighted.att.sum()>=40:
            rate=(weighted.pass_yds+20*weighted.pass_td-45*weighted.pass_int+6.5*60)/(weighted.att+60)
            avg=float((rate*weighted.att).sum()/weighted.att.sum())
            lead=str(weighted.att.idxmax())
            for player in weighted.index:
                if weighted.loc[player,"att"]>=5 and player!=lead:
                    quality[player]={"rate_delta":float(rate.loc[player]-avg),"weighted_attempts":float(weighted.loc[player,"att"]),"lead_id":lead}
        out[t]={"team_games":len(ids),"box_games":len(covered),"players":players,"qb_quality":quality}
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


QB_RATE, QB_USED = .86, 2.81      # points back for each yard an attempt he throws better than the regular, and for a full college record
QB_RECORD = {}


def qb_record(pid, player):
    """(attempts, value) of a quarterback's whole college career: earlier seasons from college_qbs.json, and this one."""
    import json
    from pathlib import Path
    if not QB_RECORD: QB_RECORD.update(json.loads(Path(__file__).with_name("models").joinpath("college_qbs.json").read_text())["players"])
    a,v=QB_RECORD.get(str(pid),(0,0)); n=player.get("season_pass_attempts",0)
    return a+n, v+player.get("season_pass_yards",0)+20*player.get("season_pass_td",0)-45*player.get("season_pass_int",0)


GONE = ("Out","In portal","Doubtful")      # counted for less when he might still play; his backup matters just as much
TYPICAL = (50, 315)      # a usual bowl backup's college throws and their value, for when nobody knows who is next


def backup_relief(new, old):
    """What the two quarterbacks' own records do to the cost, in points for a full-time starter. Positive: the backup has played and holds up. Negative: the man who is
    out was a good one. It used to stop at zero, so losing a star cost no more than losing anybody else (research/cfb_absence_size.py: 718 games since 2022 with a
    regular quarterback out came closer to the closing line, 2.91 to 2.88, and to the result, 15.15 to 15.11, once it could go below)."""
    rate=lambda r:(r[1]+6.5*100)/(r[0]+100)
    return min(2.86+.75, QB_RATE*max(-2.5,min(2.5,rate(new)-rate(old)))+QB_USED*new[0]/(new[0]+100))


def unknown_backup(game, team, mine, d, audit):
    """No idea who replaces him: the starter's own record still counts, against a usual backup."""
    from college_outs import qb_margin
    outs=[p for p in mine if p.get("starting_qb") and p.get("status") in GONE]
    if len(outs)!=1:return 0.
    old=[(p,v) for p,v in d.get("players",{}).items() if name_key(v["name"])==name_key(outs[0]["player"])]
    rows=[p for p in audit["players"] if p["team"]==team["abbr"] and p["player"]==outs[0]["player"] and p["status"]=="estimated"]
    if len(old)!=1 or len(rows)!=1:return 0.
    row=rows[0]; cost=row["offense_loss"]+row["defense_loss"]
    if cost<=0:return 0.
    dm=round(min(cost/qb_margin(game)*backup_relief(TYPICAL,qb_record(*old[0])),cost+.5),3)
    row["offense_loss"]=round(row["offense_loss"]-dm/2,2); row["defense_loss"]=round(row["defense_loss"]-dm/2,2)
    row["reason"]="regular quarterback. We don't know his backup yet, so this counts how good he was against a usual backup"
    return dm


def apply_replacement(game, reports, prof, margin, total, audit, now):
    """Size a missing quarterback by who is likely to replace him: a reported starter, or else the healthy quarterback on the roster who has thrown most.
    No market input. An unreported backup is a guess, and the site says so."""
    from datetime import datetime, timedelta
    updates=[]; old_margin,old_total=margin,total
    for side,sign in (("home",1),("away",-1)):
        team=game[side]; d=prof.get(str(team["id"]),{})
        mine=[p for p in reports or [] if p.get("team")==team["abbr"]]
        outs=[p for p in mine if p.get("starting_qb") and p.get("status") in GONE]
        if len(outs)!=1: continue
        out=outs[0]; starter=out.get("replacement"); confirmed=bool(starter); props={}
        if confirmed:
            if starter.get("event_id")!=str(game["id"]) or starter.get("team_id")!=str(team["id"]) or starter.get("source")!="ESPN coach report": continue
            try: published=datetime.fromisoformat(starter["published_at"])
            except (KeyError,ValueError,TypeError): continue
            if not published.tzinfo or not game["start"]-timedelta(days=7)<=published<=now<game["start"]: continue
            same=[(p,v) for p,v in d.get("players",{}).items() if name_key(v["name"])==name_key(starter["name"])]
            if len(same)!=1: continue
            pid,player=same[0]
        else:
            # Only one overwhelmingly likely available replacement with
            # meaningful recent passing history AND a current roster QB ID.
            # This is NOT a confirmed starter and must never override news.
            if not now<game["start"]: continue
            history=(prof.get("_starter_history") or {}).get(str(team["id"]),{})
            current=set(history.get("current_roster_ids") or [])
            banned={name_key(p["player"]) for p in mine if p.get("status") in ("Out","In portal","Doubtful")}
            candidates=[]
            for p,v in d.get("players",{}).items():
                if p not in current or (history.get("players",{}).get(p) or {}).get("position")!="QB" or name_key(v["name"]) in banned:continue
                attempts=v.get("recent",{}).get("att",0)
                if attempts>0 or v.get("season_pass_attempts",0)>0:candidates.append((attempts,v.get("season_pass_attempts",0),p,v))
            candidates.sort(key=lambda x:(-x[0],-x[1]))
            # The man sportsbooks have passing props on is the main passer 96% of the time (college_starters.py).
            # He may be a freshman no box score has seen, so he counts even with no record.
            props=(prof.get("_qb") or {}).get(str(team["id"])) or {}
            if not (props.get("from")=="props" and props.get("id") and name_key(props["name"]) not in banned): props={}
            if not candidates and not props:continue
            attempts,_,pid,player=candidates[0] if candidates else (0,0,None,None)
            if props: pid=props["id"]; player=d.get("players",{}).get(pid) or {"name":props["name"]}
            starter={"name":player["name"],"event_id":str(game["id"]),"team_id":str(team["id"]),
                     "source":"ESPN roster and prior passing usage","url":f"https://site.api.espn.com/apis/site/v2/sports/football/college-football/teams/{team['id']}/roster",
                     "prior_backup_attempt_share":round(attempts/max(sum(x[0] for x in candidates),1),3)}
        old=[(p,v) for p,v in d.get("players",{}).items() if name_key(v["name"])==name_key(out["player"])]
        if len(old)!=1 or pid==old[0][0]: continue
        if any(name_key(p["player"])==name_key(player["name"]) and p.get("status") in ("Out","Doubtful","In portal","Questionable") for p in mine): continue
        rows=[p for p in audit["players"] if p["team"]==team["abbr"] and p["player"]==out["player"] and p["status"]=="estimated"]
        if len(rows)!=1: continue
        from college_outs import qb_margin
        new,was=qb_record(pid,player),qb_record(*old[0]); row=rows[0]; cost=row["offense_loss"]+row["defense_loss"]      # QB_MARGIN times his share of the passes
        if cost<=0: continue
        dm=round(min(cost/qb_margin(game)*backup_relief(new,was),cost+.5),3); dt=0.
        row["offense_loss"]=round(row["offense_loss"]-dm/2,2); row["defense_loss"]=round(row["defense_loss"]-dm/2,2)
        # With so few throws the order means little, and ESPN's roster can miss a man who has been playing. Name everybody it could be.
        others=[] if confirmed or props or player.get("season_pass_attempts",0)>=20 else sorted((v["name"] for p,v in d["players"].items() if p not in (pid,old[0][0]) and v.get("season_pass_attempts",0)>=3
                and name_key(v["name"]) not in {name_key(q["player"]) for q in mine}),key=str)[:2]
        who=" or ".join([player["name"]]+others)
        row["reason"]=f"regular quarterback. {who} "+("starts" if confirmed else "should start")+("" if others else f", and we have {int(new[0]) or 'no'} college passes on record for him")
        row["coverage"]="usage_and_backup_record"
        margin+=sign*dm; total+=dt
        updates.append({**starter,"name":who,"others":others,"team":team["abbr"],"replaces":out["player"],
                        **({"source":"Sportsbook passing props"} if props else {}),"career_attempts":int(new[0]),"margin_home_delta":round(sign*dm,3),
                        "total_delta":0.,"provisional":True,"confirmed":confirmed})
    done={u["team"] for u in updates}; guessed=False
    for side,sign in (("home",1),("away",-1)):
        team=game[side]
        if team["abbr"] in done or not now<game["start"]: continue
        dm=unknown_backup(game,team,[p for p in reports or [] if p.get("team")==team["abbr"]],prof.get(str(team["id"]),{}),audit); margin+=sign*dm; guessed=guessed or bool(dm)
    if guessed and not updates:
        audit["adjusted"]={"home_score":round((total+margin)/2,2),"away_score":round((total-margin)/2,2)}
        audit["margin_delta"]=round(margin-audit["baseline"]["margin_home"],2)
    if updates:
        audit["replacement_qbs"]=updates
        audit["replacement_baseline"]={"margin_home":round(old_margin,3),"total":round(old_total,3)}
        audit["adjusted"]={"home_score":round((total+margin)/2,2),"away_score":round((total-margin)/2,2)}
        audit["margin_delta"]=round(margin-audit["baseline"]["margin_home"],2)
        audit["total_delta"]=round(total-audit["baseline"]["total"],2)
        if not any("replacement-specific ability not estimated" in p.get("reason","") for p in audit["players"]):
            audit["limitations"]=[x for x in audit["limitations"] if not x.startswith("QB absence estimate")]
    return margin,total,audit
