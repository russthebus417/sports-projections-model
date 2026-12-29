"""Public forecast comparison ledger, independent of picks and staking.
Freeze the first complete pregame triplet for each metric, and grade on identical games.
"""
from __future__ import annotations
import argparse
from datetime import datetime,timezone
import json, math
from pathlib import Path
import soccer_outcomes as sx

METRICS={"margin":"spread","total":"total","win":"moneyline"}
TRIAL_WEIGHTS=(0,5,10,15,25,50,100)
EXPERIMENTAL_WEIGHT=15

def finite(v): return isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v)
def probability(v): return finite(v) and 0<=v<=1
def iso(s):
    try:
        t=datetime.fromisoformat(str(s).replace("Z","+00:00"))
        return t.astimezone(timezone.utc) if t.tzinfo else None
    except (ValueError,TypeError): return None
def blend(model,market,weight,prob=False):
    if not all(finite(x) for x in (model,market,weight)) or not 0<=weight<=1: return None
    if prob and not (probability(model) and probability(market)): return None
    if weight==0: return market
    if weight==1: return model
    if not prob: return weight*model+(1-weight)*market
    def logit(x):
        x=min(1-1e-6,max(1e-6,x)); return math.log(x/(1-x))
    return 1/(1+math.exp(-(weight*logit(model)+(1-weight)*logit(market))))

def comparison(game):
    p=game.get("proj") or {}; w=game.get("model_weight") or {}
    ms={m["market"]:m for m in game.get("markets") or [] if isinstance(m,dict) and "market" in m}
    cons=lambda k: (ms.get(k) or {}).get("consensus") or {}
    ml=(ms.get("moneyline") or {}).get("model") or {}
    mw=ml.get("prob_b"); mw=mw if probability(mw) else p.get("home_win_prob")
    line=cons("spread").get("line")
    values={"margin":(p.get("margin_home"),-line if finite(line) else None),
            "total":(p.get("total"),cons("total").get("line")),
            "win":(mw,cons("moneyline").get("fair_prob_b"))}
    out={}
    for metric,(raw,market) in values.items():
        check=probability if metric=="win" else finite
        raw=raw if check(raw) else None; market=market if check(market) else None
        weight=w.get(METRICS[metric]); weight=weight if finite(weight) and 0<=weight<=1 else None
        value=blend(raw,market,weight,metric=="win")
        out[metric]={"model":raw,"market":market,"calibrated":value,"model_weight":weight,
                     "experimental":blend(raw,market,EXPERIMENTAL_WEIGHT/100,metric=="win"),"experimental_weight":EXPERIMENTAL_WEIGHT/100}
    if game.get("sport") == "soccer":
        model3, market3 = sx.game_triplets(game)
        out["win"].update(model3=model3, market3=market3,
                          calibrated3=sx.blend_triplets(model3,market3,out["win"]["model_weight"]))
    return out

def price_comparison(game, raw):
    """Separate expected-score benchmark. Do not rewrite the posted line or
    use these implied scores to alter the independent projection."""
    if game.get("sport") not in ("nhl", "mlb", "nba", "nfl"):
        return {}
    markets = {m.get("market"): m.get("consensus") or {} for m in game.get("markets") or []}
    out = {}
    for metric in ("margin", "total"):
        c = ((game.get("score_benchmark") or {}).get(METRICS[metric], {})
             if game.get("sport") in ("nhl","mlb") else markets.get(METRICS[metric], {}))
        v = raw.get(metric, {})
        implied, n = c.get("fair_value"), c.get("n_books")
        if all(finite(x) for x in (v.get("model"), v.get("market"), implied, n)) and n >= 2:
            out[metric] = {"model": v["model"], "market": implied, "posted_line": v["market"], "n_books": n}
    return out


def factor_comparison(game, raw):
    """Fixed diagnostic ablations; frozen before the game, not live changes."""
    out = {}
    if game.get("sport") == "ncaab":
        total = ((game.get("how") or {}).get("total") or {})
        pieces = total.get("pieces") or []
        matchup = [v for k, v in pieces if k == "mismatch" and finite(v)]
        v = raw["total"]
        # how.finish_total omits zero pieces, so include those too if a
        # complete total breakdown exists and matches the published total.
        if finite(v["model"]) and finite(total.get("total")) and abs(total["total"]-v["model"]) <= .02 and finite(total.get("start")):
            delta = sum(matchup)
            out["cbb_mismatch"] = {"baseline": v["model"], "half": v["model"]-.5*delta,
                                    "none": v["model"]-delta, "mismatch": delta,
                                    "market": v["market"], "metric": "total"}
    if game.get("sport") == "nba":
        pre = game.get("pre_sim_win_prob")
        v = raw["win"]
        if all(probability(x) for x in (pre, v["model"], v["market"])):
            out["nba_probability"] = {"baseline": v["model"], "pre_sim": pre,
                                      "market": v["market"], "metric": "win"}
    return out


