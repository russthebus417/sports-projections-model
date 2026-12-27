"""Isolated NBA rotation and travel features. No production coefficients are changed."""
from __future__ import annotations
import math
from datetime import datetime
from zoneinfo import ZoneInfo

# Approximate home-market coordinates, not airport itineraries. Neutral venues
# and unknown locations are excluded rather than guessed.
E="America/New_York"; C="America/Chicago"; M="America/Denver"; P="America/Los_Angeles"
CITIES={
    "ATL":(33.75,-84.39,E),"BOS":(42.36,-71.06,E),"BKN":(40.68,-73.98,E),
    "CHA":(35.23,-80.84,E),"CHI":(41.88,-87.63,C),"CLE":(41.50,-81.69,E),
    "DAL":(32.78,-96.80,C),"DEN":(39.74,-104.99,M),"DET":(42.33,-83.05,E),
    "GSW":(37.77,-122.42,P),"HOU":(29.76,-95.37,C),"IND":(39.77,-86.16,E),
    "LAC":(33.96,-118.35,P),"LAL":(34.05,-118.24,P),"MEM":(35.15,-90.05,C),
    "MIA":(25.77,-80.19,E),"MIL":(43.04,-87.91,C),"MIN":(44.98,-93.27,C),
    "NOP":(29.95,-90.08,C),"NYK":(40.75,-73.99,E),"OKC":(35.47,-97.52,C),
    "ORL":(28.54,-81.38,E),"PHI":(39.95,-75.16,E),"PHX":(33.45,-112.07,"America/Phoenix"),
    "POR":(45.52,-122.68,P),"SAC":(38.58,-121.49,P),"SAS":(29.42,-98.49,C),
    "TOR":(43.65,-79.38,"America/Toronto"),"UTA":(40.76,-111.89,M),"WAS":(38.90,-77.04,E),
}

def finite(v):
    return isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v)

def clamp(v,lo,hi):
    return max(lo,min(hi,v))

def iso(v):
    try:
        d=datetime.fromisoformat(str(v).replace("Z","+00:00"))
        return d if d.tzinfo else None
    except (ValueError,TypeError):
        return None

def rotation_vector(minutes):
    if not isinstance(minutes,dict):
        return None
    values={str(k):float(v) for k,v in minutes.items() if finite(v) and v>0}
    s=sum(values.values())
    if not 216<=s<=330:
        return None
    return {k:v/s for k,v in values.items()}

def rotation_context(history, expected):
    """Compare closest historical rotations with the same recency-weighted population.

    This is an observational challenger, not a causal player-impact estimator.
    The baseline and neighbor pools are identical, and effects are regressed.
    """
    target=rotation_vector(expected)
    if not target:
        return None
    n=len(history.minutes)
    if not all(len(getattr(history,k,[]))==n for k in ("pace","ortg","drtg")):
        return None
    rows=[]
    for i,(mins,p,o,d) in enumerate(zip(history.minutes,history.pace,history.ortg,history.drtg)):
        vec=rotation_vector(mins)
        # A completed regulation NBA game has 240 team minutes; overtime adds 25.
        total=sum(float(v) for v in mins.values() if finite(v) and v>0)
        expected_total=240+25*round((total-240)/25)
        if not vec or expected_total<240 or abs(total-expected_total)>5 or not all(finite(x) for x in (p,o,d)):
            continue
        pace=p*240/expected_total    # convert OT-inclusive possessions to 48 minutes
        if not 75<=pace<=125 or not 70<=o<=160 or not 70<=d<=160:
            continue
        overlap=sum(min(v,vec.get(k,0)) for k,v in target.items())
        weight=.5**((n-1-i)/12.0)
        rows.append((weight,overlap,pace,o,d))
    if len(rows)<8 or max(r[1] for r in rows)<.78:
        return None
    general=[r[0] for r in rows]
    similar=[r[0]*math.exp(-8*(1-r[1])) for r in rows]
    eff=sum(similar)**2/sum(v*v for v in similar)
    if eff<4:
        return None
    shrink=eff/(eff+10)
    def delta(j,cap):
        a=sum(w*r[j] for w,r in zip(similar,rows))/sum(similar)
        b=sum(w*r[j] for w,r in zip(general,rows))/sum(general)
        return round(clamp(shrink*(a-b),-cap,cap),4)
    return {"pace_delta":delta(2,2),"off_delta":delta(3,4),"def_delta":delta(4,4),
            "games":len(rows),"effective_games":round(eff,2),"closest_rotation":round(max(r[1] for r in rows),3),
            "expected_minutes":round(sum(expected.values()),1)}

def great_circle(a,b):
    p1,p2=math.radians(a[0]),math.radians(b[0])
    dp=p2-p1;dl=math.radians(b[1]-a[1])
    x=math.sin(dp/2)**2+math.cos(p1)*math.cos(p2)*math.sin(dl/2)**2
    return 3958.76*2*math.asin(math.sqrt(clamp(x,0,1)))

def travel_context(recent, target_team, start, neutral=False):
    """Distance from last completed game's home market, not an assumed travel itinerary."""
    target=CITIES.get(target_team)
    if neutral or not target or not start or not start.tzinfo:
        return None
    # If the most recent scheduled game lacks a result, do not jump back to
    # an older venue: the actual travel sequence is uncertain.
    rows=[(iso(r.get("start_utc")),r) for r in recent]
    rows=[(dt,r) for dt,r in rows if dt and dt<start]
    if not rows:
        return None
    prev,r=max(rows,key=lambda x:x[0])
    if not r.get("done") or r.get("neutral") is not False:
        return None
    source=CITIES.get(r.get("venue_team"))
    if not source:
        return None
    hours=(start-prev).total_seconds()/3600
    if hours<12 or hours>14*24:
        return None
    miles=great_circle(source,target)
    shift=(start.astimezone(ZoneInfo(target[2])).utcoffset()-start.astimezone(ZoneInfo(source[2])).utcoffset()).total_seconds()/3600
    # Incremental travel penalty ONLY: ordinary B2B/rest already in base.
    # Capped research priors, not fitted coefficients.
    short=clamp((72-hours)/48,0,1)
    fatigue=clamp(short*(.00045*max(0,miles-150)+.12*abs(shift)+.08*max(0,shift)),0,1.8)
    return {"from":r["venue_team"],"to":target_team,"miles":round(miles),"timezone_shift":shift,
            "hours_between_starts":round(hours,1),"penalty":round(fatigue,4),"approximate":True}
