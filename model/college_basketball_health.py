"""Free dated college hoops availability leads, exact roster identities and
prior-game minutes. A secondary report is not an official game lineup.
No inferred DNP from missing box scores, future data, or sportsbook lines.
"""
from __future__ import annotations
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import re

from college_outs import allowed, text, AGENT
from college_player_context import name_key
from models import college_availability as A

URL="https://www.covers.com/sport/basketball/ncaab/injuries"
ET=ZoneInfo("America/New_York")
STATUSES={"out":"Out","doubtful":"Doubtful","questionable":"Questionable","game time decision":"Game Time Decision","probable":"Probable"}
# Only exact school+nickname identities or explicitly known equivalent spellings.
TEAM_ALIASES={"connecticuthuskies":"uconnhuskies","longislandsharks":"longislanduniversitysharks",
              "liusharks":"longislanduniversitysharks","massachusettsminutemen":"umassminutemen"}
def norm_team(n):
    k=name_key(n)
    return TEAM_ALIASES.get(k,k)


def parse_page(page, now):
    """Parse only the named team sections on the dated public injury table.
    Infer year from the displayed page date, not from retrieval/refresh time.
    A missing or outdated title is an unavailable feed, not a healthy league.
    """
    title=re.search(r"<title[^>]*>(.*?)</title>",page,re.S|re.I)
    m=re.search(r"Full Report for ([A-Za-z]{3,9} \d{1,2}, \d{4})",text(title[1]) if title else "",re.I)
    if not m:return None
    try:
        date=datetime.strptime(m[1],"%b %d, %Y").date()
    except ValueError:
        try:date=datetime.strptime(m[1],"%B %d, %Y").date()
        except ValueError:return None
    if not 0<=(now.astimezone(ET).date()-date).days<=1:return None
    teams={}
    for section in re.findall(r"<section\b[^>]*>(.*?)</section>",page,re.S|re.I):
        header=re.search(r'<td\b[^>]*class=["\'][^"\']*covers-CoversSeasonInjuries-teamNameColumn[^"\']*["\'][^>]*>(.*?)</td>',section,re.S|re.I)
        if not header:continue
        team=norm_team(text(header[1].replace("<br>"," ")))
        if not team:continue
        rows=[]
        for tr in re.findall(r"<tr\b[^>]*>(.*?)</tr>",section,re.S|re.I):
            cells=re.findall(r"<td\b[^>]*>(.*?)</td>",tr,re.S|re.I)
            if len(cells)!=4:continue
            link=re.search(r'/sport/basketball/ncaab/players/\d+/([a-zA-Z0-9-]+)',cells[0])
            s=re.search(r"<b[^>]*>(.*?)</b>",cells[2],re.S|re.I)
            day=re.search(r"\(\s*\w{3},\s*([A-Za-z]{3}\s+\d{1,2})\s*\)",text(cells[2]))
            if not link or not s or not day:continue
            label=text(s[1]);status=STATUSES.get(label.split(" - ",1)[0].strip().lower())
            if not status:continue
            try:
                d=datetime.strptime(f"{day[1]} {date.year}","%b %d %Y").date()
                if d>date:d=d.replace(year=date.year-1)
            except ValueError:continue
            if (date-d).days>90:continue
            rows.append({"slug":link[1],"display":text(cells[0]),"position":text(cells[1]),"status":status,
                         "detail":label,"date":datetime.combine(d,datetime.min.time(),ET).isoformat()})
        if team in teams: # an ambiguous team section is not a match
            teams[team]=None
        else:teams[team]=rows
    if len(teams)<100:return None
    return {k:v for k,v in teams.items() if v is not None}


def refresh(saved, now, fetch=None, permitted=None):
    """One public page, at most every 15 minutes; never retimestamp stale data."""
    from data import http
    saved=saved or {}
    at=A.stamp(saved.get("attempted_at")); good=A.stamp(saved.get("checked_at"))
    if at and now-timedelta(minutes=15)<=at<=now:
        return saved if good and now-timedelta(minutes=45)<=good<=now else {"attempted_at":saved["attempted_at"]}
    try:
        if not (permitted or allowed)(URL):raise ValueError("robots policy")
        page=(fetch or (lambda u:http.get(u,as_json=False,headers=AGENT,timeout=6).decode("utf-8","replace")))(URL)
        teams=parse_page(page,now)
        if teams is None:raise ValueError("dated team-table coverage unavailable")
        return {"checked_at":now.isoformat(),"attempted_at":now.isoformat(),"teams":teams}
    except Exception as exc:
        print(f"WARNING: college basketball secondary injury source unavailable: {type(exc).__name__}")
        return {**(saved if good and now-timedelta(minutes=45)<=good<=now else {}),"attempted_at":now.isoformat()}


