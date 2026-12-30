"""Team-scoped, positive historical starter evidence for college football.

No DNP inference: a player who did not start could still have played. Current
absence evidence comes from a separate report. Only completed earlier games
enter the history; sparse/implausible lineup feeds remain unknown.
"""
from __future__ import annotations
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import re

from college_player_context import name_key

CORE="https://sports.core.api.espn.com/v2/sports/football/leagues/college-football"
SITE="https://site.api.espn.com/apis/site/v2/sports/football/college-football"
MAX_TEAMS=20
WINDOW=5
GROUPS={
    "offensive_line":set("OL OT OG C OC G T LT RT LG RG IOL".split()),
    "defensive_line":set("DL DE DT NT EDGE IDL".split()),
    "linebackers":set("LB ILB OLB MLB SLB WLB MIKE WILL SAM".split()),
    "secondary":set("DB CB S FS SS SAF NB SCB NCB NICKEL STAR".split()),
    "quarterback":{"QB"},
    "skill":set("RB FB HB WR TE".split()),
    "special_teams":set("K PK P LS KOS KR PR".split()),
}
LABELS={"offensive_line":"Offensive line","defensive_line":"Defensive line","linebackers":"Linebackers",
        "secondary":"Secondary","quarterback":"Quarterback","skill":"Skill positions","special_teams":"Special teams"}


def groups(position):
    """Every group a position belongs to. Trackers write hybrids as LB/S or WR/PR."""
    parts=str(position or "").strip().upper().replace("-","/").split("/")
    return {k for p in parts for k,v in GROUPS.items() if p.strip() in v}


def unit(position):
    """The main group: the first one named that isn't special teams."""
    parts=str(position or "").strip().upper().replace("-","/").split("/")
    found=[k for p in parts for k,v in GROUPS.items() if p.strip() in v]
    return next((k for k in found if k!="special_teams"),found[0] if found else None)


DEFENSE={"defensive_line","linebackers","secondary"}
LISTED=("out","doubtful","in portal","questionable")


def athlete_id(row):
    athlete=row.get("athlete") or {}
    ref=re.search(r"/athletes/(\d+)(?:[/?]|$)",str(athlete.get("$ref") or ""))
    direct=str(athlete.get("id") or "")
    player=str(row.get("playerId") or "")
    ids={x for x in (ref.group(1) if ref else "",direct,player) if x.isdigit()}
    return next(iter(ids)) if len(ids)==1 else None


def parse_starters(payload):
    """A plausible completed starting list, not a list of everybody who played."""
    rows=payload.get("entries")
    if not isinstance(rows,list) or len(rows)<22:return None
    starts={}; seen=set()
    for row in rows:
        if not isinstance(row,dict):return None
        aid=athlete_id(row)
        if not aid or aid in seen:return None
        seen.add(aid)
        if row.get("starter") is True:
            if row.get("didNotPlay") is True or row.get("valid") is False:return None
            starts[aid]=str(row.get("displayName") or "")
    return starts if 16<=len(starts)<=28 else None


def roster_names(payload):
    """Current team roster identifies former starters by stable athlete ID;
    never fuzzy-match an abbreviated display name or match across teams."""
    result={}
    def walk(rows):
        for r in rows or []:
            if not isinstance(r,dict): continue
            if isinstance(r.get("items"),list):walk(r["items"]);continue
            aid=str(r.get("id") or ""); name=r.get("fullName") or r.get("displayName")
            if aid.isdigit() and name:
                pos=(r.get("position") or {}).get("abbreviation")
                result[aid]={"name":str(name),"position":pos}
    walk(payload.get("athletes"))
    return result


