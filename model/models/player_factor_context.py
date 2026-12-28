"""Research-only player impact: signed NBA O/D and NHL 5v5 absences.

Coefficients are conservative priors. Missing or ambiguous matches never become
confirmed absences, and already-baked availability is explicitly discounted.
"""
from math import isfinite
from datetime import date
import unicodedata

def finite(x):
    return isinstance(x,(int,float)) and not isinstance(x,bool) and isfinite(x)

def cap(x,b):
    return max(-b,min(b,x))

def key(s):
    return "".join(c for c in unicodedata.normalize("NFKD",str(s)).lower() if c.isascii() and c.isalnum())

def valid_split(o,d,total):
    return all(finite(v) and abs(v)<=30 for v in (o,d,total)) and abs(o+d-total)<=.3

def nba_split_ratings(frame,before):
    """Both components must come from the same strictly earlier snapshot."""
    cols={"player_id","as_of","o_current_impact","d_current_impact","current_impact"}
    if not cols.issubset(frame.columns):
        return {}
    data=frame[frame.as_of.astype(str).str[:10]<before].sort_values("as_of").drop_duplicates("player_id",keep="last")
    out={}
    for r in data.itertuples():
        try:
            stamp=date.fromisoformat(str(r.as_of)[:10])
            age=(date.fromisoformat(before)-stamp).days
            o,d,n=(float(getattr(r,k)) for k in ("o_current_impact","d_current_impact","current_impact"))
            if 0<age<=21 and valid_split(o,d,n):
                out[int(r.player_id)]=(o,d)
        except (ValueError,TypeError,OverflowError):
            continue
    return out

def nba_rotation_split(history,expected,ratings):
    """Tonight minus the same 75% season / 25% recent rotation reference.
    Normalize overtime minutes, require high rating coverage, never add a
    second net-margin correction to the lineup model.
    """
    if len(history.minutes)<8 or not expected:
        return None
    def score(mins,tonight=False):
        values={p:float(m) for p,m in mins.items() if finite(m) and m>0}
        n=sum(values.values())
        if tonight:
            if not 216<=n<=264:return None
        elif not 235<=n<=330 or abs(n-(240+25*round((n-240)/25)))>5:
            return None
        known=sum(m for p,m in values.items() if p in ratings)
        if known/n<.85:return None
        # Missing minutes use the same neutral replacement prior on both components.
        return tuple(sum(m*(ratings.get(p,(-1.25,-1.25))[i]) for p,m in values.items())/n*5 for i in (0,1))
    cur=score(expected,True)
    if cur is None:return None
    rows=[]
    for i,m in enumerate(history.minutes):
        s=score(m)
        if s is not None:rows.append((s,.5**((len(history.minutes)-1-i)/15)))
    if len(rows)<8 or len(rows)<.75*len(history.minutes):return None
    def delta(j):
        baseline=.75*sum(s[j] for s,w in rows)/len(rows)+.25*sum(s[j]*w for s,w in rows)/sum(w for s,w in rows)
        return round(cap(cur[j]-baseline,6),4)
    return {"off_delta":delta(0),"def_delta":delta(1),"games":len(rows),"rated_minutes_pct":round(100*sum(m for p,m in expected.items() if p in ratings)/sum(expected.values()),1)}

def nba_injury_split(details,penalty):
    """Replace 70/30 only on verified player O/D rows, scaling to the existing cap."""
    eligible=[r for r in details if finite(r.get("applied_pts")) and r["applied_pts"]>0]
    total=sum(r["applied_pts"] for r in eligible)
    if not total or not finite(penalty) or penalty<0:return None
    rated=[r for r in eligible if finite(r.get("off_share")) and 0<=r["off_share"]<=1]
    if not rated:return None
    known=sum(r["applied_pts"] for r in rated)
    change=sum(2*(.7-r["off_share"])*r["applied_pts"] for r in rated)*min(1.,penalty/total)
    return {"delta":round(cap(change,4),4),"rated_pts":round(known,2),"players":len(rated)}

def hockey_skater_rows(df):
    cols={"name","team","position","situation","games_played","icetime","timeOnBench","OnIce_F_xGoals","OnIce_A_xGoals","OffIce_F_xGoals","OffIce_A_xGoals"}
    if not cols.issubset(df.columns):return {}
    out={}
    for r in df[df.situation=="5on5"].to_dict("records"):
        if str(r["position"]).upper() not in ("C","L","R","LW","RW","D","F"):continue
        out.setdefault(str(r["team"]).upper(),{}).setdefault(key(r["name"]),[]).append(r)
    return out

