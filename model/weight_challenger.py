"""Prospective internal A vs Elo sensitivity. No production picks, prices or weights changed."""
from __future__ import annotations
import argparse,json
from datetime import datetime,timezone
from pathlib import Path
from forecast_tracker import iso,write,finite
from weight_research import mix,error,TRIALS,METRICS

VERSION="internal_weights_v1"
SPORTS=("nfl","nba","nhl","mlb")

def forecasts(g):
    x=g.get("ensemble_inputs") or {}
    a,b,e=(g.get("live_pilot") or {}).get("baseline_model_A") or x.get("model_A") or {},x.get("model_B_elo") or {},x.get("ensemble") or {}
    if e.get("fallback_weights_used"):
        return {}
    markets={m.get("market"):(m.get("consensus") or {}) for m in g.get("markets") or []}
    line=markets.get("spread",{}).get("line")
    market={"margin":-line if finite(line) else None,"total":markets.get("total",{}).get("line"),"win":markets.get("moneyline",{}).get("fair_prob_b")}
    out={}
    for metric in METRICS:
        k="ml_home" if metric=="win" else metric
        w=e.get("total" if metric=="total" else "ml") or {}
        weights=w.get("weights") or []
        if len(weights)!=2 or not all(finite(v) and 0<=v<=1 for v in weights) or abs(sum(weights)-1)>1e-3:
            continue
        t=w.get("temperature",1.) if metric=="win" else 1.
        mode=w.get("mode","logit")
        aa,bb=a.get(k),b.get(k)
        baseline=mix(aa,bb,weights[0],metric,t,mode)
        if baseline is None:continue
        vs={"incumbent":baseline,**{f"a_{round(v*100)}":mix(aa,bb,v,metric,t,mode) for v in TRIALS}}
        mk=market[metric]
        if metric=="win" and (not finite(mk) or not 0<=mk<=1):mk=None
        if finite(mk):vs["market"]=mk
        park=None
        if g.get("sport")=="mlb" and metric=="total":
            alt=(x.get("mlb_park_research") or {}).get("total")
            v=mix(aa,alt,weights[0],metric)
            if finite(v):park=v
        qb=None
        if g.get("sport")=="nfl" and metric=="margin":
            impact=(x.get("internal_weight_research") or {}).get("qb_margin_delta")
            if finite(impact):
                # The structural member already contributed weight_a * impact.
                # Restore only the residual, bounded; never add the whole effect again.
                qb=baseline+max(-3.,min(3.,(1-weights[0])*impact))
        out[metric]={"qb_candidate":qb,"weight_a":weights[0],"a":aa,"b":bb,"values":{k:round(v,6) for k,v in vs.items() if finite(v)},"park_candidate":park}
    return out

def identity(g):
    return (g.get("sport"),str(g.get("event_id")),(g.get("away") or {}).get("abbr"),(g.get("home") or {}).get("abbr"))

def update(dash,ledger,now):
    if ledger.get("version",1)!=1 or not isinstance(ledger.get("records",{}),dict):
        raise ValueError("unsupported weight research ledger")
    ledger["version"]=1; records=ledger.setdefault("records",{})
    for g in dash.get("slate") or []:
        start,stamp=iso(g.get("start_utc")),iso(g.get("snapshot_captured_at"))
        sport,event,away,home=identity(g)
        if sport not in SPORTS or event=="None" or not away or not home or not start or not stamp or not stamp<=now<start or g.get("carried_snapshot") or g.get("result"):
            continue
        if str(g.get("status") or "").upper() not in ("","STATUS_SCHEDULED","STATUS_PRE_GAME","STATUS_PREGAME"):
            continue
        f=forecasts(g)
        g["weight_challenger"]={"version":VERSION,"metrics":f,"research_only":True}
        for metric,x in f.items():
            if "market" not in x["values"]:continue
            key="|".join((sport,event,away,home,VERSION,metric))
            base={"sport":sport,"event":event,"away":away,"home":home,"start":g["start_utc"],"metric":metric,"captured_at":g["snapshot_captured_at"],"recorded_at":now.isoformat(),"model_version":g.get("model_version"),"weight_a":x["weight_a"]}
            records.setdefault(key,{**base,"values":x["values"]})
            # Separate eligibility and same-time baseline for the park test.
            if finite(x.get("park_candidate")):
                records.setdefault(key+"|park",{**base,"metric":"park_total","values":{"incumbent":x["values"]["incumbent"],"park_neutral_elo":x["park_candidate"],"market":x["values"]["market"]}})
            if finite(x.get("qb_candidate")):
                records.setdefault(key+"|qb",{**base,"metric":"qb_margin","values":{"incumbent":x["values"]["incumbent"],"qb_passthrough":x["qb_candidate"],"market":x["values"]["market"]}})
    finals={}
    for g in (dash.get("slate") or [])+(dash.get("recent") or []):
        if not g.get("result") or "FINAL" not in str(g.get("status") or "").upper():continue
        h,a=g["result"].get("home_score"),g["result"].get("away_score")
        if all(finite(v) and v>=0 for v in (h,a)):finals[identity(g)]=(h,a)
    stats={}
    for r in records.values():
        m=r["metric"]
        f=finals.get((r["sport"],r["event"],r["away"],r["home"]))
        if f is not None and iso(r["start"]) and now>=iso(r["start"]):
            h,a=f
            if m=="win" and h==a:r["void"]=True
            else:
                r.pop("void",None)
                r["actual"]=int(h>a) if m=="win" else h-a if m in ("margin","qb_margin") else h+a
        z=stats.setdefault(r["sport"],{}).setdefault(m,{"graded":0,"pending":0,"void":0,"scores":{}})
        if r.get("void"):z["void"]+=1;continue
        if "actual" not in r:z["pending"]+=1;continue
        z["graded"]+=1
        for k,v in r["values"].items():z["scores"][k]=z["scores"].get(k,0.)+error(v,r["actual"],m)
    for metrics in stats.values():
        for z in metrics.values():
            if z["graded"]:z["scores"]={k:round(v/z["graded"],6) for k,v in z["scores"].items()}
    dash["weight_challenger_results"]={"version":VERSION,"updated_at":now.isoformat(),"sports":stats,"method":"First complete pregame component forecasts; paired against same-time market. No automatic promotion."}
    return dash,ledger

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--dashboard",type=Path,required=True)
    p.add_argument("--ledger",type=Path,required=True)
    p.add_argument("--historical",type=Path)
    p.add_argument("--park-historical",type=Path)
    a=p.parse_args()
    d=json.loads(a.dashboard.read_text()); l=json.loads(a.ledger.read_text()) if a.ledger.exists() else {}
    d,l=update(d,l,datetime.now(timezone.utc))
    if a.historical and a.historical.exists():
        d["nfl_weight_audit"]=json.loads(a.historical.read_text())
    if a.park_historical and a.park_historical.exists():
        d["mlb_park_audit"]=json.loads(a.park_historical.read_text())
    write(a.ledger,l);write(a.dashboard,d)
    print("Internal weight research:",len(l["records"]),"frozen forecasts")
if __name__=="__main__":main()
