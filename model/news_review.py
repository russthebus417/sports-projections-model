"""Targeted, bounded pregame news checks for model/market disagreements.

Headlines are discovery evidence, not verified injury reports. Existing verified
availability adjustments and weather challengers are surfaced separately. Nothing
here changes a forecast, an odds quote, a recorded play or a grading ledger.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import json
import math
from pathlib import Path
import re
from functools import lru_cache
from threading import Event
from urllib.parse import urlparse, parse_qs
from xml.etree import ElementTree as ET

VERSION = 6
MAX_SEARCHES = 10
MAX_REPORTS = 6
FAIL_RETRY = timedelta(minutes=15)
NEWS_URL = "https://news.google.com/rss/search"
BING_URL = "https://www.bing.com/news/search"
GOOGLE_LIMITED = Event()
BING_LIMITED = Event()
THRESHOLDS = {"soccer": (.5,.5), "nhl": (.5,.5), "mlb": (.75,.75), "nfl": (2.5,2.5),
              "nba": (3,3), "ncaaf": (3.5,3.5), "ncaab": (3.5,4), "ufc": (.5,.5)}
# Movement is its own signal, not proof of an injury or a faulty forecast.
MOVE_THRESHOLDS = {"soccer": (.5,.5), "nhl": (.5,.5), "mlb": (.75,.75), "nfl": (2.5,3),
                   "nba": (3,4), "ncaaf": (3,3.5), "ncaab": (3,4), "ufc": (.5,.5)}
ML_MOVE = .08  # absolute change in de-vigged consensus probability since our first observation
SPORT_TERMS = {"nfl":"NFL", "nba":"NBA", "nhl":"NHL", "mlb":"MLB", "ncaaf":"college football",
               "ncaab":"college basketball", "soccer":"soccer", "ufc":"UFC"}
CATEGORIES = [
    ("availability", r"\b(?:injur\w*|opt[ -]?outs?|opted out|ruled out|sidelined|suspend\w*|suspens\w*|transfer portal|withdraw\w*|scratch\w*|questionable|doubt\w*|inactive|return\w*|cleared|will miss|will play|won't play|not playing|will be without|out for|out vs|unavailable)\b"),
    ("weather", r"\b(?:weather|wind\w*|rain\w*|snow\w*|storm\w*|forecast|heat wave|roof closed)\b"),
    ("lineup", r"\b(?:starting lineups?|predicted lineups?|lineup news|team news|starting quarterback|first (?:career )?start|will start|set to start|backup quarterback|starting goalie|starting pitcher|depth chart|named starter|resting|rest day|minutes restriction|rotation change|pitcher change|qb change)\b"),
    ("coaching", r"\b(?:interim coach|coaching change|coach fired|coach resign\w*|coordinator leaves|coordinator departure|new head coach|play[ -]?calling|part\w* ways)\b"),
    ("schedule", r"\b(?:postpon\w*|cancel\w*|reschedul\w*|venue change|travel delay|flight delay)\b"),
]
# Exclude betting predictions, recaps and fantasy advice rather than treating
# another analyst's projected score as evidence of a real-world development.
FLUFF = re.compile(r"\b(?:best bets|betting (?:tips|predictions?|picks)|picks and odds|props to bet|fantasy|how to watch|where to watch|live stream|final score|recap|highlights)\b", re.I)


def parse_time(value):
    try:
        t = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return t.astimezone(timezone.utc) if t.tzinfo else None
    except (ValueError, TypeError):
        return None


def finite(x):
    return isinstance(x, (int,float)) and not isinstance(x,bool) and math.isfinite(x)


def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", str(s or "").lower()).strip()


def team_terms(team):
    # No abbreviations: e.g. 'VT' or 'LA' do not identify a team reliably.
    options = [str(team.get(k) or "").strip() for k in ("short","short_name","name","display_name")]
    return list(dict.fromkeys(s for s in options if len(norm(s)) >= 3))


def contains(title, terms):
    title = " " + norm(title) + " "
    return any(" "+norm(x)+" " in title for x in terms)


def nickname(team):
    """Query aliases only used for pro NBA/NHL matchups; never infer identity from abbreviations."""
    name = str(team.get("name") or "").strip()
    words = name.split()
    if len(words) < 2: return name
    suffix = " ".join(words[-2:])
    return suffix if suffix in ("Trail Blazers","Blue Jackets","Red Wings","Maple Leafs","Golden Knights") else words[-1]


def query_names(g):
    if g.get("sport") in ("nba","nhl"):
        names = [nickname(g[s]) for s in ("away","home")]
        if all(len(norm(x)) >= 3 for x in names) and norm(names[0]) != norm(names[1]): return names
    return [team_terms(g[s])[0] for s in ("away","home")]


def game_id(g):
    return str(g.get("sport"))+":"+str(g.get("event_id"))


def identity(g):
    return [g.get("start_utc"), (g.get("away") or {}).get("name"), (g.get("home") or {}).get("name")]


def eligible(g, now):
    start, stamp = parse_time(g.get("start_utc")), parse_time(g.get("snapshot_captured_at"))
    status=str(g.get("status") or "").upper()
    pre = status in ("","PRE","STATUS_PRE","SCHEDULED","PREGAME","PRE-GAME","PRE GAME","STATUS_SCHEDULED","STATUS_PRE_GAME","STATUS_PREGAME")
    if g.get("sport")=="soccer" and g.get("game_state")=="pre":
        pre = not any(x in status for x in ("CANCEL","POSTPON","FINAL","SUSPEND","HALFTIME","IN_PROGRESS","ABANDON"))
    elif g.get("game_state") not in (None,"pre"):
        pre = False
    return (g.get("sport") in THRESHOLDS and g.get("event_id") is not None and start and stamp
            and stamp <= now < start and start-now <= timedelta(hours=48)
            and not g.get("result") and not g.get("carried_snapshot")
            and pre
            and team_terms(g.get("away") or {}) and team_terms(g.get("home") or {}))


def gaps(g):
    """Same presentation thresholds as the matchup cards; scores only prioritize research."""
    p=g.get("proj") or {}; spread,total=THRESHOLDS[g["sport"]]; out={}
    for m in g.get("markets") or []:
        key=m.get("market"); c=m.get("consensus") or {}; mo=m.get("model") or {}
        if m.get("stale") or c.get("stale"): continue
        ln=c.get("line")
        if key=="total" and finite(ln) and finite(p.get("total")):
            value=abs(p["total"]-ln)/total
        elif key=="spread" and g["sport"] not in ("nhl","mlb") and finite(ln) and finite(p.get("margin_home")):
            value=abs(p["margin_home"]+ln)/spread
        elif key=="moneyline" or (key=="spread" and g["sport"] in ("nhl","mlb")):
            value=max((abs(mo["prob_"+s]-c["fair_prob_"+s])/.05
                for s in ("a","b","draw") if (s!="draw" or g["sport"]=="soccer")
                and finite(mo.get("prob_"+s)) and finite(c.get("fair_prob_"+s))
                and 0<=mo["prob_"+s]<=1 and 0<=c["fair_prob_"+s]<=1), default=0)
        else: continue
        if value>=1: out[key]=round(value,3)
    return out


def probabilities(g):
    """Only fresh, valid consensus probabilities; never use model probabilities."""
    for m in g.get("markets") or []:
        c = m.get("consensus") or {}
        if m.get("market") != "moneyline" or m.get("stale") or c.get("stale"): continue
        sides = ("a","b","draw") if g["sport"] == "soccer" else ("a","b")
        values = {x:c.get("fair_prob_"+x) for x in sides}
        if all(finite(v) and 0 <= v <= 1 for v in values.values()) and abs(sum(values.values())-1) < .03:
            return values
    return {}


def movement_signals(g, baseline):
    """Opening spread/total, or first observed fair moneyline; not causal."""
    out = {}; movement = g.get("movement") or {}; thresholds = MOVE_THRESHOLDS[g["sport"]]
    for m in g.get("markets") or []:
        key = m.get("market"); c = m.get("consensus") or {}
        if m.get("stale") or c.get("stale") or key not in ("spread","total"): continue
        opened, line = movement.get(key+"_open"), c.get("line")
        if not all(finite(v) for v in (opened,line)): continue
        delta = round(line-opened,4); cutoff = thresholds[0 if key == "spread" else 1]
        if abs(delta) >= cutoff:
            out[key] = {"baseline":"opening_line", "opening":opened,"current":line,"delta":delta,
                        "score":round(abs(delta)/cutoff,3)}
    first, current = baseline.get("probabilities") or {}, probabilities(g)
    for side in current:
        if not finite(first.get(side)): continue
        delta = round(current[side]-first[side],4)
        if abs(delta) >= ML_MOVE and abs(delta) > abs(out.get("moneyline",{}).get("delta",0)):
            out["moneyline"] = {"baseline":"first_observed", "opening":first[side], "current":current[side],
                               "delta":delta,"side":side,"observed_at":baseline.get("observed_at"),
                               "score":round(abs(delta)/ML_MOVE,3)}
    return out


def targeted_queries(g):
    """One match search + one search for each team; includes the other team's
    news even when it isn't mentioned in the title. Keep a strict request cap."""
    sport = g["sport"]
    terms = {
        "ncaaf":'injury OR opt-outs OR "transfer portal" OR quarterback OR "depth chart" OR coordinator OR "play calling" OR "head coach" OR "offensive line" OR "defensive line"',
        "nfl":'injury OR inactive OR "starting quarterback" OR "depth chart"',
        "ncaab":'injury OR suspension OR lineup OR availability',
        "nba":'injury OR resting OR lineup OR "minutes restriction"',
        "nhl":'injury OR scratch OR "starting goalie" OR lineup',
        "mlb":'injury OR lineup OR "starting pitcher" OR scratch',
        "soccer":'injury OR suspension OR "team news" OR lineup',
        "ufc":'injury OR replacement OR withdrawal OR "weight cut" OR weigh-in',
    }[sport]
    return [query(g)] + [f'"{team_terms(g[side])[0].replace(chr(34),"")}" {SPORT_TERMS[sport]} ({terms}{known_qbs(g,side)}) when:7d'
                         for side in ("away","home")]


