"""Conservative experimental college roster adjustments (no market inputs).

Historical box scores are from completed games before today's date. The
coefficients are deliberately capped priors, NOT fitted historical effects.
An incomplete injury report is never treated as a healthy starting lineup.
"""
from __future__ import annotations
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from statistics import mean
import math
import re

# Reported basketball absences use every player's own rating since Dec 29, 2026 (models/college_hoops.py values()). The old guess from minutes and points was about six
# times too big at full strength: on 11,760 later games it made forecasts worse than leaving the player out of the math.
VERSION = "college_availability_v2"
VERSIONS = {"ncaaf": "college_absences_v2"}      # football uses college_outs.py, whose sizes were fitted on past seasons
STATUSES = {"probable": .25, "out": 1., "doubtful": .75, "questionable": .5, "game time decision": .5, "day-to-day": .5}
PATHS = {"ncaaf": "football/college-football", "ncaab": "basketball/mens-college-basketball"}
SITE = "https://site.api.espn.com/apis/site/v2/sports"

def key(name):
    return re.sub(r"[^a-z0-9]", "", str(name or "").lower())

def stamp(value):
    try:
        d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return d.astimezone(timezone.utc) if d.tzinfo else None
    except (ValueError, TypeError):
        return None

def number(v):
    try:
        x = float(v)
        return x if math.isfinite(x) else 0.
    except (TypeError, ValueError):
        return 0.

def bounded(v, lo, hi):
    return max(lo, min(hi, v))

def probability(row):
    p = STATUSES.get(str(row.get("status", "")).lower(), 0.)
    return p * .5 if row.get("report_kind") == "secondary" else p

def fresh(row, now):
    checked = stamp(row.get("date"))
    if row.get("report_stale"): return False
    # The existing official/news report is game-specific; an old or unparseable
    # timestamp never creates a new adjustment.
    return bool(checked and now - timedelta(days=14) <= checked <= now)

def parse_box(sport, payload, tid):
    """Parse ESPN statistics labels rather than assuming any column positions."""
    team = next((t for t in (payload.get("boxscore") or {}).get("players", [])
                 if str((t.get("team") or {}).get("id")) == str(tid)), None)
    if not team:
        return None
    result = {}
    coverage = set()
    for group in team.get("statistics") or []:
        category = str(group.get("name") or "").lower()
        labels = [str(x).upper() for x in group.get("labels") or group.get("keys") or []]
        if sport == "ncaab":
            if "MIN" not in labels or "PTS" not in labels:
                continue
            category = "basketball"
        elif category not in ("passing", "rushing", "receiving", "defensive"):
            continue
        good = False
        for athlete in group.get("athletes") or []:
            person = athlete.get("athlete") or {}
            name = person.get("displayName") or person.get("shortName")
            raw = athlete.get("stats") or []
            if not name or len(raw) != len(labels) or athlete.get("didNotPlay"):
                continue
            d = dict(zip(labels, raw))
            p = result.setdefault(key(name), {"name": name})
            if category == "passing":
                # ESPN normally labels combined completions/attempts C/ATT.
                attempts = str(d.get("C/ATT", d.get("C-ATT", ""))).split("/")
                att = number(attempts[-1]) if len(attempts) == 2 else number(d.get("ATT"))
                if att <= 0: continue
                p.update(att=att, pass_y=number(d.get("YDS")), td=number(d.get("TD")), ints=number(d.get("INT")))
            elif category in ("rushing", "receiving"):
                if "YDS" not in d: continue
                p[category] = number(d["YDS"])
            elif category == "defensive":
                if "TOT" not in d and "TKL" not in d: continue
                p["tackles"] = number(d.get("TOT", d.get("TKL")))
            else:
                minutes = str(d["MIN"]).split(":")
                mins = number(minutes[0]) + (number(minutes[1])/60 if len(minutes)==2 else 0)
                if mins <= 0: continue
                p.update(mins=mins, pts=number(d["PTS"]), ast=number(d.get("AST")), reb=number(d.get("REB")))
            good = True
        if good: coverage.add(category)
    required = "passing" if sport == "ncaaf" else "basketball"
    return {"players": result, "coverage": coverage} if required in coverage else None

def summarize(boxes, category, field, name):
    usable = [b for b in boxes if b and category in b["coverage"]]
    vals = [b["players"].get(name, {}).get(field, 0.) for b in usable]
    return (mean(vals) if vals else None), vals

