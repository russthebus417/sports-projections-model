"""How complete is the NBA's free daily lineup file, and how early are lineups confirmed?"""
import requests, collections
from datetime import datetime, timedelta
S=requests.Session(); S.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126 Safari/537.36","Referer":"https://www.nba.com/"})
al=collections.Counter(); gaps=[]
for k in range(0,12):
    d=(datetime(2026,12,29)-timedelta(days=k)).strftime("%Y%m%d")
    try: j=S.get(f"https://stats.nba.com/js/data/leaders/00_daily_lineups_{d}.json",timeout=25).json()
    except Exception as e: print("PROP none",d,repr(e)[:80]); continue
    for g in j["games"]:
        for s in ("homeTeam","awayTeam"):
            p=g[s]["players"]; c=collections.Counter((x["lineupStatus"],x["rosterStatus"],bool(x["position"])) for x in p); al.update(c)
            if k in (0,1,5) and s=="homeTeam": print("PROP",d,g["gameStatusText"],g[s]["teamAbbreviation"],len(p),dict(c),max([x["timestamp"] for x in p if x["lineupStatus"]=="Confirmed"] or [""]),[(x["playerName"],x["rosterStatus"],x["lineupStatus"]) for x in p if x["rosterStatus"]!="Active"][:4])
print("PROP all",dict(al))