def fetch_history(games, reports, finished, before, now, box_profiles=None, fetch=None):
    """Bounded completed-game roster reads, prioritized for affected teams.
    Incomplete/failed feeds never become zero starts. A former player no longer
    in the current roster can still match by a full prior-report or box ID.
    """
    from data import http
    fetch=fetch or http.get
    targets={}
    for game in games:
        if game["start"]<=now:continue
        for side in ("home","away"):
            t=game[side]; tid=str(t["id"])
            rows=[x for x in reports.get(game["id"],[]) if x.get("team")==t["abbr"] and str(x.get("status")).lower() in LISTED]
            if rows:targets[tid]=max(targets.get(tid,0),sum(2 if unit(x.get("position")) in ("offensive_line","defensive_line","linebackers","secondary") else 1 for x in rows))
    ids=sorted(targets,key=lambda t:(-targets[t],t))[:MAX_TEAMS]
    earlier=finished[finished.day<before]
    plans={t:list(earlier[(earlier.h.astype(str)==t)|(earlier.a.astype(str)==t)].sort_values("start").gid.astype(str).tail(WINDOW)) for t in ids}
    jobs=[("roster",t,None) for t in ids]+[("game",t,gid) for t,gs in plans.items() for gid in gs]
    def one(job):
        kind,t,gid=job
        try:
            if kind=="roster": return job,roster_names(fetch(f"{SITE}/teams/{t}/roster",timeout=4,cache_seconds=6*3600))
            return job,parse_starters(fetch(f"{CORE}/events/{gid}/competitions/{gid}/competitors/{t}/roster",timeout=4,cache_seconds=7*86400))
        except Exception:return job,None
    with ThreadPoolExecutor(max_workers=8) as pool: results=dict(pool.map(one,jobs))
    out={}
    for t in ids:
        current=dict(results.get(("roster",t,None)) or {})
        players=dict(current)
        for aid,p in ((box_profiles or {}).get(t,{}).get("players") or {}).items():
            if aid not in players:players[aid]={"name":p["name"]}
        lists=[(gid,results.get(("game",t,gid))) for gid in plans[t]]
        covered=[(gid,ss) for gid,ss in lists if ss is not None]
        # The historical entry itself can identify a player only if a full
        # exact name matches later. Abbreviations never match a full name.
        for gid,ss in covered:
            for aid,name in ss.items():
                if aid not in players and name:players[aid]={"name":name}
        out[t]={"scheduled":len(plans[t]),"covered":len(covered),"games":[gid for gid,_ in covered],
                "players":players,"current_roster_ids":sorted(current),"starts":[{"game_id":gid,"players":sorted(ss)} for gid,ss in covered]}
    return out


def exposure(game,reports,history):
    """Positive prior starts associated with current OUT reports. Report
    total exposure by unit, including missing data and no double counting.
    No points assigned; the same evidence will be evaluated prospectively.
    """
    rows=[]; units=[]; seen=set()
    if not reports:return None
    for side in ("away","home"):
        t=game[side]; d=(history or {}).get(str(t["id"]),{})
        mine=[p for p in reports if p.get("team")==t["abbr"] and str(p.get("status")).lower() in LISTED]
        if not mine:continue
        group=defaultdict(list)
        for p in mine:
            pos=unit(p.get("position"))
            if not pos:continue
            name=name_key(p["player"])
            if not name or (t["abbr"],name) in seen:continue
            seen.add((t["abbr"],name))
            matches=[(i,v) for i,v in (d.get("players") or {}).items() if name_key(v.get("name"))==name]
            row={"team":t["abbr"],"player":p["player"],"position":p.get("position"),"unit":pos,
                 "covered_games":int(d.get("covered",0)),"scheduled_games":int(d.get("scheduled",0)),
                 "status":p.get("status") or "Out","source":p.get("source"),"source_checks":p.get("source_checks") or [],
                 "coverage":"unknown"}
            if len(matches)==1:
                aid,v=matches[0]
                # A conflicting current roster role is not silently accepted.
                if unit(v.get("position")) not in {None}|groups(p.get("position"))|(DEFENSE if pos in DEFENSE else set()):row["coverage"]="position_conflict"
                elif row["covered_games"]>=3 and row["covered_games"]==row["scheduled_games"]:
                    count=sum(aid in s["players"] for s in d["starts"])
                    row.update(athlete_id=aid,coverage="prior_starts",starts=count,
                               start_share=round(count/row["covered_games"],3))
                elif row["covered_games"]:
                    row["coverage"]="partial_history"
            elif len(matches)>1:row["coverage"]="ambiguous_name"
            rows.append(row)
            if str(p.get("status")).lower()=="out":group[pos].append(row)      # the unit counts, and the study built on them, stay with players who are out
        for pos,v in group.items():
            known=[x for x in v if x["coverage"]=="prior_starts"]
            units.append({"team":t["abbr"],"unit":pos,"label":LABELS[pos],"out_count":len(v),"matched_count":len(known),
                          "recent_regulars_out":sum(x["start_share"]>=.6 for x in known),
                          "starter_equivalents":round(sum(x["start_share"] for x in known),2) if known else None,
                          "unknown_count":len(v)-len(known)})
    return {"version":1,"source":"ESPN completed-game starting rosters + existing availability reports",
            "players":rows,"units":units,"points_applied":False,
            "note":"Starts measure past lineup involvement, not snaps or individual value. Missing/partial history is unknown; no assumption of absence or healthy replacements."} if rows else None