def regressed_qb(rows):
    att = sum(p.get("att", 0.) for p in rows)
    value = sum(p.get("pass_y", 0.) + 20*p.get("td", 0.) - 45*p.get("ints", 0.) for p in rows)
    return (value + 40*6.5)/(att+40), att

def hoops_impact(row, chance):
    """(points his team loses, points the other side gains, chance to use, why) from the player's own rating. If he has already been missing games,
    the team's number counts most of him, so a firm report only adds what is left."""
    from models import college_hoops as H
    worth, away = row["player_value"]; coef = H.LONG if away else H.REPORTED; off, def_ = worth*(coef+H.REPORTED_TOTAL)/2, worth*(coef-H.REPORTED_TOTAL)/2
    if row.get("already_in_rating"):
        firm = STATUSES.get(str(row.get("status","")).lower(),0.); left = max(0., firm-H.SAT[min(away,6)])
        return off, def_, left, f"missed the last {away} game{'' if away==1 else 's'}, so our number already counts most of it"
    return off, def_, chance, "his own rating: minutes and box-score value this season, above a replacement"


def player_impact(sport, row, boxes, unavailable):
    name, pos = key(row.get("player")), str(row.get("position", "")).upper()
    starter = bool(row.get("starting_qb"))
    if sport == "ncaaf" and pos == "QB":
        usable = [b for b in boxes if b and "passing" in b["coverage"]]
        if not usable:
            return (3.0, 0., "starter prior; replacement unknown", True) if starter else (0.,0.,"QB role not verified",True)
        rows = [b["players"].get(name, {}) for b in usable]
        q, att = regressed_qb(rows)
        total = sum(p.get("att", 0.) for b in usable for p in b["players"].values())
        share = att / max(total, 1.)
        if not starter and share < .5: return 0.,0.,"not established as primary QB",False
        if len(usable) >= 3 and not any(x.get("att",0) for x in rows[:3]):
            return 0.,0.,"no recent passing role; no extra QB penalty",False
        if not att:
            return (2.5,0.,"starter prior; insufficient passing data",True) if starter else (0.,0.,"QB role not verified",True)
        others = defaultdict(list)
        for b in usable:
            for k,p in b["players"].items():
                if k != name and k not in unavailable and p.get("att",0) > 0: others[k].append(p)
        stats = [(regressed_qb(ps), ps[0]["name"]) for ps in others.values()]
        backup, ba, bn = 5.3, 0., None
        if stats:
            (backup, ba), bn = max(stats, key=lambda x:x[0][1])
            # A few late-game throws are weak evidence of replacement quality.
            backup = (backup*ba + 5.3*35)/(ba+35)
        # Difference in adjusted yards per attempt, scaled by actual passing workload.
        workload = bounded(att/max(len(usable),1), 8., 35.)
        loss = bounded(1.5 + .065*(q-backup)*workload, 0., 6.5)
        return loss, 0., "passing workload and regressed efficiency; " + (f"observed backup {bn}" if bn else "replacement unknown, conservative prior"), not bn or ba < 25 or len(usable)<3
    if sport == "ncaab":
        minutes, vals = summarize(boxes,"basketball","mins",name)
        pts,_ = summarize(boxes,"basketball","pts",name)
        ast,_ = summarize(boxes,"basketball","ast",name)
        reb,_ = summarize(boxes,"basketball","reb",name)
        if minutes is None: return 0.,0.,"minutes and production unavailable",True
        if len(vals)>=3 and not any(vals[:3]): return 0.,0.,"no recent minutes; no extra penalty",False
        if minutes < 5: return 0.,0.,"limited recent minutes",False
        impact = bounded(.075*minutes+.045*pts+.065*ast+.025*reb,0.,4.)
        return .8*impact,.2*impact,"recent minutes and production versus replacement prior",len(vals)<3
    if pos in ("WR","RB","TE","FB"):
        y = []
        for b in boxes:
            if b and ("receiving" in b["coverage"] or "rushing" in b["coverage"]):
                p = b["players"].get(name,{})
                y.append(max(0.,p.get("receiving",0.)+p.get("rushing",0.)))
        if not y: return 0.,0.,"recent skill-player usage unavailable",True
        if len(y)>=3 and not any(y[:3]): return 0.,0.,"no recent offensive production; no extra penalty",False
        return bounded(.018*mean(y),0.,1.75),0.,"recent rushing/receiving production (replacement discounted)",len(y)<3
    if pos in ("DL","DE","DT","LB","DB","CB","S","SAF","EDGE"):
        tackles, vals = summarize(boxes,"defensive","tackles",name)
        if tackles is None: return 0.,0.,"defensive participation unavailable",True
        if len(vals)>=3 and not any(vals[:3]): return 0.,0.,"no recent tackle production; no extra penalty",False
        return 0.,bounded(.12*tackles,0.,.85),"recent tackle production; conservative defensive prior",len(vals)<3
    return 0.,0.,"reliable role/participation not available",True

