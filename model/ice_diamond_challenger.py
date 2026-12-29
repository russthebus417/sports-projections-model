"""Prospective NHL/MLB context experiments; never used in play selection."""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
from forecast_tracker import finite, iso, write
from models.player_factor_context import internal_weight

VERSION="ice_diamond_context_v1"

def cap(x, bound):
    return max(-bound,min(bound,x))

def candidates(game):
    p=(game.get("live_pilot") or {}).get("baseline") or game.get("proj") or {}
    m,t=p.get("margin_home"),p.get("total")
    x=game.get("ice_diamond_inputs") or {}
    if not all(finite(v) for v in (m,t)):
        return {}
    out={}
    def add(name,h,a):
        if all(finite(v) for v in (h,a)):
            out[name]={"margin":h-a,"total":h+a}
    def delta(k):
        return (x.get(k) or {}).get("delta")
    if game.get("sport")=="nhl":
        if not x.get("goalie_confirmation_in_live"):
            add("nhl_goalies",delta("away_goalie"),delta("home_goalie"))
        st=x.get("special_teams") or {}
        add("nhl_special_teams",st.get("home"),st.get("away"))
        # Reverse comparator: live confirmed identity vs previous expected starter assumption.
        # Stored separately so prior shadow trials never mix with this prospective cohort.
        for name,k in (("nhl_expected_goalies","expected_goalie_baseline"),("nhl_skaters","skaters"),("nhl_recent_form","recent_form")):
            info=x.get(k) or {}
            effects={}
            for metric in ("margin","total"):
                d=info.get(metric+"_delta"); w=internal_weight(game,metric)
                if finite(d) and finite(w):effects[metric]=w*cap(d,.8)
            if len(effects)==2:out[name]=effects
    elif game.get("sport")=="mlb":
        # New cohort: correct detailed-model score distribution and blend share;
        # preserve earlier approximation results as a separate test.
        trial=x.get("confirmed_order_test") or {}
        effects={}
        for metric in ("margin","total"):
            d=trial.get(metric+"_delta"); w=internal_weight(game,metric)
            if finite(d) and finite(w):effects[metric]=w*d
        if len(effects)==2:out["mlb_confirmed_order"]=effects
        elif "batting_orders" not in x:
            add("mlb_lineups",delta("home_lineup"),delta("away_lineup"))
        add("mlb_bullpen",delta("away_bullpen"),delta("home_bullpen"))
    return {name:{metric:{"baseline":round(m if metric=="margin" else t,4),
                         "challenger":round((m if metric=="margin" else t)+d,4),"delta":round(d,4)}
                  for metric,d in effects.items()} for name,effects in out.items()}

def pregame(g,now):
    start,stamp=iso(g.get("start_utc")),iso(g.get("snapshot_captured_at"))
    return g.get("sport") in ("nhl","mlb") and start and stamp and stamp<=now<start and not g.get("result") and not g.get("carried_snapshot") and str(g.get("status") or "").upper() in ("","STATUS_SCHEDULED","STATUS_PRE_GAME","STATUS_PREGAME")

def ident(g):
    return g.get("sport"), str(g.get("event_id")), (g.get("away") or {}).get("abbr"), (g.get("home") or {}).get("abbr")

def update(dash,ledger,now):
    if ledger.get("version",1)!=1 or not isinstance(ledger.get("records",{}),dict):
        raise ValueError("unsupported NHL/MLB challenger ledger")
    records=ledger.setdefault("records",{})
    ledger["version"]=1
    for g in dash.get("slate") or []:
        if not pregame(g,now):
            continue
        sport,event,away,home=ident(g)
        if event=="None" or not away or not home:
            continue
        trials=candidates(g)
        x=g.get("ice_diamond_inputs") or {}
        g["ice_diamond_challenger"]={"version":VERSION,"variants":trials,"inputs":x,
                             "research_only":True,"captured_at":now.isoformat()}
        lines={q.get("market"):(q.get("consensus") or {}).get("line") for q in g.get("markets") or []}
        for name,metrics in trials.items():
            for metric,v in metrics.items():
                line=lines.get("spread" if metric=="margin" else "total")
                if not finite(line):
                    continue
                key="|".join((sport,event,VERSION,name,metric))
                records.setdefault(key,{"sport":sport,"event":event,"away":away,"home":home,"start":g["start_utc"],"variant":name,
                    "metric":metric,**v,"market":-line if metric=="margin" else line,"model_version":g.get("model_version"),
                    "captured_at":now.isoformat(),"baseline_captured_at":g["snapshot_captured_at"]})
    finals={}
    for g in (dash.get("slate") or [])+(dash.get("recent") or []):
        if g.get("sport") not in ("nhl","mlb") or not g.get("result"):
            continue
        status=str(g.get("status") or "").upper()
        if status and "FINAL" not in status:
            continue
        h,a=g["result"].get("home_score"),g["result"].get("away_score")
        if all(finite(y) and y>=0 for y in (h,a)):
            finals[ident(g)]=(h,a)
    stats={}
    for r in records.values():
        final=finals.get((r["sport"],r["event"],r["away"],r["home"]))
        if final and iso(r["start"]) and now>=iso(r["start"]):
            h,a=final
            r["actual"]=h-a if r["metric"]=="margin" else h+a
        z=stats.setdefault(r["variant"],{}).setdefault(r["metric"],{"graded":0,"pending":0,"active":0,"baseline":0.,"challenger":0.,"market":0.})
        if "actual" not in r:
            z["pending"]+=1
            continue
        z["graded"]+=1
        z["active"]+=int(abs(r["delta"])>=.05)
        for k in ("baseline","challenger","market"):
            z[k]+=abs(r[k]-r["actual"])
    for metrics in stats.values():
        for z in metrics.values():
            for k in ("baseline","challenger","market"):
                z[k]=round(z[k]/z["graded"],4) if z["graded"] else None
    dash["ice_diamond_challenger_results"]={"version":VERSION,"updated_at":now.isoformat(),"variants":stats,
        "method":"First complete pregame paired forecasts; no automatic promotion."}
    return dash,ledger

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--dashboard",type=Path,required=True)
    p.add_argument("--ledger",type=Path,required=True)
    a=p.parse_args()
    dash=json.loads(a.dashboard.read_text())
    ledger=json.loads(a.ledger.read_text()) if a.ledger.exists() else {}
    dash,ledger=update(dash,ledger,datetime.now(timezone.utc))
    write(a.ledger,ledger);write(a.dashboard,dash)
    print("NHL/MLB challenger:",len(ledger["records"]),"frozen paired forecasts")

if __name__=="__main__":
    main()