def pace_profiles(raw,finished,before,team_ids):
    """Actual prior offensive play counts, not a claim of a coaching effect.
    Recent 3 games vs preceding 5, same season, exact game/team keys.
    """
    import math
    from statistics import mean
    from research.college_tournament import box_lookup, box_features
    boxes=box_lookup("ncaaf",raw); games=finished[finished.day<before]; out={}
    for t in team_ids:
        t=str(t); seq=list(games[(games.h.astype(str)==t)|(games.a.astype(str)==t)].sort_values("start").itertuples())[-8:]
        rows=[]
        for g in seq:
            opp=str(g.a if str(g.h)==t else g.h)
            x,y=boxes.get((str(g.gid),t)),boxes.get((str(g.gid),opp))
            if x is None or y is None:rows.append(None);continue
            xf,yf=box_features("ncaaf",x,y,0),box_features("ncaaf",y,x,0)
            a,b=xf["pace"],yf["pace"]
            if not all(math.isfinite(v) and 25<=v<=130 for v in (a,b)):rows.append(None);continue
            rows.append((float(a),float(b)))
        if len(rows)==8 and all(x is not None for x in rows):
            last=rows[-3:]; prior=rows[:-3]
            recent=mean(x[0] for x in last); previous=mean(x[0] for x in prior)
            out[t]={"recent_games":3,"prior_games":5,"recent_offensive_plays":round(recent,1),
                    "prior_offensive_plays":round(previous,1),"change":round(recent-previous,1),
                    "recent_combined_plays":round(mean(sum(x) for x in last),1),
                    "prior_combined_plays":round(mean(sum(x) for x in prior),1)}
    return out


def read_pace(season,finished,before,team_ids):
    import io
    import pandas as pd
    from data import http
    url=f"https://github.com/sportsdataverse/sportsdataverse-data/releases/download/espn_cfb_team_box/team_box_{season}.csv"
    raw=pd.read_csv(io.BytesIO(http.get(url,as_json=False,cache_seconds=6*3600,timeout=10)),low_memory=False)
    return pace_profiles(raw,finished,before,team_ids)


def coaching_reports(games,articles,now):
    """Game-specific reported coaching changes, not point estimates.
    Only explicit statements from the ESPN feed about one tagged team and
    the named bowl; do not mistake a coaching search or rumor for a change.
    """
    from college_outs import _stamp, _words
    from urllib.parse import urlparse
    out={}
    phrases=r"\b(?:interim head coach|interim coach|new offensive coordinator|new defensive coordinator|will call (?:the )?plays|will handle play calling|will not coach|won t coach|will miss|stepped down|resigned|has been fired|was fired|has been dismissed|left (?:the|his) program)\b"
    uncertain=r"\b(?:could|might|may|rumou?r|expected|if|unclear|speculat\w*|whether|denied|potential)\b"
    for g in games:
        if g["start"]<=now:continue
        words=_words(g.get("note")); bowl=" ".join(words.split()[-2:])
        if not bowl or "bowl" not in bowl:continue
        rows=[]
        for a in articles:
            t=_stamp(a.get("published")); modified=_stamp(a.get("lastModified"))
            if not t or not now-timedelta(days=7)<=t<=now or (modified and modified>now):continue
            d=_words(a.get("description"))
            if bowl not in d or re.search(uncertain,d) or not re.search(phrases,d) or not re.search(r"\b(?:coach|coordinator|play calling)\b",d):continue
            tags={str(x.get("teamId") or (x.get("team") or {}).get("id")) for x in a.get("categories") or [] if x.get("type")=="team" and str(x.get("sportId"))=="23"}
            sides=[g[s] for s in ("home","away") if tags=={str(g[s]["id"])}]
            if len(sides)!=1:continue
            # Avoid generic 'will miss' referring to a player in a coach quote.
            if re.search(r"\b(?:will miss|will not coach|won t coach)\b",d) and not re.search(r"\b(?:coach|coordinator)(?: [a-z]+){0,4} (?:will miss|will not coach|won t coach)\b",d):continue
            url=(((a.get("links") or {}).get("web") or {}).get("href"))
            try: link=urlparse(url or "")
            except ValueError:continue
            if link.scheme!="https" or link.hostname not in ("www.espn.com","espn.com"):continue
            if any(r["url"]==url for r in rows):continue
            rows.append({"team":sides[0]["abbr"],"team_id":str(sides[0]["id"]),"event_id":str(g["id"]),
                         "published_at":t.isoformat(),"url":url,"source":"ESPN",
                         "detail":str(a.get("description") or "")[:500],"points_applied":False})
        if rows:out[str(g["id"])]=sorted(rows,key=lambda v:v["published_at"],reverse=True)[:4]
    return out