def diagnostic_scores(record):
    """Price/factor evidence only; results must belong to this exact kickoff."""
    result = record.get("diagnostic_result") or {}
    h, a = result.get("home"), result.get("away")
    if not (finite(h) and finite(a)): return {}, {}
    prices, factors = {}, {}
    for metric, v in (record.get("price_metrics") or {}).items():
        y = h-a if metric == "margin" else h+a
        prices[metric] = {k: abs(v[k]-y) for k in ("model", "market", "posted_line")}
    for name, v in (record.get("factor_metrics") or {}).items():
        if v["metric"] == "win" and h == a: continue
        y = h+a if v["metric"] == "total" else int(h>a)
        fields = ("baseline", "half", "none", "market") if name == "cbb_mismatch" else ("baseline", "pre_sim", "market")
        loss = (lambda x: abs(x-y)) if v["metric"] == "total" else (lambda x: 100*(x-y)**2)
        factors[name] = {k: loss(v[k]) for k in fields if finite(v.get(k))}
        if name == "cbb_mismatch":
            factors[name]["affected"] = int(v["mismatch"] > 0)
    return prices, factors


def key(g):
    return str(g.get("sport"))+":"+str(g.get("event_id")) if g.get("sport") and g.get("event_id") is not None else None
def teams(g): return ((g.get("away") or {}).get("abbr"),(g.get("home") or {}).get("abbr"))

