import requests
S=requests.Session(); S.headers["User-Agent"]="Mozilla/5.0"
for u in ("https://site.api.espn.com/apis/site/v2/sports/soccer/eng.1/scoreboard?dates=20251101-20251130&limit=300","https://site.api.espn.com/apis/site/v2/sports/soccer/eng.1/scoreboard?dates=20251101&limit=100","https://site.api.espn.com/apis/site/v2/sports/soccer/eng.1/scoreboard?dates=202511&limit=200","https://site.api.espn.com/apis/site/v2/sports/soccer/eng.1/scoreboard?dates=2025&limit=900"):
    r=S.get(u,timeout=30); print("PROP",r.status_code,len(r.content),u[-40:],r.text[:120].replace("\n"," "))
    try: e=r.json().get("events") or []; print("PROP",len(e), e and (e[0]["id"],e[0]["competitions"][0]["status"]["type"]))
    except Exception as x: print("PROP",repr(x)[:100])
