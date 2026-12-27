"""Forward-only paper ledger, separate from live dashboard and bet selection."""
from __future__ import annotations
import argparse
from collections import defaultdict
from datetime import datetime,date,timedelta,timezone
import io,json,math
from pathlib import Path
import pandas as pd
from research.next_stage import load_ufc, namekey, sigmoid, XG_URL, LEAGUES_XG, league_rows, lag_replay, league_forecast
from research.extended_sports_audit import download, probability_metrics
from forecast_tracker import iso, finite, probability, write, blend
from research import asa_mls, ufc_opposition

VERSION=1

def identity(g):
    def side(k):
        s=g.get(k) or {}
        return str(s.get("athlete_id") or s.get("team_id") or s.get("abbr") or "")
    return [side("home"),side("away")]

def matchup_key(g):
    ids=identity(g)
    return str(g.get("sport"))+":"+str(g.get("event_id")) if all(ids) and g.get("event_id") else None

def unique_names(state):
    table=defaultdict(list)
    for n,v in state.items():table[namekey(n)].append(v)
    return {k:v[0] for k,v in table.items() if k and len(v)==1}

def ufc_prediction(g,states,day):
    h,a=(states.get(namekey((g.get(k) or {}).get("name",""))) for k in ("home","away"))
    if h is None or a is None or min(h.minutes,a.minutes)<15 or min(h.wins+h.losses,a.wins+a.losses)<2:return None
    raw=sigmoid(h.record_rating()-a.record_rating())
    p=sigmoid(h.record_rating()-a.record_rating()+h.defense()-a.defense()+h.layoff(day)-a.layoff(day))
    return {"candidate":[p,1-p],"record_only":[raw,1-raw],"details":{"home_prior_minutes":round(h.minutes,1),"away_prior_minutes":round(a.minutes,1),
                      "home_last_fight":str(h.last),"away_last_fight":str(a.last)}}

def soccer_prediction(g,state,now):
    code=(g.get("soccer") or {}).get("league_code")
    if code not in state:return None
    lg,latest,goals,xg,counts=state[code]
    if (now.date()-latest).days>45:return None
    h,a=[namekey((g.get(k) or {}).get("name","")) for k in ("home","away")]
    if not h or not a or h==a or min(counts.get(h,0),counts.get(a,0))<5:return None
    if not goals[h].last or not goals[a].last or max((now.date()-goals[h].last).days,(now.date()-goals[a].last).days)>90:return None
    xp,_,_=league_forecast(xg[h],xg[a],lg)
    gp,_,_=league_forecast(goals[h],goals[a],lg)
    return {"candidate":[.5*a+.5*b for a,b in zip(xp,gp)],"delayed_xg":xp,"archive_goals":gp,
            "details":{"latest_archive_match":str(latest),"home_xg_matches":counts[h],"away_xg_matches":counts[a],"source_lag_days":30}}

def probs(v):
    if not v or not all(probability(x) for x in v) or abs(sum(v)-1)>.005:return None
    z=sum(v)
    return [float(x/z) for x in v]

def card_probabilities(g):
    p=g.get("proj") or {}
    ml=next((m for m in g.get("markets") or [] if m.get("market")=="moneyline"),{})
    cons=ml.get("consensus") or {}
    if g["sport"]=="soccer":
        base=probs([p.get("home_win_prob"),p.get("draw_prob"),p.get("away_win_prob")])
        market=probs([cons.get("fair_prob_b"),cons.get("fair_prob_draw"),cons.get("fair_prob_a")])
    else:
        h=p.get("home_win_prob");m=cons.get("fair_prob_b")
        base=probs([h,1-h]) if probability(h) else None
        market=probs([m,1-m]) if probability(m) else None
    fresh=any(not b.get("stale",True) and finite(b.get("quote_age_min")) and 0<=b["quote_age_min"]<=90 for b in ml.get("books") or [])
    return base,market if fresh else None

