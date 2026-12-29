"""Official MLB API pregame research inputs. Fail closed."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from functools import lru_cache
from data import mlb, http
from models.ice_diamond_context import lineup_delta, relief_pitches, bullpen_delta
import config

@lru_cache(maxsize=4)
def hitting(season, group):
    path="/stats" if group=="player" else "/teams/stats"
    j=http.get(mlb.BASE+path,params={"stats":"season","group":"hitting","sportIds":1,"season":season,"playerPool":"ALL","limit":2000},cache_seconds=3600)
    out={}
    for st in j.get("stats",[]):
        for sp in st.get("splits",[]):
            try:
                pid=sp["player" if group=="player" else "team"]["id"]
                pa=float(sp["stat"]["plateAppearances"])
                ops=float(sp["stat"]["ops"])
                if pa>0 and .3<=ops<=1.5 and (pid not in out or pa>out[pid][0]):
                    out[pid]=(pa,ops)
            except (KeyError,TypeError,ValueError):
                continue
    return out

def ratings(season, group):
    current,prior=hitting(season,group),hitting(season-1,group)
    out={}
    for pid in current.keys()|prior.keys():
        n,x=current.get(pid,(0,0)); p,y=prior.get(pid,(0,0))
        if n+.5*p>=50:
            k=150 if group=="player" else 500
            out[pid]=(n*x+.5*p*y+k*.720)/(n+.5*p+k)
    return out

@lru_cache(maxsize=8)
def games(day):
    data=mlb.schedule(date=day,hydrate="team")
    if "dates" not in data:
        raise ValueError("missing schedule")
    return [g for d in data["dates"] for g in d["games"]]

def ids(g):
    return {s:g["teams"][s]["team"]["id"] for s in ("home","away")}

def recent_relief(day, tid):
    days=[]
    for lag in (1,2,3):
        daily={}
        for g in games((day-timedelta(days=lag)).isoformat()):
            if tid not in ids(g).values():
                continue
            if g.get("status",{}).get("abstractGameState")!="Final":
                return None
            side=next(s for s,v in ids(g).items() if v==tid)
            work=relief_pitches(mlb.boxscore(g["gamePk"])["teams"][side])
            if work is None:
                return None
            for pid,p in work.items():
                daily[pid]=daily.get(pid,0)+p
        days.append(daily)
    return days

def posted_order(box, side, team_id, player_ratings, team_rating, mu):
    """The official preview box's nine explicitly posted starters, not a depth chart."""
    block=(box.get("teams") or {}).get(side) or {}
    out={"source":"MLB Stats API preview box score","status":"not_posted","players":[]}
    if (block.get("team") or {}).get("id")!=team_id:
        return {**out,"status":"team_mismatch"}
    order=block.get("battingOrder")
    if not isinstance(order,list) or len(order)!=9 or not all(type(pid) is int and pid>0 for pid in order) or len(set(order))!=9:
        return out
    for slot,pid in enumerate(order,1):
        row=(block.get("players") or {}).get("ID"+str(pid)) or {}
        person=row.get("person") or {}
        if person.get("id")!=pid or not person.get("fullName"):
            return {**out,"status":"identity_incomplete","players":[]}
        position=row.get("battingOrder")
        if position not in (None,"",str(slot*100),slot*100):
            return {**out,"status":"order_conflict","players":[]}
        out["players"].append({"slot":slot,"player_id":pid,"name":person["fullName"],"ops":round(player_ratings[pid],3) if pid in player_ratings else None})
    out["status"]="posted"
    out["rated"]=sum(p["ops"] is not None for p in out["players"])
    out["team_ops"]=round(team_rating,3) if team_rating is not None else None
    effect=lineup_delta(order,player_ratings,team_rating,mu)
    if effect:
        out.update(effect)
    else:
        out["detail"]="Insufficient prior hitter ratings; no numerical test."
    return out


def research_inputs(game,ctx,season,h_st,a_st,mu_h,mu_a,h_pen,a_pen,pf,fips):
    now=datetime.now(timezone.utc)
    if not game.start_utc or not now<game.start_utc<now+timedelta(hours=48):
        return {}
    pk=(ctx.extra or {}).get("mlb_game_pk")
    h,a=h_st.get("team_id"),a_st.get("team_id")
    if not pk or not h or not a:
        return {}
    day=game.start_utc.astimezone(ZoneInfo(config.LOCAL_TZ)).date()
    out={}
    try:
        today=games(day.isoformat())
        matched=[g for g in today if ids(g)=={"home":h,"away":a} and g.get("gamePk")==pk]
        if len(matched)!=1:
            return {}
        sched=matched[0]
        start=datetime.fromisoformat(sched["gameDate"].replace("Z","+00:00"))
        if not now<start or abs((start-game.start_utc).total_seconds())>1800 or sched.get("status",{}).get("abstractGameState")!="Preview":
            return {}
    except Exception:
        return {}
    try:
        box=http.get(f"{mlb.BASE}/game/{pk}/boxscore",cache_seconds=120)
        # Read the posted lineups even if the hitting stats source fails.
        try:
            players,teams=ratings(season,"player"),ratings(season,"team")
        except Exception:
            players,teams={},{}
        out["batting_orders"]={}
        for side,tid,mu in (("home",h,mu_h),("away",a,mu_a)):
            order=posted_order(box,side,tid,players,teams.get(tid),mu)
            order["game_pk"]=pk
            order["source_url"]=f"https://www.mlb.com/gameday/{pk}"
            order["checked_at"]=now.isoformat()
            out["batting_orders"][side]=order
            if order.get("status")=="posted" and "delta" in order:
                out[side+"_lineup"]={k:order[k] for k in ("delta","lineup_ops","team_ops","rated")}
    except Exception:
        pass
    for side,tid,pen in (("home",h,h_pen),("away",a,a_pen)):
        try:
            days=recent_relief(day,tid)
            if days is not None:
                out[side+"_bullpen"]=bullpen_delta(days,fips,pen,pf)
        except Exception:
            pass
    return out
