"""Which free feeds name NBA starters before tip, and how early?"""
import requests, json
S=requests.Session(); S.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126 Safari/537.36","Referer":"https://www.nba.com/","Origin":"https://www.nba.com"})
for u in ("https://stats.nba.com/js/data/leaders/00_daily_lineups_20261229.json","https://stats.nba.com/js/data/leaders/00_daily_lineups_20261228.json","https://cdn.nba.com/static/json/liveData/scoreboard/todaysScoreboard_00.json"):
    try:
        r=S.get(u,timeout=25); print("PROP",r.status_code,u,r.headers.get("last-modified"),len(r.content),r.text[:900].replace("\n"," "))
    except Exception as e: print("PROP ERR",u,repr(e)[:150])
B="https://site.api.espn.com/apis/site/v2/sports/"
for sp,lg in (("basketball","nba"),("hockey","nhl")):
    for d in ("20261228","20261229"):
        for e in S.get(f"{B}{sp}/{lg}/scoreboard?dates={d}",timeout=20).json().get("events",[])[:3]:
            j=S.get(f"{B}{sp}/{lg}/summary?event={e['id']}",timeout=20).json(); bx=j.get("boxscore",{}).get("players",[]); n=sum(bool(a.get("starter")) for t in bx for s in t.get("statistics",[]) for a in s.get("athletes",[]))
            c=e["competitions"][0]; pr=[(p.get("name"),p.get("status",{}),p.get("athlete",{}).get("displayName")) for x in c["competitors"] for p in x.get("probables",[])]
            print("PROP",lg,d,e["shortName"],e["status"]["type"]["name"],"keys",[k for k in j][:25],"starters",n,"rosters",len(j.get("rosters",[])),"probables",str(pr)[:300])