def update(dash,ledger,now,ufc,soccer,feed_status,mls=None,opposition=None):
    if ledger.get("version",VERSION)!=VERSION:raise ValueError("unsupported shadow ledger")
    ledger["version"]=VERSION; records=ledger.setdefault("games",{}); skipped=defaultdict(int)
    for g in dash.get("slate") or []:
        sport=g.get("sport")
        if sport not in ("ufc","soccer"):continue
        start=iso(g.get("start_utc"));captured=iso(g.get("snapshot_captured_at"));k=matchup_key(g)
        if not k or not start or not captured or not captured<=now<start or now-captured>timedelta(hours=3) or g.get("result") or g.get("carried_snapshot"):continue
        if start-now>timedelta(days=7 if sport=="ufc" else 2):continue
        is_mls=sport=="soccer" and (g.get("soccer") or {}).get("league_code")=="MLS"
        prediction=ufc_prediction(g,ufc,start.date()) if sport=="ufc" else asa_mls.predict(g,mls,now) if is_mls else soccer_prediction(g,soccer,now)
        base,market=card_probabilities(g)
        if not prediction or not base:
            skipped[sport]+=1;continue
        payload={**prediction,"live_baseline":base,"snapshot_at":g["snapshot_captured_at"],"recorded_at":now.isoformat(),"start_utc":g["start_utc"],"model_version":"asa_mls_xg_v1" if is_mls else "extended_shadow_v1"}
        r=records.setdefault(k,{"sport":sport,"ids":identity(g),"teams":[(g.get(x) or {}).get("name") for x in ("home","away")],"start_utc":g["start_utc"]})
        if r["ids"]!=identity(g):continue
        # Independent and paired snapshots are separately frozen; never attach a later quote
        # to an earlier candidate. Capture both predictions with their original timestamp.
        r.setdefault("independent",payload)
        if market is not None:r.setdefault("paired",{**payload,"market":market})
        if sport=="ufc" and opposition:
            alt=ufc_opposition.live_predict(g,opposition,start.date())
            if alt:
                shadow={**alt,"live_baseline":base,"old_candidate":prediction["candidate"],
                        "snapshot_at":g["snapshot_captured_at"],"recorded_at":now.isoformat(),
                        "start_utc":g["start_utc"],"model_version":"ufc_opposition_v1"}
                r.setdefault("opposition_independent",shadow)
                if market is not None:
                    q=blend(alt["candidate"][0],market[0],.15,True)
                    r.setdefault("opposition_paired",{**shadow,"market":market,"market_blend_15pct":[q,1-q]})
    for g in (dash.get("slate") or [])+(dash.get("recent") or []):
        r=records.get(matchup_key(g));actual=g.get("result") or {}
        start=iso(g.get("start_utc"))
        if not r or identity(g)!=r["ids"] or not start or now<start:continue
        h,a=actual.get("home_score"),actual.get("away_score")
        if not finite(h) or not finite(a) or min(h,a)<0:continue
        if r["sport"]=="ufc" and h==a:continue
        y=(0 if h>a else 1) if r["sport"]=="ufc" else (0 if h>a else 2 if h<a else 1)
        r["actual"]=y
    summaries={}
    for sport in ("ufc","soccer"):
        rows=[r for r in records.values() if r["sport"]==sport]
        summaries[sport]={"recorded":len(rows),"pending":sum("actual" not in r for r in rows),"missing_history_this_run":skipped[sport],
                          "independent":probability_metrics([{**r["independent"],"actual":r["actual"]} for r in rows if "actual" in r and "independent" in r],["candidate","live_baseline"]),
                          "paired_market":probability_metrics([{**r["paired"],"actual":r["actual"]} for r in rows if "actual" in r and "paired" in r],["candidate","live_baseline","market"])}
    urows=[r for r in records.values() if r["sport"]=="ufc"]
    summaries["ufc"]["opposition"]={
        "recorded":sum("opposition_independent" in r for r in urows),
        "independent":probability_metrics([{**r["opposition_independent"],"actual":r["actual"]} for r in urows if "actual" in r and "opposition_independent" in r],["candidate","old_candidate","elo_defense","live_baseline"]),
        "paired_market":probability_metrics([{**r["opposition_paired"],"actual":r["actual"]} for r in urows if "actual" in r and "opposition_paired" in r],["candidate","old_candidate","elo_defense","live_baseline","market","market_blend_15pct"])}
    ledger.update({"updated_at":now.isoformat(),"source_status":feed_status,"summary":summaries,
                   "method":"Research only. Immutable first pregame forecasts, separate matched market cohort, no automatic promotion."})
    return ledger

def main():
    from soccer import LEAGUES
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--dashboard",type=Path,required=True);p.add_argument("--ledger",type=Path,required=True);a=p.parse_args()
    now=datetime.now(timezone.utc);through=now.date()-timedelta(days=1)
    dash=json.loads(a.dashboard.read_text());ledger=json.loads(a.ledger.read_text()) if a.ledger.exists() else {}
    ufc={};soccer={};status={}
    try:
        rows,state=load_ufc(through,return_state=True)
        latest=max(r["day"] for r in rows)
        if (now.date()-date.fromisoformat(latest)).days>45:raise ValueError("stale UFC archive")
        ufc=unique_names(state);status["ufc"]={"latest":latest,"fighters":len(ufc)}
    except Exception as exc:status["ufc"]={"error":str(exc)}
    try:
        raw=pd.read_parquet(io.BytesIO(download(XG_URL)))
        for code in LEAGUES_XG:
            d=league_rows(raw,code,through)
            if d.empty:continue
            lg=next(x for x in LEAGUES if x["code"]==code)
            _,goals,xg,counts=lag_replay(d,lg,through,return_state=True)
            soccer[code]=(lg,d.day.max(),goals,xg,counts)
        status["soccer"]={"leagues":len(soccer),"latest":{c:str(v[1]) for c,v in soccer.items()}}
    except Exception as exc:status["soccer"]={"error":str(exc)}
    opposition=None
    try:
        opposition=ufc_opposition.live_state(through)
        status["ufc_opposition"]={"latest":opposition["latest"],"fighters":len(opposition["fighters"])}
    except Exception as exc:status["ufc_opposition"]={"error":str(exc)}
    mls=None
    try:
        mls=asa_mls.state(through)
        status["mls_xg"]={"source":asa_mls.SOURCE,"latest_regular_season":str(mls["latest"]),"coverage":mls["coverage"]}
    except Exception as exc:status["mls_xg"]={"error":str(exc)}
    a.ledger.parent.mkdir(parents=True,exist_ok=True)
    write(a.ledger,update(dash,ledger,now,ufc,soccer,status,mls=mls,opposition=opposition))
    print(json.dumps(ledger["summary"],indent=2))

if __name__=="__main__":main()