def apply(sport, game, margin, total, report, histories, now):
    """Return adjusted margin/total and audit; histories newest first per team ID."""
    details, reasons = [], []
    impacts = {"home": [0.,0.], "away": [0.,0.]}
    generic = {"home": [0.,0.], "away": [0.,0.]}
    if report is None: reasons.append("no verified player availability report")
    for side in ("home","away"):
        team = game[side]
        rows = [r for r in report or [] if r.get("team")==team["abbr"] and probability(r)]
        seen=set(); unique=[]
        # A confirmed starting QB takes precedence over any duplicate.
        for r in sorted(rows,key=lambda x:(fresh(x,now),probability(x),bool(x.get("starting_qb"))),reverse=True):
            k=key(r.get("player"))
            if not k or k in seen: continue
            seen.add(k); unique.append(r)
        unavailable={key(x["player"]) for x in unique if fresh(x,now) and probability(x)==1}
        boxes=histories.get(str(team["id"]),[])
        qb_used=False
        for r in sorted(unique,key=lambda x:bool(x.get("starting_qb")),reverse=True):
            if r.get("report_kind")=="secondary": reasons.append("Secondary injury report; not an official game availability confirmation.")
            if not fresh(r,now):
                details.append({"team":team["abbr"],"player":r["player"],"status":"unresolved","reason":"missing or stale report timestamp","offense_loss":0.,"defense_loss":0.})
                reasons.append("Some injury reports are stale or undated; no new adjustment for them."); continue
            p=probability(r)
            if sport=="ncaab" and r.get("player_value"):
                off,def_,p,why=hoops_impact(r,p); unc=False
            elif r.get("already_in_rating"):
                off,def_,why,unc=0.,0.,"Prior missed-game adjustment retained; no duplicate charge",False
            elif sport=="ncaaf" and str(r.get("position","")).upper()=="QB" and qb_used:
                off,def_,why,unc=0.,0.,"additional QB absence; no double count",False
            else:
                off,def_,why,unc=player_impact(sport,r,boxes,unavailable)
                if sport=="ncaaf" and str(r.get("position","")).upper()=="QB" and off>0: qb_used=True
            generic[side][0]+=off*p; generic[side][1]+=def_*p
            replacement=None
            if sport=="ncaab" and not r.get("player_value") and off+def_>0 and not unc and sum(fresh(x,now) and not x.get("already_in_rating") for x in unique)==1:
                from college_basketball_health import replacement_value
                # Do not reallocate minutes to anyone with a potentially
                # meaningful absence report, including unconfirmed ones.
                other_missing={key(x["player"]) for x in unique if fresh(x,now) and probability(x)>=.25}
                try: replacement=replacement_value(key(r["player"]),boxes,other_missing)
                except (KeyError,TypeError,ValueError): replacement=None
                if replacement:
                    current=off+def_; change=.25*(replacement["full_margin_estimate"]-current)
                    # Alter only the margin; total remains the prior model's
                    # estimate until offensive/defensive effects are measured.
                    off+=change/2; def_+=change/2
                    replacement.update(generic_margin=round(current,3),blended_margin=round(off+def_,3),weight=.25)
                    why+="; observed replacement rotation (25% pilot)"
            off*=p; def_*=p
            impacts[side][0]+=off; impacts[side][1]+=def_
            details.append({"team":team["abbr"],"player":r["player"],"status":"estimated" if off or def_ else "unresolved" if unc else "no_extra_adjustment",
                            "offense_loss":round(off,3),"defense_loss":round(def_,3),"reason":why,"p_out":p,**({"replacement":replacement} if replacement else {})})
            if unc: reasons.append("some replacement or player-role inputs are missing")
            if p<1: reasons.append("some player statuses are uncertain")
    caps=(8.,3.) if sport=="ncaaf" else (7.,3.)
    for s in impacts:
        # Scale the recorded player losses too, so the audit reconciles.
        for i,field in enumerate(("offense_loss","defense_loss")):
            scale=min(1.,caps[i]/max(impacts[s][i],1e-9))
            impacts[s][i]*=scale
            for d in details:
                if d["team"]==game[s]["abbr"]: d[field]=round(d[field]*scale,3)
    hod,hdd=impacts["home"]; aod,add=impacts["away"]
    h0,a0=(total+margin)/2,(total-margin)/2
    h=max(0.,h0-hod+add); a=max(0.,a0-aod+hdd)
    # Widen the existing model uncertainty for missing/inexact roster inputs;
    # these are conservative policy increments, not a calibrated new SD.
    extra=2.5 if reasons else (1.5 if details else 0.)
    replacement_used=any(x.get("replacement") for x in details)
    gh,ga=generic["home"],generic["away"]
    gh=[min(x,caps[i]) for i,x in enumerate(gh)];ga=[min(x,caps[i]) for i,x in enumerate(ga)]
    old_h=max(0.,h0-gh[0]+ga[1]);old_a=max(0.,a0-ga[0]+gh[1])
    audit={"version":VERSION,"baseline":{"home_score":round(h0,2),"away_score":round(a0,2),"margin_home":round(margin,2),"total":round(total,2)},
           "adjusted":{"home_score":round(h,2),"away_score":round(a,2)},"margin_delta":round(h-a-margin,2),"total_delta":round(h+a-total,2),
           "players":details,"limitations":sorted(set(reasons)),"sd_extra":extra,"validated":False,
           **({"replacement_baseline":{"margin_home":round(old_h-old_a,3),"total":round(old_h+old_a,3)}, "replacement_pilot":True} if replacement_used else {})}
    return h-a,h+a,audit