def known_qbs(g, side):
    # Search named players as well as generic injury terms; the results
    # remain discovery only. No model number is assigned to a headline.
    if g["sport"] not in ("nfl","ncaaf"): return ""
    qbs=[str(p.get("player") or "").replace(chr(34),"")[:80] for p in g.get("injury_report") or []
         if p.get("team")==g[side].get("abbr") and (p.get("starting_qb") or p.get("position")=="QB")]
    # The newly measured recently starting linemen/defenders deserve named
    # followup searches, not just QB headlines or aggregate injury counts.
    ux=(g.get("availability_adjustment") or {}).get("unit_exposure") or {}
    regulars=[str(x.get("player") or "").replace(chr(34),"")[:80] for x in ux.get("players") or []
              if x.get("team")==g[side].get("abbr") and x.get("coverage")=="prior_starts" and x.get("start_share",0)>=.6 and x.get("unit") in ("offensive_line","defensive_line","linebackers","secondary")]
    return "".join(f' OR "{name}"' for name in list(dict.fromkeys(qbs[:2]+regulars[:2])) if name)



def query(g):
    a,h=query_names(g)
    # RSS search is public. One match-specific request, not a paid web-search API.
    return f'"{a.replace(chr(34),"")}" "{h.replace(chr(34),"")}" {SPORT_TERMS[g["sport"]]} when:7d'


