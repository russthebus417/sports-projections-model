import requests, json, pandas as pd
from models import college_rating as C
S=requests.Session();S.headers["User-Agent"]="Mozilla/5.0"
def say(*a): print("PROP",*[str(x)[:700] for x in a],flush=True)
B="https://site.api.espn.com/apis/site/v2/sports/football/college-football/scoreboard"
for q in ("dates=20241005&groups=80&limit=500","dates=20241001-20241007&groups=80&limit=500","dates=20241001-20241007&groups=80&limit=900","dates=2024&seasontype=2&week=6&groups=80&limit=300","dates=2019&seasontype=2&week=6&groups=80&limit=300"):
    r=S.get(B+"?"+q,timeout=30); j=r.json() if r.ok else {}; e=j.get("events") or []; say(q,r.status_code,len(e),json.dumps(e[0]["competitions"][0].get("venue")) if e else r.text[:200])
for y in range(2016,2027,1):
    d=pd.read_csv(C.FILES["ncaaf"].format(season=y),low_memory=False); d=d[d.status.eq("STATUS_FINAL")&d.home_abbreviation.isin(["ALA","OSU","MICH","WIS","IOWA","NEB"])]; n=0;ex=None
    for i in d.game_id.astype(int).tolist()[5:15]:
        r=S.get(f"https://sports.core.api.espn.com/v2/sports/football/leagues/college-football/events/{i}/competitions/{i}/odds?limit=30",timeout=20)
        it=(r.json().get("items") or []) if r.ok else []
        t=[(x["provider"]["name"],x.get("overUnder"),(x.get("close") or {}).get("total",{}) if isinstance((x.get("close") or {}).get("total"),dict) else None, x.get("underOdds")) for x in it if x.get("overUnder")]
        if t: n+=1; ex=ex or (len(it),t[:4])
    say(y,"with totals",n,"of 10",ex)
