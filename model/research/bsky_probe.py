import requests, re
from xml.etree import ElementTree as ET
S=requests.Session(); S.headers["User-Agent"]="Mozilla/5.0 (compatible; Russdex pregame news monitor)"
B="https://public.api.bsky.app/xrpc/"
def g(p,**k):
    try: r=S.get(B+p,params=k,timeout=20); return r.status_code,(r.json() if "json" in r.headers.get("content-type","") else {})
    except Exception as e: return 0,{}
for h in "rapsheet dailyfaceoff rotowirenba rotowirenfl jonrothstein petethamel mikegarafolo tompelissero albertbreer jaygler nbainjuryreport nflinjuryalerts fieldyates chrismortensen mikevorkunov howardbeck jakelfischer kevinoconnor anthonyslater tedrooks mattnorlander goodmanhoops rossdellenger brettmcmurphy slmandel nicoleauerbach ralphrusso elliottefriedman frankseravalli pierrevlebrun emilymkaplan darrendreger lineups fantasylabsnba realgm hoopshype espnnba nflnetwork nfl nhl ncaa cbssports yahoosports theathletic bleacherreport".split():
    for suf in (".bsky.social",):
        c,j=g("app.bsky.feed.getAuthorFeed",actor=h+suf,limit=30,filter="posts_no_replies"); f=j.get("feed") or []
        if f: n=sum(x["post"]["record"].get("createdAt","")>"2026-12-27" for x in f); print("PROP bsky",h,"last",f[0]["post"]["record"].get("createdAt","")[:16],"recent",n,"|",f[0]["post"]["record"].get("text","")[:80].replace("\n"," "))
for q in ("NBA reporter injury","NHL reporter lineup","NFL reporter","college basketball reporter injury","Rothstein","Thamel","Garafolo","Pelissero","Seravalli","Friedman hockey","LeBrun","Underdog NFL","Underdog NHL","Scott Agness","Jake Fischer NBA"):
    c,j=g("app.bsky.actor.searchActors",q=q,limit=6)
    for a in j.get("actors",[]):
        c,k=g("app.bsky.feed.getAuthorFeed",actor=a["did"],limit=10,filter="posts_no_replies"); f=k.get("feed") or []
        if f and f[0]["post"]["record"].get("createdAt","")>"2026-12-27": print("PROP active",q,a["handle"],a.get("displayName"),f[0]["post"]["record"]["createdAt"][:16],f[0]["post"]["record"].get("text","")[:70].replace("\n"," "))
for u in ("https://www.rotowire.com/rss/news.php?sport=NBA","https://www.rotowire.com/rss/news.php?sport=NFL","https://www.rotowire.com/rss/news.php?sport=NHL","https://www.rotowire.com/rss/news.php?sport=CBB","https://www.rotowire.com/rss/news.php?sport=CFB","https://www.rotowire.com/rss/news.php?sport=SOCCER","https://www.espn.com/espn/rss/nba/news","https://www.espn.com/espn/rss/ncb/news","https://www.cbssports.com/rss/headlines/nba/","https://www.cbssports.com/rss/headlines/college-basketball/","https://sports.yahoo.com/nba/rss.xml","https://www.nbcsports.com/fantasy/basketball/player-news.rss","https://www.rotowire.com/robots.txt"):
    try:
        r=S.get(u,timeout=20); t=r.text
        if u.endswith("robots.txt"): print("PROP robots",r.status_code,t[:700].replace("\n"," / ")); continue
        it=ET.fromstring(r.content).findall(".//item"); print("PROP rss",r.status_code,u,len(it),[( (i.findtext("title") or "")[:80],(i.findtext("pubDate") or "")[:25],(i.findtext("description") or "")[:120]) for i in it[:3]])
    except Exception as e: print("PROP rss",u,repr(e)[:120])