def bing_query(g):
    a,h=query_names(g)
    if g["sport"]=="soccer":
        # These sites call it football and "team news"; requiring "soccer injury
        # lineup" produced an empty feed for Hull/Leeds despite published news.
        return f'"{a}" "{h}" injuries suspensions'
    q=query(g).replace(" when:7d","")
    if g["sport"] in ("nfl","ncaaf") and "total" in gaps(g):
        return q.replace("college football","football").replace(" NFL"," football")+" weather"
    return q+" injury news"


def safe_link(value):
    try:
        p=urlparse(value or "")
        return value if p.scheme=="https" and p.netloc and not p.username and not p.password and len(value)<=2000 else None
    except ValueError:
        return None


def article_link(value):
    try:
        p=urlparse(value or "")
        if p.hostname in ("bing.com","www.bing.com") and p.path=="/news/apiclick.aspx":
            value=(parse_qs(p.query).get("url") or [""])[0]
        return safe_link(value)
    except ValueError:
        return None


def parse_rss(raw, g, now):
    if len(raw)>2_000_000 or b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise ValueError("unsafe or oversized RSS")
    root=ET.fromstring(raw)
    channel=root.find("channel")
    if root.tag!="rss" or channel is None: raise ValueError("not RSS")
    away,home=(team_terms(g[s]) for s in ("away","home"))
    reports=[]; seen=set(); per_source={}
    for item in channel.findall("item"):
        source=next((el for el in item if el.tag.split("}")[-1].lower()=="source"),None); publisher=(source.text or "").strip() if source is not None else ""
        title=(item.findtext("title") or "").strip()
        if publisher and title.endswith(" - "+publisher): title=title[:-len(publisher)-3]
        try:
            stamp=parsedate_to_datetime(item.findtext("pubDate"))
            if stamp.tzinfo is None: continue
            stamp=stamp.astimezone(timezone.utc)
        except (TypeError,ValueError,OverflowError,AttributeError):
            continue
        if not now-timedelta(days=7)<=stamp<=now or not publisher or not title or FLUFF.search(title): continue
        a,h=contains(title,away),contains(title,home)
        if g.get("sport") in ("nba","nhl"):
            # Nicknames alone can be ambiguous (e.g. Kings); require both clubs.
            an,hn=query_names(g)
            if contains(title,[an]) and contains(title,[hn]): a=h=True
        # A soccer preview entitled "prediction, team news" can be useful for
        # discovery, not for its prediction. Continue to exclude betting advice.
        if re.search(r"\bpredictions?\b",title,re.I) and not (g.get("sport")=="soccer" and a and h and re.search(r"\bteam news\b",title,re.I)): continue
        if not (a or h): continue
        # A snippet can flag a topic for an explicitly named matchup, but
        # neither headlines nor snippets establish facts.
        topic=title+" "+re.sub(r"<[^>]*>"," ",item.findtext("description") or "")[:600] if a and h else title
        kinds=[k for k,pat in CATEGORIES if re.search(pat,topic,re.I)]
        if "schedule" in kinds and re.search(r"\b(?:parade|fan fest|pep rally|tailgate|concert|press conference)\b",title,re.I):
            kinds.remove("schedule")
        if not kinds: continue
        # Weather and schedule are matchup-specific; team-specific reports
        # about an injury/lineup/coaching decision can still merit review.
        if not(a and h):
            if not any(k in kinds for k in ("availability","lineup","coaching")): continue
        link=article_link(item.findtext("link"))
        fingerprint=norm(title)
        if not link or not fingerprint or fingerprint in seen: continue
        seen.add(fingerprint)
        reports.append({"title":title[:280],"publisher":publisher[:100],"url":link,
                        "published_at":stamp.isoformat(),"categories":kinds,
                        "scope":"matchup" if a and h else "team",
                        "teams":[g[s]["abbr"] for s,x in (("away",a),("home",h)) if x]})
    reports.sort(key=lambda r:r["published_at"],reverse=True)
    out=[]
    for r in reports:
        src=norm(r["publisher"])
        if per_source.get(src,0)>=2: continue
        per_source[src]=per_source.get(src,0)+1
        out.append(r)
        if len(out)>=MAX_REPORTS: break
    return out


