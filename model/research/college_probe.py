"""One-off: what the free feeds offer for college."""
import json, requests
from data import multibook_free as M
import config
UA={"User-Agent":config.USER_AGENT,"Origin":"https://russthebus417.github.io"}
def get(u):
    r=requests.get(u,headers=UA,timeout=40);return r.status_code,r.headers.get("access-control-allow-origin"),(r.json() if r.status_code==200 else {}),len(r.content)
for s,divs in(("ncaaf",("","&division=FBS")),("ncaab",("","&division=D1"))):
    for d in divs:
        for day in ("20261226","20261228","20261219","20251115","20240210","20231118"):
            c,o,j,n=get(f"{M.BASE}/{s}?bookIds={M.REQUEST_IDS}&period=game&date={day}{d}")
            g=M.parse_games(j,sport=s) if j else []
            print("PROP AN",s,d or "-",day,c,"cors",o,"games",len(j.get("games") or []),"with books",sum(bool(x["lines"]) for x in g),"open",sum(any(l.open_spread_home is not None for l in x["lines"]) for x in g),"kb",n//1024,flush=True)
            if g and day=="20261226": print("PROP sample",[(x["away_team"],x["away_abbr"],x["home_team"],x["home_abbr"],[(l.book,l.spread_home,l.total,l.ml_home) for l in x["lines"]][:5]) for x in g[:3]])
for path,grp in(("football/college-football","80"),("football/college-football","81"),("basketball/mens-college-basketball","50")):
    for day in("20261226","20261228"):
        for host in("site.web.api","site.api"):
            c,o,j,n=get(f"https://{host}.espn.com/apis/site/v2/sports/{path}/scoreboard?dates={day}&groups={grp}&limit=500")
            ev=j.get("events") or []
            print("PROP ESPN",host,path,grp,day,c,"cors",o,len(ev),"kb",n//1024, [e["name"] for e in ev[:2]], flush=True)
            if ev and day=="20261226" and host=="site.api": print("PROP team",json.dumps(ev[0]["competitions"][0]["competitors"][0])[:900])
for path in("football/college-football","basketball/mens-college-basketball"):
    c,o,j,n=get(f"https://site.api.espn.com/apis/site/v2/sports/{path}/injuries");print("PROP inj",path,c,len(j.get("injuries") or []),n//1024)