def player_histories(box,games,before,team_ids):
    """All scheduled earlier games must have plausible player-minute coverage.
    Preserve gaps as None so missed or incomplete boxes are not DNP evidence.
    """
    allowed=games[games.day<before]
    team_ids={str(t) for t in team_ids}
    b=box[box.t.isin(team_ids)].copy()
    by={(str(g),str(t)):x for (g,t),x in b.groupby(["gid","t"])}
    hist={}; identities={}
    for t in team_ids:
        sched=allowed[(allowed.h==t)|(allowed.a==t)].sort_values("start")
        ids=list(sched.gid.astype(str))
        candidates=defaultdict(set); names={}; boxes=[]
        for gid in ids:
            x=by.get((gid,t))
            # Exact identity and plausible complete team minutes (OT allowed).
            if x is None or x.p.duplicated().any() or not 185<=x["min"].sum()<=300 or len(x)<5:
                boxes.append(None);continue
            players={}
            for row in x.itertuples(index=False):
                pid=str(row.p);n=str(row.name);k=name_key(n)
                if not k:continue
                candidates[k].add(pid);names[pid]=n
                players[k]={"name":n,"id":pid,"mins":float(row.min),"pts":float(row.pts),"ast":float(row.ast),"reb":float(row.reb),"value":float(row.v)}
            boxes.append({"players":players,"coverage":{"basketball"}})
        identities[t]={k:{"id":next(iter(v)),"name":names[next(iter(v))]} for k,v in candidates.items() if len(v)==1}
        # Blank out ambiguous player names instead of allocating their production.
        for b in boxes:
            if b:
                b["players"]={A.key(names[v["id"]]):v for k,v in b["players"].items() if k in identities[t]}
        hist[t]=list(reversed(boxes[-5:]))
    return hist,identities


def reports(games,snapshot,identities,now):
    """Match full player slug to a unique previous player ID on the exact team.
    Recent single-source reports receive half weight; stale rows remain evidence
    only. No empty team section is proof a whole team is healthy.
    """
    checked=A.stamp(snapshot.get("checked_at"))
    if not checked or not now-timedelta(minutes=45)<=checked<=now:return {}
    out={}
    for g in games:
        if g["start"]<=now:continue
        rows=[]
        for side in ("home","away"):
            t=g[side];tid=str(t["id"]);listed=(snapshot.get("teams") or {}).get(norm_team(t["name"]),[])
            for x in listed:
                hit=(identities.get(tid) or {}).get(name_key(x["slug"]))
                if not hit:continue
                d=A.stamp(x["date"])
                if not d or d>now:continue
                # Date-only report freshness is deliberately short, especially
                # for changing/questionable statuses.
                max_age=timedelta(days=7 if x["status"]=="Out" else 2)
                rows.append({"team":t["abbr"],"team_id":tid,"player":hit["name"],"player_id":"espn:"+hit["id"],
                             "position":x["position"],"status":x["status"],"detail":x["detail"],"date":x["date"],
                             "source":"Covers (secondary report)","source_reliability":.5,"report_kind":"secondary",
                             "report_stale":now-d>max_age,"source_checks":[{"name":"Covers","url":URL,
                             "checked_at":checked.isoformat(),"reported":x["status"],"report_date":x["date"]}]})
        if rows:out[g["id"]]=rows
    return out


def replacement_value(name, boxes, unavailable):
    """Observed bench minutes and heavily shrunk box production, not measured
    on/off impact. Use only on a complete five-game minute history."""
    if len(boxes)<5 or any(not b for b in boxes[:5]):return None
    records=[b["players"] for b in boxes[:5]]
    all_players=set().union(*(set(x) for x in records))
    stats={}
    for k in all_players:
        m=sum(x.get(k,{}).get("mins",0) for x in records)
        v=sum(x.get(k,{}).get("value",0) for x in records)
        if m>0:stats[k]=(m/5,(v+100*.3)/(m+100)*40)
    if name not in stats or stats[name][0]<8:return None
    minutes,rate=stats[name]
    # Estimate the available bench burden, with room for additional minutes.
    # Prefer players who have already played in these games; no fictitious subs.
    pool=[(k,m,v) for k,(m,v) in stats.items() if k!=name and k not in unavailable and 4<=m<32]
    if not pool:return None
    pool.sort(key=lambda x:-x[1])
    remaining=minutes; v=0.; used=[]
    for k,m,r in pool:
        add=min(remaining,8.,40-m)
        if add<=0:continue
        used.append({"player":next(x[k]["name"] for x in records if k in x),"extra_minutes":round(add,1)})
        v+=add*r;remaining-=add
        if remaining<.01:break
    if remaining>.01:return None
    # Use the existing published rotation-margin coefficient; shrink the
    # actual additional estimate and preserve any prior absence already baked in.
    gap=max(0.,min(4.,.2439*(rate-v/minutes)*minutes/40))
    return {"expected_minutes":round(minutes,1),"player_value_per40":round(rate,2),
            "replacement_value_per40":round(v/minutes,2),"replacement_pool":used,
            "full_margin_estimate":round(gap,3)}