def update(dashboard,ledger,now):
    if ledger.get("version",1)!=1 or not isinstance(ledger.get("games",{}),dict):
        raise ValueError("unsupported forecast ledger")
    records=ledger.setdefault("games",{}); ledger["version"]=1
    for g in dashboard.get("slate") or []:
        k=key(g); start=iso(g.get("start_utc")); captured=iso(g.get("snapshot_captured_at"))
        # Do not reconstruct forecasts on already started games, on stale fallback cards,
        # or from a snapshot timestamp that cannot be authenticated as pregame.
        if not k or not start or not captured or not captured<=now<start or g.get("result") or g.get("carried_snapshot") or any(x in str(g.get("status") or "").upper() for x in ("FINAL","IN_PROGRESS","CANCEL","POSTPON")): continue
        c=comparison(g); g["forecast_comparison"]=c
        if not all(teams(g)): continue
        r=records.get(k)
        if r is not None and g["sport"]=="soccer" and sum(a==b for a,b in zip(r["teams"],teams(g)))==1: r["teams"]=list(teams(g))   # one club's code changed
        if r is not None and (tuple(r["teams"])!=teams(g) or iso(r.get("start_utc"))!=start): continue
        complete={m:v for m,v in c.items() if all(finite(v[x]) for x in ("model","market","calibrated"))
                  and (g["sport"]!="soccer" or m!="win" or v.get("calibrated3") is not None)}
        prices=price_comparison(g,c); factors=factor_comparison(g,c)
        if not complete and not prices and not factors: continue
        if r is None:
            r={"sport":g["sport"],"teams":list(teams(g)),"start_utc":g["start_utc"],"metrics":{}}
            records[k]=r
        for m,v in complete.items():
            r["metrics"].setdefault(m,{**v,"captured_at":g["snapshot_captured_at"],"recorded_at":now.isoformat(),"model_version":g.get("model_version") or "unrecorded"})
        for field, values in (("price_metrics", prices), ("factor_metrics", factors)):
            for m,v in values.items():
                r.setdefault(field,{}).setdefault(m,{**v,"captured_at":g["snapshot_captured_at"],
                    "recorded_at":now.isoformat(),"model_version":g.get("model_version") or "unrecorded"})

    # The official actual result may be corrected; forecasts are immutable.
    for g in (dashboard.get("slate") or [])+(dashboard.get("recent") or []):
        r=records.get(key(g)); actual=g.get("result") or {}
        if not r or tuple(r["teams"])!=teams(g): continue
        start=iso(g.get("start_utc")); h,a=actual.get("home_score"),actual.get("away_score")
        if start and now>=start and finite(h) and finite(a) and h>=0 and a>=0:
            res_entry={"home":h,"away":a}
            if finite(actual.get("total_rounds")) and actual["total_rounds"]>=0:
                res_entry["total_rounds"]=actual["total_rounds"]
            r["result"]=res_entry
            # New diagnostics never settle against a moved kickoff, live score,
            # or a card whose final status explicitly contradicts its result.
            status = str(g.get("status") or "").upper()
            if start == iso(r.get("start_utc")) and (not status or "FINAL" in status or status in ("COMPLETED", "POST")):
                r["diagnostic_result"] = res_entry
    acc={}; pending={}; studies={}; versions={}
    for record_key,r in records.items():
        sport=r["sport"]; result=r.get("result")
        if sport=="soccer" and "win" in r["metrics"]:
            v=r["metrics"]["win"]
            if not v.get("model3") or not v.get("market3"):
                recovered=sx.recover(record_key,v.get("captured_at"),v["model"],v["market"])
                if recovered:
                    v["model3"],v["market3"]=recovered
                    v["calibrated3"]=sx.blend_triplets(*recovered,v.get("model_weight"))
        if not result:
            pending[sport]=pending.get(sport,0)+1; continue
        h,a=result["home"],result["away"]
        if sport=="ufc":
            tr_val=result.get("total_rounds")
            actual={"margin":None,"total":tr_val if finite(tr_val) else None,"win":float(h>a) if h!=a else None}
        elif sport=="soccer":
            actual={"margin":h-a,"total":h+a,"win":sx.outcome(h,a)}
        else:
            actual={"margin":h-a,"total":h+a,"win":float(h>a) if h!=a else None}
        for metric,v in r["metrics"].items():
            y=actual[metric]
            if y is None: continue
            three_way=sport=="soccer" and metric=="win"
            if three_way and not all(v.get(k+"3") is not None for k in ("model","market","calibrated")): continue
            def prediction(name):
                return v[name+"3"] if three_way else v[name]
            def trial(weight):
                return sx.blend_triplets(v["model3"],v["market3"],weight) if three_way else blend(v["model"],v["market"],weight,metric=="win")
            def loss(pred):
                if three_way: return 100*sx.loss(pred,y)
                err=abs(pred-y); return 100*err**2 if metric=="win" else err
            z=acc.setdefault(sport,{}).setdefault(metric,{"n":0,"model":0.,"market":0.,"calibrated":0.})
            z["n"]+=1
            for k in ("model","market","calibrated"):
                z[k]+=loss(prediction(k))
            # Version is captured with the original metric; older ledger rows
            # are deliberately not assigned a version retrospectively.
            ver=v.get("model_version") or "unrecorded"
            vz=versions.setdefault(sport,{}).setdefault(ver,{}).setdefault(metric,{"n":0,"model":0.,"market":0.,"experimental":0.,"calibrated":0.})
            vz["n"]+=1
            for name,pred in (("model",prediction("model")),("market",prediction("market")),("experimental",trial(EXPERIMENTAL_WEIGHT/100)),("calibrated",prediction("calibrated"))):
                vz[name]+=loss(pred)
            # The trial grid is fixed. Derive counterfactual forecasts solely from
            # the immutable pregame model/market pair, never from changed weights.
            t=studies.setdefault(sport,{}).setdefault(metric,{"n":0,"errors":{str(w):0. for w in TRIAL_WEIGHTS},
                                                           "closer_than_market":{str(w):0 for w in TRIAL_WEIGHTS}})
            t["n"]+=1
            market_error=loss(prediction("market"))
            for w in TRIAL_WEIGHTS:
                e=loss(trial(w/100))
                t["errors"][str(w)]+=e
                t["closer_than_market"][str(w)]+=int(e<market_error-1e-10)

    for metrics in acc.values():
        for z in metrics.values():
            for k in ("model","market","calibrated"): z[k]=round(z[k]/z["n"],4)
    for sport_versions in versions.values():
        for metrics in sport_versions.values():
            for z in metrics.values():
                for k in ("model","market","experimental","calibrated"): z[k]=round(z[k]/z["n"],4)
    for metrics in studies.values():
        for t in metrics.values():
            base=t["errors"]["0"]/t["n"]
            t["gain_vs_market"]={w:round(base-e/t["n"],4) for w,e in t["errors"].items()}
            t["errors"]={w:round(e/t["n"],4) for w,e in t["errors"].items()}
    ledger["updated_at"]=now.isoformat()
    dashboard["forecast_tracker"]={"version":1,"soccer_winner_scoring":"three_way_brier_half","updated_at":now.isoformat(),"sports":acc,"by_model_version":versions,"pending":pending,
                                    "recorded_games":len(records),"weight_study":{"weights":list(TRIAL_WEIGHTS),"display_weight":EXPERIMENTAL_WEIGHT,
                                    "sports":studies,"method":"fixed counterfactual blends of immutable first pregame model and market forecasts; no play selection or automatic promotion"},
                                    "method":"first complete published pregame comparison per metric; no retrospective reconstruction"}
    return dashboard,ledger

def write(path,obj):
    p=Path(path); temp=p.with_suffix(p.suffix+".tmp")
    temp.write_text(json.dumps(obj,allow_nan=False,separators=(",",":"))+"\n")
    temp.replace(p)

def main():
    p=argparse.ArgumentParser();p.add_argument("--dashboard",required=True);p.add_argument("--ledger",required=True);args=p.parse_args()
    dash=json.loads(Path(args.dashboard).read_text()); path=Path(args.ledger)
    ledger=json.loads(path.read_text()) if path.exists() else {"version":1,"games":{}}
    dash,ledger=update(dash,ledger,datetime.now(timezone.utc))
    write(path,ledger);write(args.dashboard,dash)
    print("Forecast tracker:",dash["forecast_tracker"]["recorded_games"],"games recorded")
if __name__=="__main__":main()