def grade(saved, cards):
    """Append once per game from a frozen pregame forecast; never replace grades."""
    ledger = dict((saved or {}).get("games") or {})
    for c in cards:
        audit = c.get("availability_adjustment") or {}
        result = c.get("result") or {}; p = c.get("proj") or {}
        if not any(x.get("status")=="estimated" for x in audit.get("players",[])):
            continue
        start, captured = stamp(c.get("start_utc")), stamp(c.get("snapshot_captured_at"))
        if not start or not captured or captured >= start: continue
        h,a=result.get("home_score"),result.get("away_score")
        b=audit.get("baseline") or {}
        if not all(isinstance(v,(int,float)) and math.isfinite(v) for v in
                   (h,a,b.get("margin_home"),b.get("total"),b.get("home_win_prob"),p.get("margin_home"),p.get("total"),p.get("home_win_prob"))): continue
        if h==a: continue
        gid=f"{c['sport']}:{c['event_id']}"
        replacement=audit.get("replacement_baseline") or {}
        extra={}
        if all(isinstance(replacement.get(k),(int,float)) and math.isfinite(replacement[k]) for k in ("margin_home","total")):
            extra={"replacement_baseline_margin_error":abs(replacement["margin_home"]-(h-a)),"replacement_margin_error":abs(p["margin_home"]-(h-a))}
        ledger.setdefault(gid,{"sport":c["sport"],"captured":c["snapshot_captured_at"],"start":c["start_utc"],"version":audit.get("version"),
                              "baseline_margin_error":abs(b["margin_home"]-(h-a)),"adjusted_margin_error":abs(p["margin_home"]-(h-a)),
                              "baseline_total_error":abs(b["total"]-(h+a)),"adjusted_total_error":abs(p["total"]-(h+a)),
                              "baseline_brier":(b["home_win_prob"]-int(h>a))**2,"adjusted_brier":(p["home_win_prob"]-int(h>a))**2,**extra})
    return {"games":ledger}


def validation(saved):
    games=list((saved or {}).get("games",{}).values()); out={}
    for sport in PATHS:
        rows=[x for x in games if x["sport"]==sport and x.get("version")==VERSIONS.get(sport,VERSION)]
        out[sport]={"games":len(rows)}
        if rows:
            for k in ("baseline_margin_error","adjusted_margin_error","baseline_total_error","adjusted_total_error","baseline_brier","adjusted_brier"):
                out[sport][k]=round(mean(x[k] for x in rows),5)
        replacements=[x for x in rows if "replacement_margin_error" in x]
        if replacements:
            out[sport]["replacement_study"]={"games":len(replacements),**{k:round(mean(x[k] for x in replacements),5)
                for k in ("replacement_baseline_margin_error","replacement_margin_error")}}
    return out
