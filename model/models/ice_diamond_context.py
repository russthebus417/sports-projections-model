"""Research-only score deltas, never production inputs."""
from math import isfinite
import unicodedata

def valid(x):
    return isinstance(x,(int,float)) and not isinstance(x,bool) and isfinite(x)

def cap(x,b):
    return max(-b,min(b,x))

def name_key(s):
    return "".join(c for c in unicodedata.normalize("NFKD",str(s)).lower() if c.isascii() and c.isalnum())

def confirmed_goalie(info, roster, baseline):
    if not info or info.get("status")!="confirmed" or not info.get("name") or baseline.get("name")=="league_avg":
        return None
    matches=[g for g in roster if name_key(g["name"])==name_key(info["name"]) and valid(g.get("gsax60")) and g.get("shots",0)>=100]
    if len(matches)!=1 or not valid(baseline.get("gsax60")):
        return None
    return {"name":matches[0]["name"],"delta":cap(-.85*(matches[0]["gsax60"]-baseline["gsax60"]),.5)}

def special_teams(home, away, lg5, lgpp, lgpk):
    keys=("pp_minutes","pk_minutes","xgf60","xga60","pp_xgf60","pk_xga60")
    if not all(all(valid(t.get(k)) for k in keys) and t.get("games",0)>=10 for t in (home,away)):
        return None
    h=max(3.,min(10.,(home["pp_minutes"]+away["pk_minutes"])/2))/60-.11
    a=max(3.,min(10.,(away["pp_minutes"]+home["pk_minutes"])/2))/60-.11
    # Incremental PP time displaces even-strength time for both teams.
    def delta(off,defn,own):
        return cap(own*(off["pp_xgf60"]+defn["pk_xga60"]-lgpk)-(h+a)*(off["xgf60"]+defn["xga60"]-lg5),.35)
    return {"home":delta(home,away,h),"away":delta(away,home,a),"home_pp_minutes":round((h+.11)*60,2),"away_pp_minutes":round((a+.11)*60,2)}

def lineup_delta(order, hitters, team_ops, mu):
    if len(order)!=9 or len(set(order))!=9 or not valid(team_ops) or not .45<=team_ops<=1.1 or not valid(mu):
        return None
    vals=[hitters.get(pid) for pid in order]
    vals=[v if valid(v) and .3<=v<=1.5 else None for v in vals]
    if sum(v is not None for v in vals)<7:
        return None
    weights=[4.7,4.6,4.5,4.4,4.3,4.2,4.1,4.,3.9]
    ops=sum(w*(v if v is not None else team_ops) for w,v in zip(weights,vals))/sum(weights)
    return {"delta":cap(.5*mu*(ops/team_ops-1),.5),"lineup_ops":round(ops,3),"team_ops":round(team_ops,3),"rated":sum(v is not None for v in vals)}

def relief_pitches(team):
    pitchers=team.get("pitchers")
    if not isinstance(pitchers,list) or not pitchers or len(set(pitchers))!=len(pitchers):
        return None
    out={}
    for pid in pitchers[1:]:
        p=((team.get("players") or {}).get("ID"+str(pid)) or {}).get("stats",{}).get("pitching",{}).get("numberOfPitches")
        if not valid(p) or p<0 or p>150:
            return None
        out[pid]=p
    return out

def bullpen_delta(days, fips, baseline, park):
    if len(days)!=3 or any(not isinstance(d,dict) for d in days) or not all(valid(v) for v in (baseline,park)):
        return None
    tired=[]
    for pid in set().union(*(set(d) for d in days)):
        y,t,u=[d.get(pid,0) for d in days]
        if y>=25 or (y>0 and t>0) or (y+t>=45):
            f=(fips.get(pid) or {}).get("fip")
            if not valid(f):
                return None
            tired.append(max(.035,min(.14,.085+.05*(4.1-f))))
    penalty=min(.40,sum(tired))
    return {"delta":cap((penalty-baseline)*park,.5),"tired_arms":len(tired),"penalty":round(penalty,3)}