# Reporters' own public posts, read from Bluesky's free, open feed. Searching all posts isn't open to us, so we read accounts that post news daily.
SOCIAL_URL = "https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed"
SOCIAL = {"nfl": [("rapsheet.bsky.social", "Ian Rapoport on Bluesky")], "nhl": [("dailyfaceoff.bsky.social", "Daily Faceoff on Bluesky")], "nba": [("scottagness.bsky.social", "Scott Agness on Bluesky")]}


@lru_cache(None)
def posts(sport):
    """This run's recent posts for a sport: (text, time, link, publisher). Read once a run."""
    import requests
    out=[]
    for who,name in SOCIAL.get(sport,()):
        try:
            r=requests.get(SOCIAL_URL,params={"actor":who,"limit":50,"filter":"posts_no_replies"},timeout=(2,5),headers={"User-Agent":"Russdex pregame news monitor"}); r.raise_for_status()
            for x in r.json().get("feed") or []:
                if x.get("reason"): continue      # a repost
                p=x.get("post") or {}; rec=p.get("record") or {}; key=str(p.get("uri") or "").rsplit("/",1)[-1]
                if rec.get("text") and re.fullmatch(r"[a-z0-9]+",key): out.append((rec["text"],rec.get("createdAt"),f"https://bsky.app/profile/{who}/post/{key}",name))
        except (requests.RequestException,ValueError,AttributeError): print(f"Posts unavailable: {name}")
    return out


