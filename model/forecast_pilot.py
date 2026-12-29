"""Bounded, pregame-only evidence pilots. No sportsbook inputs.

Persist the first actually published treatment/control pair per game and factor.
Roll back independently; never reset a disabled factor on a subsequent refresh.
"""
from __future__ import annotations
import argparse
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import random
from statistics import mean

VERSION = "evidence_pilot_v1"
FACTORS = {
    "nba_injury_split": {"sport": "nba", "name": "Player offense / defense", "weight": .25, "primary": "total",
                         "source": "ESPN reported absences + verified player offense/defense ratings"},
    "nhl_skaters": {"sport": "nhl", "name": "Skater availability", "weight": .25, "primary": "margin",
                    "source": "ESPN reported absences + MoneyPuck 5-on-5 on/off history"},
    "mlb_batting_order": {"sport": "mlb", "name": "Posted batting orders", "weight": .50, "primary": "total",
                          "source": "MLB Stats API posted orders + prior hitter OPS"},
    "soccer_confirmed_xi": {"sport": "soccer", "name": "Confirmed starting XI", "weight": .25, "primary": "win",
                            "source": "Verified starting XIs + official FPL pregame player history"},
}
MIN_GAMES, MIN_DAYS = 50, 12
MIN_MOVE = {"nba": .1, "nhl": .015, "mlb": .025, "soccer": .015}
PREGAME = {"STATUS_SCHEDULED", "STATUS_PRE_GAME", "STATUS_PREGAME"}

def finite(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)

def iso(x):
    try:
        t = datetime.fromisoformat(str(x).replace("Z", "+00:00"))
        return t.astimezone(timezone.utc) if t.tzinfo else None
    except (ValueError, TypeError):
        return None

def empty_state():
    return {"version": VERSION, "disabled": {}, "records": {}}

def read_state(path):
    state = json.loads(Path(path).read_text())
    if (state.get("version") != VERSION or not isinstance(state.get("disabled"), dict)
            or not isinstance(state.get("records"), dict)):
        raise ValueError("Unrecognized pilot ledger; do not reset it")
    return state

def load_policy(path=None):
    path = path or os.getenv("RUSSDEX_PILOT_STATE")
    if not path:
        return {}
    try:
        state = read_state(path)
        return {k: v["weight"] for k, v in FACTORS.items() if k not in state["disabled"]}
    except (OSError, ValueError, TypeError, AttributeError):
        print("WARNING: pilot state inaccessible; using unadjusted model")
        return {}

def cap(x, b):
    return max(-b, min(b, x))

def fresh(stamp, now, hours=1.5):
    t = iso(stamp)
    return t is not None and timedelta(0) <= now-t <= timedelta(hours=hours)

def projection(p):
    return {"margin_home": p.proj_margin_home, "total": p.proj_total,
            "home_win_prob": p.home_win_prob, "home_score": p.proj_home_score,
            "away_score": p.proj_away_score}

def metadata(factor, policy, now, evidence):
    return {"version": VERSION, "factor": factor, "weight": policy[factor],
            "source": FACTORS[factor]["source"], "checked_at": now.isoformat(), "evidence": evidence}

def injury_coverage(details):
    # Source contract: off_share is populated only for verified exact-team splits
    # dated within the preceding 21 days. Uncertain statuses are not promoted.
    if not isinstance(details, list):
        return False
    return all(finite(r.get("applied_pts")) and r["applied_pts"] >= 0
               and (r["applied_pts"] == 0 or (finite(r.get("off_share")) and 0 <= r["off_share"] <= 1
                    and r.get("miss_prob") == 1 and r.get("source") == "pbpstats_player"))
               and r.get("source") == "pbpstats_player" for r in details)

