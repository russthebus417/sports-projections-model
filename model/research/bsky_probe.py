import requests
S=requests.Session(); S.headers["User-Agent"]="Russdex pregame news monitor"
B="https://public.api.bsky.app/xrpc/"
def g(p,**k):
    try: r=S.get(B+p,params=k,timeout=20); return r.status_code,(r.json() if r.headers.get("content-type","").startswith("application/json") else r.text[:200])
    except Exception as e: return 0,repr(e)[:150]
c,j=g("app.bsky.feed.searchPosts",q="ruled out tonight",sort="latest",limit=10); print("PROP search",c,str(j)[:300])
for q in ("Shams Charania","NBA injury report","Underdog NBA","NFL insider Schefter","Rapoport","college basketball Rothstein","FantasyLabs NBA","NHL insider","rotowire","NBA news","Goodman hoops","beat writer Blazers","beat writer Hornets","Daily Faceoff"):
    c,j=g("app.bsky.actor.searchActors",q=q,limit=5); print("PROP actors",q,c,[(a["handle"],a.get("displayName"),a.get("createdAt","")[:10]) for a in j.get("actors",[])] if isinstance(j,dict) else j)
for h in ("shamscharania.bsky.social","underdognba.bsky.social","rapsheet.bsky.social","adamschefter.bsky.social","rotowire.bsky.social","jeffgoodman.bsky.social","chrisbhaynes.bsky.social","themarcstein.bsky.social","espn.com","nba.com"):
    c,j=g("app.bsky.feed.getAuthorFeed",actor=h,limit=5,filter="posts_no_replies"); print("PROP feed",h,c,[(p["post"]["record"].get("createdAt","")[:16],p["post"]["record"].get("text","")[:90].replace("\n"," ")) for p in j.get("feed",[])] if isinstance(j,dict) else j)