def social_reports(g, now, rows):
    """Posts that name one of these teams and say something about who plays."""
    out=[]; sides={s:team_terms(g[s])+([nickname(g[s])] if g["sport"] in ("nfl","nba","nhl") else []) for s in ("away","home")}
    for text,at,link,name in rows:
        t=parse_time(at); title=re.sub(r"\s+"," ",re.sub(r"https?://\S+","",text).replace("#","")).strip()
        if not t or not now-timedelta(days=2)<=t<=now or FLUFF.search(title): continue
        teams=[g[s]["abbr"] for s in ("away","home") if contains(title,sides[s])]; kinds=[k for k,pat in CATEGORIES if re.search(pat,title,re.I)]
        if not teams or not any(k in kinds for k in ("availability","lineup","coaching")): continue
        out.append({"title":title[:277]+("..." if len(title)>277 else ""),"publisher":name,"url":link,"published_at":t.isoformat(),"categories":kinds,"scope":"matchup" if len(teams)==2 else "team","teams":teams})
    return out


def search(g, now):
    # A successful feed isn't proof of completeness. Search all three scopes,
    # using the alternate provider on failure/empty results. Cap requests and
    # respect provider rate limits across the whole refresh.
    import os
    if os.getenv("SPORTS_MODEL_OFFLINE"): raise RuntimeError("offline")
    import requests
    headers={"User-Agent":"Russdex pregame news monitor","Accept":"application/rss+xml"}
    queries=targeted_queries(g); reports=[]; providers=set(); checked=0
    for i,q in enumerate(queries):
        successful=False
        for url, limited, name in ((NEWS_URL,GOOGLE_LIMITED,"Google News RSS"),(BING_URL,BING_LIMITED,"Bing News RSS")):
            if limited.is_set(): continue
            try:
                if url==NEWS_URL:
                    params={"q":q,"hl":"en-US","gl":"US","ceid":"US:en"}
                else:
                    # Bing's RSS search uses simpler phrases. Do not turn
                    # a football total discrepancy into a weather-only query.
                    bq=(query(g).replace(" when:7d","")+" news" if i==0 else
                        f'"{team_terms(g[("away","home")[i-1]])[0]}" {SPORT_TERMS[g["sport"]]} injury lineup availability'+known_qbs(g,("away","home")[i-1]))
                    params={"q":bq,"format":"rss"}
                r=requests.get(url,params=params,timeout=(2,4),headers=headers)
                if r.status_code==429: limited.set()
                r.raise_for_status(); found=parse_rss(r.content,g,now)
                providers.add(name); successful=True; reports.extend(found)
                if found: break
            except (requests.RequestException,ValueError,ET.ParseError):
                continue
        checked+=int(successful)
    mine=social_reports(g,now,posts(g["sport"])) if g["sport"] in SOCIAL else []
    if mine: reports=mine+reports; providers.add("Bluesky")
    if not checked and not mine: raise RuntimeError("news search providers unavailable")
    result=[]; seen=set(); sources={}
    # Preserve discovery from each scope instead of letting one source
    # flood the list. All reports remain unverified headlines.
    for r in reports:
        key=norm(r["title"]); source=norm(r["publisher"])
        if key in seen or sources.get(source,0)>=2: continue
        seen.add(key); sources[source]=sources.get(source,0)+1; result.append(r)
    # Round-robin team and matchup coverage before extra reports from a scope.
    scopes={}
    for r in result: scopes.setdefault(tuple(r["teams"]),[]).append(r)
    result=[]
    while len(result)<MAX_REPORTS and any(scopes.values()):
        for group in scopes.values():
            if group and len(result)<MAX_REPORTS: result.append(group.pop(0))
    result.sort(key=lambda r:r["published_at"],reverse=True)
    return result," + ".join(sorted(providers))+f" · {checked}/3 search scopes reached"