def hockey_position_group(position):
    p=str(position or "").strip().upper()
    if p in ("C","L","R","LW","RW","F","CENTER","CENTRE","LEFT WING","RIGHT WING","FORWARD"): return "F"
    if p in ("D","LD","RD","DEFENSE","DEFENCE","DEFENSEMAN","DEFENCEMAN"): return "D"
    if p in ("G","GOALIE","GOALTENDER"): return "G"
    return None


def hockey_skater_losses(roster,injuries,team_games,miss_prob,coverage=None):
    """Expected impact relative to team's current on/off baseline; no goalie or PP correction.
    Publish match/usage coverage separately even if the numerical experiment is withheld."""
    rows=[]
    if coverage is not None:
        coverage.update(source="MoneyPuck team-season 5-on-5 on/off and reported injuries",players=rows,
                        detail="Reported skaters only; absence of a report does not establish availability.")
    enough=finite(team_games) and team_games>=10
    matched=[];seen=set();off=defense=0.
    for i in injuries:
        nm=key(i.get("player"))
        if not nm or not i.get("player"):continue
        mp=miss_prob(i.get("status"))
        if not finite(mp) or mp<.5 or mp>1:continue
        group=hockey_position_group(i.get("position"))
        if group=="G":continue
        row={"name":i["player"],"position":i.get("position"),"status":i.get("status"),"miss_prob":mp,
             "source":i.get("source") or "Reported injury","reported_at":i.get("date")}
        row["coverage"]="unmatched_or_ambiguous"
        rows.append(row)
        entries=roster.get(nm) or []
        if group:
            entries=[r for r in entries if hockey_position_group(r.get("position"))==group]
        if len(entries)!=1:continue
        r=entries[0]
        ident=(nm,hockey_position_group(r.get("position")),str(r.get("playerId") or ""))
        if ident in seen:
            rows.pop();continue
        seen.add(ident)
        row["coverage"]="insufficient_history"
        row["position"]=r["position"]
        try:
            gp,on,bench,gf,ga,bf,ba=[float(r[k]) for k in ("games_played","icetime","timeOnBench","OnIce_F_xGoals","OnIce_A_xGoals","OffIce_F_xGoals","OffIce_A_xGoals")]
        except (TypeError,ValueError,KeyError):continue
        if not all(finite(v) and v>=0 for v in (gp,on,bench,gf,ga,bf,ba)):continue
        row.update(games_played=int(gp),five_on_five_minutes=round(on/60,1),minutes_per_game=round(on/(60*gp),1) if gp else None)
        if not enough or gp<5 or gp>team_games+2 or on<7200 or bench<7200 or not 180<=on/gp<=1800:continue
        onh,offh=on/3600,bench/3600
        if max(gf/onh,ga/onh,bf/offh,ba/offh)>12:continue
        usage=onh/gp
        reliability=min(1.,on/18000,bench/18000)
        scale=.35*reliability*usage*min(1.,gp/team_games)*mp
        o=cap((gf/onh-bf/offh)*scale,.15)
        d=cap((ba/offh-ga/onh)*scale,.15)
        off+=o;defense+=d
        row.update(coverage="rated",participation_pct=round(100*min(1.,gp/team_games),1),
                   on_xgf60=round(gf/onh,2),off_xgf60=round(bf/offh,2),
                   on_xga60=round(ga/onh,2),off_xga60=round(ba/offh,2))
        matched.append({"name":str(r["name"]),"position":r["position"],"miss_prob":mp,"offense_lost":round(o,4),"defense_lost":round(d,4)})
    if coverage is not None:
        coverage.update(reported=len(rows),rated=len(matched),unrated=len(rows)-len(matched))
    if not matched:return None
    return {"offense_lost":round(cap(off,.30),4),"defense_lost":round(cap(defense,.30),4),"players":matched}

def internal_weight(game,metric):
    """Use the actual ensemble component share, or full A for unblended cards."""
    x=game.get("ensemble_inputs")
    if not x:return 1.
    w=((x.get("ensemble") or {}).get("total" if metric=="total" else "ml") or {}).get("weights")
    if not isinstance(w,list) or len(w)!=2 or not all(finite(v) and 0<=v<=1 for v in w) or abs(sum(w)-1)>1e-3:return None
    return w[0]
