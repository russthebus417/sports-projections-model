"""Verify the documented free PitchAPI xG coverage; requires user-supplied secret."""
from __future__ import annotations
import argparse,json,math,os
from pathlib import Path
import requests

BASE="https://api.pitchapi.dev/v1"
TARGETS={"EPL":({"premierleague"},{"england","unitedkingdom","eng","gb","gbr","gbeng"}),
         "La Liga":({"laliga","laligaeasports","primeradivision"},{"spain","esp","es"}),
         "Serie A":({"seriea","serieaenilive"},{"italy","ita","it"}),
         "Bundesliga":({"bundesliga"},{"germany","ger","deu","de"}),
         "Ligue 1":({"ligue1","ligue1mcdonalds"},{"france","fra","fr"}),
         "UCL":({"uefachampionsleague","championsleague"},set()),
         "MLS":({"mls","majorleaguesoccer"},{"usa","us","unitedstates","unitedstatesofamerica","usacanada","unitedstatescanada"})}
def k(s):return "".join(c for c in str(s).casefold() if c.isalnum())
def array(data,key):
    if isinstance(data,list):return data
    if isinstance(data,dict) and isinstance(data.get(key),list):return data[key]
    raise ValueError(f"Unexpected {key} envelope")
def pick_league(catalogue,code):
    names,countries=TARGETS[code]
    matches=[]
    for r in catalogue:
        country=r.get("country") or r.get("country_code")
        if isinstance(country,dict):country=country.get("name") or country.get("code")
        if k(r.get("name")) in names and (not countries or k(country) in countries):
            matches.append(r)
    return matches[0] if len(matches)==1 else None
def probe_shots(match,payload):
    """Coverage only; require complete finite per-shot xG with actual coordinates."""
    home=(match.get("home_team") or {}).get("id");away=(match.get("away_team") or {}).get("id")
    if not home or not away or home==away:return {"valid":False,"reason":"team_ids_missing"}
    raw=[]
    for p in payload.get("periods",[]):
        raw.extend(p.get("shots") or [])
    # Dedupe identical shot ids; conflicting duplicates invalidate a match.
    seen={}; shots=[]
    for s in raw:
        sid=s.get("id")
        if sid and sid in seen:
            if s!=seen[sid]:return {"valid":False,"reason":"duplicate_conflict"}
            continue
        if sid:seen[sid]=s
        shots.append(s)
    if not shots:return {"valid":False,"reason":"empty_shotmap"}
    counts={home:0,away:0};good=0
    def finite(v):return isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v)
    for s in shots:
        team=s.get("team_id");v=s.get("expected_goals");x=s.get("x");y=s.get("y")
        if team in counts and finite(v) and 0<=v<=1 and finite(x) and finite(y) and 0<=x<=105 and 0<=y<=68:
            counts[team]+=1;good+=1
    return {"valid":good==len(shots) and min(counts.values())>0,"shot_count":len(shots),"complete_shots":good}

def execute(key, sample=5):
    session=requests.Session();session.headers["X-API-KEY"]=key
    def get(path,params=None):
        # Prevent credential disclosure in any report. Never echo request headers/body.
        r=session.get(BASE+path,params=params,timeout=25)
        if r.status_code!=200:raise RuntimeError(f"HTTP {r.status_code}")
        data=r.json()
        if "data" not in data:raise RuntimeError("missing data envelope")
        return data["data"]
    cats=array(get("/leagues"),"leagues");out={}
    for code in TARGETS:
        league=pick_league(cats,code)
        if league is None:out[code]={"status":"unresolved_league"};continue
        try:
            matches=array(get(f"/leagues/{league['id']}/matches",{"status":"played"}),"matches")
            finished=[m for m in matches if m.get("status")=="finished" and m.get("id") and m.get("time_utc")]
            chosen=sorted(finished,key=lambda m:m["time_utc"],reverse=True)[:sample]
            data=[]
            for m in chosen:
                try:data.append({"date":m["time_utc"],**probe_shots(m,get(f"/matches/{m['id']}/shots"))})
                except Exception as exc:data.append({"date":m["time_utc"],"valid":False,"error":type(exc).__name__+(" "+str(exc) if isinstance(exc,RuntimeError) else "")})
            out[code]={"status":"sampled","finished_matches":len(finished),"sampled":len(data),
                       "complete_shotmaps":sum(d["valid"] for d in data),"matches":data}
        except Exception as exc:out[code]={"status":"error","kind":type(exc).__name__}
    return {"source":"PitchAPI","scope":"Small recent sample, not a full-season coverage guarantee or a validated probability model.","leagues":out}
def main():
    p=argparse.ArgumentParser();p.add_argument("--output",required=True,type=Path);p.add_argument("--sample",type=int,default=5);a=p.parse_args()
    key=os.environ.get("PITCHAPI_API_KEY","").strip()
    if not key:result={"source":"PitchAPI","status":"not_tested","reason":"Set PITCHAPI_API_KEY as a GitHub Actions secret; no key supplied."}
    else:result=execute(key,max(1,min(a.sample,20)))
    a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(json.dumps(result,indent=2)+"\n");print(json.dumps(result,indent=2))
if __name__=="__main__":main()