def evidence(g):
    """Expose facts already used by the existing model, plus a separate test estimate."""
    audit=g.get("availability_adjustment") or {}; baseline=audit.get("baseline") or {}; p=g.get("proj") or {}
    players=[]
    for row in g.get("injury_report") or []:
        if not isinstance(row,dict) or not row.get("player"): continue
        players.append({k:row.get(k) for k in ("team","player","position","status","detail","source","date","source_checks","replacement")})
        if len(players)>=12: break
    changes={}
    for key in ("margin_home","total","home_win_prob"):
        old,new=baseline.get(key),p.get(key)
        if finite(old) and finite(new):
            changes[key]={"before":old,"current":new,"delta":round(new-old,4)}
    wx=g.get("football_challenger") or {}; w=wx.get("weather") or {}; test=(wx.get("variants") or {}).get("weather") or {}
    weather={k:w.get(k) for k in ("status","venue","roof","temperature_2m","wind_speed_10m","wind_gusts_10m","precipitation_probability","precipitation","time_utc")} if w else None
    if weather:
        weather["source"]="Open-Meteo forecast at event venue"
        weather["captured_at"]=wx.get("captured_at")
        weather["test"]={k:v for k,v in test.items() if isinstance(v,dict) and all(finite(v.get(f)) for f in ("baseline","challenger","delta"))}
    limits=list(audit.get("limitations") or [])
    coverage=g.get("availability_coverage") or {}
    if coverage.get("detail"): limits.append(coverage["detail"])
    return {"availability":{"reports":players, "changes":changes,
                             "limitations":limits[:5],
                             "forecast_captured_at":g.get("snapshot_captured_at"),"tested":audit.get("tested"),"player_context":audit.get("player_context"),"replacement_qbs":audit.get("replacement_qbs") or [],"unit_exposure":audit.get("unit_exposure"),"pace_context":audit.get("pace_context"),"coaching_context":audit.get("coaching_context") or [],"player_impact":(audit.get("players") or [])[:20],"source":"Existing availability model"},
            "weather":weather, "live_player_inputs":g.get("player_inputs")}


