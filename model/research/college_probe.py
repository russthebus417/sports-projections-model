"""Which sources of college absences can the update job read, and do they allow it?"""
import re, requests, json
from urllib import robotparser
from urllib.parse import urlparse
import config
UA="Mozilla/5.0 (compatible; sports-projections-model; +https://github.com/russthebus417/sports-projections-model)"
U={"sbd":"https://www.sportsbettingdime.com/news/college-football/2026-bowl-opt-out-tracker-players-injuries/","sbr":"https://www.sportsbookreview.com/picks/college-football/opt-out-tracker-injuries-transfers-coaching-changes-bowl-games-2026-27/",
"covers":"https://www.covers.com/ncaaf/bowl-game-opt-out-tracker","an":"https://www.actionnetwork.com/ncaaf/2026-college-football-bowl-news-tracker-opt-outs-transfer-portal-injuries-coaching-changes-updates","coversinj":"https://www.covers.com/sport/football/ncaaf/injuries",
"espninj":"https://site.api.espn.com/apis/site/v2/sports/football/college-football/injuries","espnteamnews":"https://site.api.espn.com/apis/site/v2/sports/football/college-football/news?team=135&limit=50","espngame":"https://site.api.espn.com/apis/site/v2/sports/football/college-football/summary?event=401874422",
"espnroster":"https://site.api.espn.com/apis/site/v2/sports/football/college-football/teams/135/roster","aninj":"https://api.actionnetwork.com/web/v1/leagues/2/injuries","aninj2":"https://api.actionnetwork.com/web/v2/injuries/ncaaf","aninj3":"https://api.actionnetwork.com/web/v1/injuries/ncaaf"}
for k,u in U.items():
    p=urlparse(u);rb="?"
    try:
        t=requests.get(f"{p.scheme}://{p.netloc}/robots.txt",headers={"User-Agent":UA},timeout=20);rp=robotparser.RobotFileParser();rp.parse(t.text.splitlines());rb=(t.status_code,rp.can_fetch("sports-projections-model",u))
    except Exception as e: rb=repr(e)[:60]
    try:
        r=requests.get(u,headers={"User-Agent":UA},timeout=30);x=r.text;print("PROP",k,r.status_code,len(x),"robots",rb,"Lindsey" in x,"Heintschel" in x,flush=True)
        if r.status_code!=200: continue
        if k in("sbd","sbr","covers","an"):
            for w in("Lindsey","Chiles","Houser"):
                i=x.find(w);print("PROP  >",k,w,re.sub(r"\s+"," ",x[max(0,i-350):i+250]),flush=True)
            print("PROP  heads",k,[re.sub("<.*?>","",h)[:60] for h in re.findall(r"<h[2345][^>]*>.*?</h[2345]>",x,re.S)][:45])
        elif k=="espnteamnews": print("PROP ",[a.get("headline") for a in r.json().get("articles",[])][:15])
        elif k=="espngame": print("PROP ",json.dumps(r.json().get("injuries"))[:900])
        elif k=="espninj": print("PROP ",[(t.get("displayName"),[(i["athlete"]["displayName"],i["status"]) for i in t["injuries"]][:4]) for t in r.json()["injuries"]])
        elif k=="espnroster": a=r.json().get("athletes") or [];its=[i for q in a for i in q.get("items",[])];print("PROP ",len(its),"Lindsey" in x,json.dumps([(i.get("status"),i.get("injuries")) for i in its if "Lindsey" in i.get("displayName","")])[:300])
        else: print("PROP ",re.sub(r"\s+"," ",x[:600]))
    except Exception as e: print("PROP",k,repr(e)[:150],"robots",rb,flush=True)