def raw_candidate(game, ctx, proj, policy, now):
    """Modify the detailed engine before the existing ensemble and simulator."""
    if (not policy or not proj.is_ready or game.status not in PREGAME
            or not game.start_utc or not now < game.start_utc <= now+timedelta(hours=48)
            or not fresh(ctx.captured_utc, now)
            or not all(finite(v) for v in projection(proj).values())):
        return None
    a = proj.adjustments or {}
    sport = game.sport
    factor = {"nba": "nba_injury_split", "nhl": "nhl_skaters", "mlb": "mlb_batting_order"}.get(sport)
    if factor not in policy or policy[factor] != FACTORS[factor]["weight"]:
        return None
    w = policy[factor]
    # An old/incomplete injury feed is not an absence confirmation.
    dq = ctx.data_quality
    if sport in ("nba", "nhl") and (dq.stale_feeds or "league_injuries" in dq.missing_fields):
        return None
    p = deepcopy(proj)
    h, v = p.proj_home_score, p.proj_away_score
    if sport == "nba":
        x = (a.get("nba_research") or {}).get("injury_split") or {}
        d = x.get("total_delta")
        if not x.get("live_eligible") or not finite(d):
            return None
        change = cap(w*d, 1.)
        if abs(change) < MIN_MOVE[sport]:
            return None
        p.proj_total = round(p.proj_total+change, 3)
        p.proj_home_score = round((p.proj_total+p.proj_margin_home)/2, 3)
        p.proj_away_score = round((p.proj_total-p.proj_margin_home)/2, 3)
        evidence = {"rated_impact_points": sum((x.get(s) or {}).get("rated_pts",0) for s in ("home","away")),
                    "raw_total_delta": change}
    elif sport == "nhl":
        from models.distributions import nhl_game_distribution
        x = a.get("nhl_research") or {}
        cov, sk = x.get("skater_coverage") or {}, x.get("skaters") or {}
        if not sk or any(s not in cov for s in ("home","away")):
            return None
        rows = []
        for s in ("home","away"):
            c = cov[s]
            if c.get("unrated") != 0 or c.get("reported") != c.get("rated"):
                return None
            for r in c.get("players",[]):
                if r.get("coverage") != "rated" or r.get("miss_prob") != 1:
                    return None
                rows.append(r)
        if not rows:
            return None
        hs, vs = sk.get("home") or {}, sk.get("away") or {}
        vals = [r.get(k,0.) for r in (hs,vs) for k in ("offense_lost","defense_lost")]
        if not all(finite(d) for d in vals):
            return None
        dh, da = w*cap(-vals[0]+vals[3],.4), w*cap(-vals[2]+vals[1],.4)
        if max(abs(dh-da), abs(dh+da)) < MIN_MOVE[sport]:
            return None
        h,v = max(1., h+dh),max(1., v+da)
        dist = nhl_game_distribution(h,v)
        evidence = {"players": [r["name"] for r in rows], "raw_home_score_delta": dh, "raw_away_score_delta": da}
    else:
        from models.distributions import mlb_game_distribution
        x = a.get("mlb_research") or {}
        orders = x.get("batting_orders") or {}
        if not all(s in orders for s in ("home","away")):
            return None
        ho, ao = orders["home"], orders["away"]
        if not ho.get("game_pk") or ho["game_pk"] != ao.get("game_pk"):
            return None
        for r in (ho,ao):
            ids = [z.get("player_id") for z in r.get("players",[])]
            if (r.get("status") != "posted" or r.get("rated") != 9 or len(ids)!=9
                    or not all(ids) or len(set(ids)) != 9 or not fresh(r.get("checked_at"),now)
                    or not finite(r.get("delta"))):
                return None
        if {z["player_id"] for z in ho["players"]} & {z["player_id"] for z in ao["players"]}:
            return None
        dh, da = w*cap(ho["delta"], .5), w*cap(ao["delta"], .5)
        if max(abs(dh-da),abs(dh+da)) < MIN_MOVE[sport]:
            return None
        h,v = max(1.8,min(9.5,h+dh)),max(1.8,min(9.5,v+da))
        dist = mlb_game_distribution(h,v)
        evidence = {"game_pk": ho["game_pk"], "source_url": ho.get("source_url"),
                    "rated_hitters": 18,"raw_home_score_delta": dh,"raw_away_score_delta": da}
    if sport in ("nhl","mlb"):
        p.proj_home_score,p.proj_away_score = round(h,3),round(v,3)
        p.proj_margin_home,p.proj_total,p.home_win_prob = round(dist["mean_margin"],3),round(dist["mean_total"],3),round(dist["ml_home"],4)
    # Explain the model-A increment; the normal ensemble scales it, and settle()
    # accounts for the simulation remainder as it does with every other factor.
    breakdown = p.adjustments.get("how")
    if breakdown:
        breakdown["pieces"] = list(breakdown["pieces"])+[("evidencepilot", p.proj_margin_home-proj.proj_margin_home)]
        if breakdown.get("total"):
            t = breakdown["total"]
            t["pieces"] = list(t["pieces"])+[("evidencepilot",p.proj_total-proj.proj_total)]
        breakdown.setdefault("notes",{})["evidencepilot"] = {"text": FACTORS[factor]["source"]+"; bounded live pilot."}
    return p, metadata(factor,policy,now,evidence)