def investigate(g, line_insights, now):
    """Separate book consensus, timing clues and the *actual* remaining forecast gap.
    The line-insights history is observation, never an input to the prediction.
    """
    from line_insights import quotes, current_value
    board=line_insights or {}
    stamp=parse_time(board.get("updated_at"))
    record=(board.get("games") or {}).get(game_id(g)) or {}
    valid=(stamp and now-timedelta(minutes=30)<=stamp<=now and
            parse_time(record.get("start_utc"))==parse_time(g.get("start_utc")))
    result={}; proj=g.get("proj") or {}; baseline=(g.get("availability_adjustment") or {}).get("baseline") or {}
    for m in g.get("markets") or []:
        k=m.get("market"); c=m.get("consensus") or {}
        if k not in ("spread","total","moneyline") or m.get("stale") or c.get("stale"): continue
        q=quotes(g,k); v=current_value(g,k,q)
        row={"book_count":len(q),"books":[{"name":n,"value":x["v"]} for n,x in q.items()],
             "market_notes":[],"timing_clues":[],"cause":"unconfirmed"}
        if finite(v) and q:
            row["current"]=v; row["range"]=round(max(x["v"] for x in q.values())-min(x["v"] for x in q.values()),3)
            row["agree_count"]=sum(abs(x["v"]-v)<.001 for x in q.values())
        e=(record.get("explanations") or {}).get(k) or {}
        if valid and finite(v) and finite(e.get("to")) and abs(e["to"]-v)<.001:
            row["market_notes"]=[str(x) for x in (e.get("market_notes") or [])[:5]]
            for reason in (e.get("reasons") or [])[:8]:
                if reason.get("kind") in ("injury","suspension","starter","weather","venue","team_news"):
                    row["timing_clues"].append(str(reason.get("text") or ""))
                elif reason.get("kind") in ("steam","betting_splits"):
                    row["market_notes"].append(str(reason.get("text") or ""))
            row["history_updated_at"]=stamp.isoformat()
        metric="margin_home" if k=="spread" else "total" if k=="total" else "home_win_prob"
        market=c.get("fair_prob_b") if k=="moneyline" else c.get("line")
        if k=="spread" and finite(market): market=-market
        if k=="spread" and g["sport"] in ("nhl","mlb"): market=None
        # A pre-news baseline isn't an opening-time forecast. Compare both to
        # today's quote, never claim the delta explains the size of the move.
        if finite(market) and finite(proj.get(metric)):
            factor=100 if k=="moneyline" else 1
            row["remaining_gap"]=round(abs(proj[metric]-market)*factor,2)
            row["gap_units"]="percentage points" if k=="moneyline" else "points"
            if finite(baseline.get(metric)):
                row["before_gap"]=round(abs(baseline[metric]-market)*factor,2)
                row["forecast_before"]=baseline[metric]; row["forecast_after"]=proj[metric]
        result[k]=row
    return result


