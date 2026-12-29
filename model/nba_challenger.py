"""Prospective NBA context experiment; never used in play selection.

Rotation-conditioned pace/scoring and incremental travel effects are deliberately
separate from the existing margin, injury, and rest models. Coefficients are
research priors pending out-of-sample evidence.
"""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
from forecast_tracker import finite, iso, write
from models.player_factor_context import internal_weight

VERSION="nba_context_v1"

def cap(x, bound):
    return max(-bound,min(bound,x))

def candidates(game):
    p=(game.get("live_pilot") or {}).get("baseline") or game.get("proj") or {}
    m,t=p.get("margin_home"),p.get("total")
    x=game.get("nba_inputs") or {}
    if not all(finite(v) for v in (m,t)):
        return {}
    out={}
    rot=x.get("rotation") or {}
    h,a=rot.get("home") or {},rot.get("away") or {}
    pace,ppp,old=x.get("baseline_pace"),x.get("points_per_possession"),x.get("baseline_injury_total")
    keys=("pace_delta","off_delta","def_delta","effective_games","games","closest_rotation")
    if all(all(finite(r.get(k)) for k in keys) and r["effective_games"]>=4 and r["games"]>=8 and r["closest_rotation"]>=.78 for r in (h,a)) and finite(pace) and 75<=pace<=125:
        if finite(ppp) and 1.4<=ppp<=3.5:
            # Existing forecast uses 65% team pace and 35% league pace.
            change=.65*(h["pace_delta"]+a["pace_delta"])/2
            out["pace"]={"total":cap(change*ppp,4)}
        if finite(old):
            # Team offense + opponent defense on each side. Replace half the
            # original generic net injury adjustment; never count it twice.
            scoring=(h["off_delta"]+a["def_delta"]+a["off_delta"]+h["def_delta"])*pace/100
            out["scoring"]={"total":cap(.5*(scoring-old),5)}
    # These two alternatives overlap with the existing rotation scoring test.
    # Keep them separate; never stack them into the combined variant.
    w=internal_weight(game,"total")
    # Same fixed pace delta tested historically; retain Elo component and
    # avoid stacking with rotation-conditioned pace.
    adjusted=x.get("adjusted_pace") or {}
    if finite(w) and finite(ppp) and 1.4<=ppp<=3.5 and finite(adjusted.get("pace_delta")) and abs(adjusted["pace_delta"])<=2.5:
        out["opponent_pace_v1"]={"total":w*cap(adjusted["pace_delta"]*ppp,6)}
    split=x.get("player_split") or {}
    hs,aas=split.get("home") or {},split.get("away") or {}
    if finite(w) and finite(pace) and 75<=pace<=125 and finite(old) and all(all(finite(r.get(k)) for k in ("off_delta","def_delta","games","rated_minutes_pct")) and r["games"]>=8 and r["rated_minutes_pct"]>=85 for r in (hs,aas)):
        scoring=(hs["off_delta"]-hs["def_delta"]+aas["off_delta"]-aas["def_delta"])*pace/100
        out["player_split_lineup"]={"total":w*cap(.5*(scoring-old),5)}
    fallback=x.get("injury_split") or {}
    if finite(w) and finite(fallback.get("total_delta")):
        out["player_split_injuries"]={"total":w*cap(fallback["total_delta"],5)}
    travel=x.get("travel") or {}
    h,a=travel.get("home") or {},travel.get("away") or {}
    if all(finite(r.get("penalty")) and 0<=r["penalty"]<=1.8 for r in (h,a)):
        # Additional travel penalty, not a second rest or altitude adjustment.
        out["travel"]={"margin":cap(a["penalty"]-h["penalty"],1.8),"total":cap(-h["penalty"]-a["penalty"],3.6)}
    if all(k in out for k in ("pace","scoring","travel")):
        out["combined"]={"total":cap(sum(out[k]["total"] for k in ("pace","scoring","travel")),8)}
    return {name:{metric:{"baseline":round(m if metric=="margin" else t,4),
                         "challenger":round((m if metric=="margin" else t)+d,4),"delta":round(d,4)}
                  for metric,d in effects.items()} for name,effects in out.items()}

def pregame(g,now):
    start,stamp=iso(g.get("start_utc")),iso(g.get("snapshot_captured_at"))
    return g.get("sport")=="nba" and start and stamp and stamp<=now<start and not g.get("result") and not g.get("carried_snapshot") and str(g.get("status") or "").upper() in ("","STATUS_SCHEDULED","STATUS_PRE_GAME","STATUS_PREGAME")

def ident(g):
    return str(g.get("event_id")), (g.get("away") or {}).get("abbr"), (g.get("home") or {}).get("abbr")

def update(dash,ledger,now):
    if ledger.get("version",1)!=1 or not isinstance(ledger.get("records",{}),dict):
        raise ValueError("unsupported NBA challenger ledger")
    records=ledger.setdefault("records",{})
    ledger["version"]=1
    for g in dash.get("slate") or []:
        if not pregame(g,now):
            continue
        event,away,home=ident(g)
        if event=="None" or not away or not home:
            continue
        trials=candidates(g)
        x=g.get("nba_inputs") or {}
        g["nba_challenger"]={"version":VERSION,"variants":trials,"rotation":x.get("rotation"),"travel":x.get("travel"),"player_split":x.get("player_split"),"injury_split":x.get("injury_split"),
                             "research_only":True,"captured_at":now.isoformat()}
        lines={q.get("market"):(q.get("consensus") or {}).get("line") for q in g.get("markets") or []}
        for name,metrics in trials.items():
            for metric,v in metrics.items():
                line=lines.get("spread" if metric=="margin" else "total")
                if not finite(line):
                    continue
                key="|".join((event,VERSION,name,metric))
                records.setdefault(key,{"event":event,"away":away,"home":home,"start":g["start_utc"],"variant":name,
                    "metric":metric,**v,"market":-line if metric=="margin" else line,"model_version":g.get("model_version"),
                    "captured_at":now.isoformat(),"baseline_captured_at":g["snapshot_captured_at"]})
    finals={}
    for g in (dash.get("slate") or [])+(dash.get("recent") or []):
        if g.get("sport")!="nba" or not g.get("result"):
            continue
        status=str(g.get("status") or "").upper()
        if status and "FINAL" not in status:
            continue
        h,a=g["result"].get("home_score"),g["result"].get("away_score")
        if all(finite(y) and y>=0 for y in (h,a)):
            finals[ident(g)]=(h,a)
    stats={}
    for r in records.values():
        final=finals.get((r["event"],r["away"],r["home"]))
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
    dash["nba_challenger_results"]={"version":VERSION,"updated_at":now.isoformat(),"variants":stats,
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
    print("NBA challenger:",len(ledger["records"]),"frozen paired forecasts")

if __name__=="__main__":
    main()