def identity(g):
    start = iso(g.get("start_utc"))
    sport = g.get("sport")
    home,away = g.get("home") or {},g.get("away") or {}
    h,a = (home.get("team_id"),away.get("team_id")) if sport=="soccer" else (home.get("abbr"),away.get("abbr"))
    # Soccer IDs are league-scoped. Core event IDs also have a sport prefix.
    league = (g.get("soccer") or {}).get("league_code") if sport=="soccer" else "-"
    if not all((sport,g.get("event_id"),h,a,start,league)) or h==a:
        return None
    return [sport,str(g["event_id"]),str(h),str(a),start.isoformat(),league]

def valid_forecast(p, sport):
    if not isinstance(p,dict) or not all(finite(p.get(k)) for k in ("margin_home","total","home_win_prob")) or not 0<=p["home_win_prob"]<=1:
        return False
    if sport=="soccer":
        from soccer_outcomes import triplet
        return triplet(p["home_win_prob"],p.get("draw_prob"),p.get("away_win_prob")) is not None
    return True

def errors(p, h, a, sport):
    win = (p["home_win_prob"]-int(h>a))**2
    if sport=="soccer":
        from soccer_outcomes import triplet, loss, outcome
        win=loss(triplet(p["home_win_prob"],p["draw_prob"],p["away_win_prob"]),outcome(h,a))
    return {"margin":abs(p["margin_home"]-(h-a)), "total":abs(p["total"]-(h+a)), "win":win}

def paired_interval(rows, metric):
    # Resample dates (not single games), retaining within-day dependence.
    byday={}
    for r in rows:
        day=r["identity"][4][:10]
        byday.setdefault(day,[]).append(r["errors"]["pilot"][metric]-r["errors"]["baseline"][metric])
    groups=[(sum(v),len(v)) for _,v in sorted(byday.items())]
    if len(groups)<MIN_DAYS:
        return None
    rng=random.Random(481)
    vals=[]
    for _ in range(1000):
        picked=rng.choices(groups,k=len(groups))
        vals.append(sum(v[0] for v in picked)/sum(v[1] for v in picked))
    return sorted(vals)[25], sorted(vals)[975]