def run(dash, state, now, fetch=search, budget=MAX_SEARCHES, line_insights=None):
    records=state.get("records") or {}
    # Do not accumulate indefinitely or accidentally attach an old opponent's reports.
    records={k:v for k,v in records.items() if (parse_time(v.get("attempted_at")) or now-timedelta(days=9))>=now-timedelta(days=3)}
    targets=[]; baselines={}; old_baselines=state.get("market_baselines") or {}; signals={}
    def record(g):
        k=game_id(g); r=records.get(k) or {}
        return r if r.get("identity")==identity(g) else {}
    for g in dash.get("slate") or []:
        g.pop("news_review",None)
        if not eligible(g,now): continue
        key=game_id(g); b=old_baselines.get(key) or {}
        bt=parse_time(b.get("observed_at"))
        if b.get("identity") != identity(g) or not bt or bt > now or not b.get("probabilities"):
            b={"identity":identity(g),"observed_at":g["snapshot_captured_at"],"probabilities":probabilities(g)}
        baselines[key]=b
        moves=movement_signals(g,b); gaps_now=gaps(g); signals[key]=(gaps_now,moves)
        markets={**gaps_now}
        for k,v in moves.items(): markets[k]=max(markets.get(k,0),v["score"])
        if not markets: continue
        r=record(g); attempt=parse_time(r.get("attempted_at")) if r.get("search_version")==VERSION else None
        near=parse_time(g["start_utc"])-now<=timedelta(hours=4)
        interval=FAIL_RETRY if r.get("status")=="unavailable" else timedelta(minutes=20 if near else 45)
        if not attempt or now-attempt>=interval:
            # Oldest (or never checked) first, then biggest gap. No starvation.
            targets.append((attempt or datetime.min.replace(tzinfo=timezone.utc),-max(markets.values()),g))
    targets.sort(key=lambda x:(x[0],x[1],game_id(x[2])))
    def one(g):
        old=record(g); stamp=now.isoformat()
        try:
            result=fetch(g,now)
            reports,source=result if isinstance(result,tuple) else (result,"News RSS")
            return game_id(g),{"identity":identity(g),"search_version":VERSION,"attempted_at":stamp,"checked_at":stamp,
                    "status":"reports_found" if reports else "no_relevant_reports","reports":reports,"source":source}
        except Exception as e:
            print(f"News lookup unavailable {game_id(g)}: {type(e).__name__}")
            return game_id(g),{"identity":identity(g),"search_version":VERSION,"attempted_at":stamp,"checked_at":old.get("checked_at"),
                    "status":"unavailable","reports":old.get("reports") or [],"source":old.get("source")}
    with ThreadPoolExecutor(max_workers=5) as pool:
        records.update(pool.map(one,[x[2] for x in targets[:budget]]))
    for g in dash.get("slate") or []:
        if not eligible(g,now): continue
        gap, moves=signals.get(game_id(g),({},{}))
        if not gap and not moves: continue
        r=record(g); checked=parse_time(r.get("checked_at")); fresh=checked and now-checked<=timedelta(minutes=90)
        g["news_review"]={"version":VERSION,"status":r.get("status") if r else "queued",
                          "checked_at":r.get("checked_at"),"attempted_at":r.get("attempted_at"),
                          "fresh":bool(fresh),"markets":list(dict.fromkeys([*gap,*moves])), "gap_markets":list(gap), "movement":moves,
                          "movement_cause":"unconfirmed" if moves else None, "investigation":investigate(g,line_insights,now),
                          "reports":(r.get("reports") or []) if checked and now-checked<=timedelta(hours=6) else [],"evidence":evidence(g),
                          "source":r.get("source") or "News RSS","headlines_only":True}
    return dash,{"version":VERSION,"records":records,"market_baselines":baselines}


def write(path,data):
    tmp=path.with_suffix(".news.tmp"); tmp.write_text(json.dumps(data,allow_nan=False,separators=(",",":"))+"\n"); tmp.replace(path)


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--dashboard",required=True,type=Path); p.add_argument("--state",required=True,type=Path); p.add_argument("--line-insights",type=Path)
    a=p.parse_args(); d=json.loads(a.dashboard.read_text())
    try: state=json.loads(a.state.read_text()) if a.state.exists() else {}
    except (OSError,ValueError): state={}
    try: line_insights=json.loads(a.line_insights.read_text()) if a.line_insights else {}
    except (OSError,ValueError): line_insights={}
    d,state=run(d,state,datetime.now(timezone.utc),line_insights=line_insights)
    completed=datetime.now(timezone.utc)
    for g in d.get("slate") or []:
        if not eligible(g,completed): g.pop("news_review",None)
    write(a.state,state); write(a.dashboard,d)
    print("News review:",sum(bool(g.get("news_review")) for g in d.get("slate",[])),"disagreement or movement games")


if __name__=="__main__":
    main()