def record_pregame(study,cards,recent,now):
    """Prospective evidence ledger: last eligible pregame input, immutable
    after kickoff. Grade against completed scores, never train on a game
    using postgame news or today's result.
    """
    from datetime import datetime
    def stamp(s):
        try:
            v=datetime.fromisoformat(str(s).replace("Z","+00:00"))
            return v if v.tzinfo else None
        except (TypeError,ValueError):return None
    records=dict((study or {}).get("games") or {})
    for g in cards:
        if g.get("sport")!="ncaaf":continue
        start,at=stamp(g.get("start_utc")),stamp(g.get("snapshot_captured_at"))
        if not start or not at or not at<=now<start or g.get("result") or g.get("carried_snapshot"):continue
        if str(g.get("status")).upper() not in ("STATUS_SCHEDULED","STATUS_PRE_GAME","STATUS_PREGAME","SCHEDULED","PRE"):continue
        audit=g.get("availability_adjustment") or {}; context=audit.get("unit_exposure")
        pace=audit.get("pace_context") or {}; coach=audit.get("coaching_context") or []
        qb=audit.get("replacement_qbs") or []
        p=g.get("proj") or {}
        if not (context or pace or coach or qb) or not all(isinstance(p.get(k),(float,int)) for k in ("margin_home","total")):continue
        k=str(g["event_id"]); old=records.get(k)
        if old and old.get("start_utc")==g["start_utc"] and (old.get("result") or stamp(old.get("observed_at"))>=at):continue
        # Preserve the exact evidence that was available for this forecast,
        # including missing coverage. No prices or realized roster as inputs.
        records[k]={"event_id":k,"start_utc":g["start_utc"],"observed_at":g["snapshot_captured_at"],
                    "home":(g.get("home") or {}).get("abbr"),"away":(g.get("away") or {}).get("abbr"),
                    "forecast":{"margin_home":p["margin_home"],"total":p["total"]},"unit_exposure":context,
                    "pace":pace,"coaching":coach,"replacement_qbs":qb,
                    "availability_baseline":audit.get("baseline")}
    for g in [*cards,*recent]:
        k=str(g.get("event_id"));row=records.get(k);r=g.get("result") or {}
        if not row or row.get("result") or g.get("start_utc")!=row["start_utc"] or (g.get("home") or {}).get("abbr")!=row.get("home") or (g.get("away") or {}).get("abbr")!=row.get("away"):continue
        if not all(isinstance(r.get(x),(int,float)) for x in ("home_score","away_score")) or "FINAL" not in str(g.get("status")).upper():continue
        if not stamp(row.get("observed_at"))<stamp(row.get("start_utc"))<=now:continue
        m=r["home_score"]-r["away_score"];t=r["home_score"]+r["away_score"]
        records[k]={**row,"result":{"margin_home":m,"total":t},"errors":{"margin":round(m-row["forecast"]["margin_home"],3),"total":round(t-row["forecast"]["total"],3)}}
    # Keep several seasons' prospective game rows without an unbounded state.
    kept=sorted(records.values(),key=lambda r:r["start_utc"])[-5000:]
    return {"version":1,"method":"Latest timestamped pregame evidence; no market inputs",
            "graded":sum(bool(r.get("result")) for r in kept),"games":{r["event_id"]:r for r in kept}}