def update(dash,state,now):
    records,disabled=state["records"],state["disabled"]
    # Capture only freshly generated, still-pregame forecasts, never a carried card.
    for g in dash.get("slate",[]):
        info = g.get("live_pilot") or {}
        factor = info.get("factor")
        if factor not in FACTORS or info.get("version")!=VERSION or info.get("weight")!=FACTORS[factor]["weight"]:
            continue
        i=identity(g); start=iso(g.get("start_utc"))
        stamp=iso(g.get("snapshot_captured_at"))
        if (not i or i[0]!=FACTORS[factor]["sport"] or not start or not stamp or not stamp<=now<start
                or not fresh(g.get("snapshot_captured_at"),now) or not fresh(info.get("checked_at"),now)
                or g.get("result") or g.get("carried_snapshot") or g.get("carried_forward")
                or (g.get("game_state")!="pre" if i[0]=="soccer" else g.get("status") not in PREGAME)):
            continue
        b,p=info.get("baseline"),info.get("forecast")
        if not all(valid_forecast(x,i[0]) for x in (b,p)) or b==p:
            continue
        # The displayed forecast must be the simulated treatment, not a stale fallback.
        if any((g.get("proj") or {}).get(k)!=p[k] for k in ("margin_home","total","home_win_prob")):
            continue
        rid=json.dumps([i,factor],separators=(",",":"))
        records.setdefault(rid,{"identity":i,"factor":factor,"captured":stamp.isoformat(),"baseline":b,"pilot":p})
    finals={}
    for g in (dash.get("slate") or [])+(dash.get("recent") or []):
        r=g.get("result") or {}; i=identity(g)
        h,a=r.get("home_score"),r.get("away_score")
        if not i or not all(finite(v) and v>=0 for v in (h,a)) or not iso(i[4])<now:
            continue
        # Soccer excludes non-regulation outcomes (the research feed labels FT).
        if i[0]=="soccer" and r.get("status")!="FT":
            continue
        if i[0]!="soccer" and g.get("status") and "FINAL" not in str(g["status"]).upper():
            continue
        finals[tuple(i)]=(h,a)
    for r in records.values():
        if "errors" not in r and tuple(r["identity"]) in finals:
            h,a=finals[tuple(r["identity"])]
            r["result"]={"home_score":h,"away_score":a}
            r["errors"]={k:errors(r[k],h,a,r["identity"][0]) for k in ("baseline","pilot")}
    summary={}
    for factor,cfg in FACTORS.items():
        pairs=[r for r in records.values() if r["factor"]==factor]
        graded=[r for r in pairs if "errors" in r]
        days=len({r["identity"][4][:10] for r in graded})
        stats={}
        for metric in ("margin","total","win"):
            if graded:
                b,p=[mean(r["errors"][k][metric] for r in graded) for k in ("baseline","pilot")]
                stats[metric]={"baseline":round(b,5),"pilot":round(p,5)}
                # Primary plus two harm guards: a real degradation to another
                # output is sufficient to stop, even if primary metric improves.
                if factor not in disabled and len(graded)>=MIN_GAMES and days>=MIN_DAYS and p>b*1.03:
                    ci=paired_interval(graded,metric)
                    if ci and ci[0]>0:
                        disabled[factor]={"at":now.isoformat(),"metric":metric,"graded":len(graded),"days":days,
                                          "baseline":b,"pilot":p,"paired_interval":ci}
        summary[factor]={**cfg,"status":"rolled_back" if factor in disabled else "active",
                         "graded":len(graded),"pending":len(pairs)-len(graded),"days":days,
                         "metrics":stats,"rollback":disabled.get(factor)}
    dash["forecast_pilot_results"]={"version":VERSION,"minimum_games":MIN_GAMES,"minimum_days":MIN_DAYS,"factors":summary}
    return dash

def main():
    from forecast_tracker import write
    p=argparse.ArgumentParser()
    p.add_argument("--dashboard",type=Path,required=True)
    p.add_argument("--ledger",type=Path,required=True)
    args=p.parse_args()
    state=read_state(args.ledger)
    dash=json.loads(args.dashboard.read_text())
    update(dash,state,datetime.now(timezone.utc))
    write(args.ledger,state)
    write(args.dashboard,dash)

if __name__=="__main__":
    main()
