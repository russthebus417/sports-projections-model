from playwright.sync_api import sync_playwright
U = ["https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates=20261225&limit=100", "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates=20261225", "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard",
     "https://site.web.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates=20261225", "https://site.web.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates=20261225&limit=100", "https://site.api.espn.com/apis/site/v2/sports/hockey/nhl/scoreboard?dates=20261226",
     "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard?dates=20261226", "https://site.api.espn.com/apis/site/v2/sports/baseball/mlb/scoreboard?dates=20260901", "https://cdn.espn.com/core/nba/scoreboard?xhr=1&date=20261225"]
with sync_playwright() as p:
    for name, kw in (("chrome", dict(channel="chrome")),):
        b = p.chromium.launch(**kw); c = b.new_page(); c.on("response", lambda r: "espn" in r.url and print("PROP   resp", r.status, r.url[-60:], {k: v for k, v in r.headers.items() if k in ("access-control-allow-origin", "server", "via", "x-cache", "cache-control", "content-type")}))
        c.goto("https://russthebus417.github.io/sports-projections-model/data/live-config.json")
        for _ in range(3):
            for u in U: print("PROP", name, u[8:100], c.evaluate("async u=>{try{const r=await fetch(u,{credentials:'omit'});const j=await r.json();return r.status+' events '+(j.events||[]).length}catch(e){return 'FAIL '+e.message}}", u))
import requests
for u in U[:2]:
    for h in ({}, {"Origin": "https://russthebus417.github.io"}): r = requests.get(u, headers=h); print("PROP req", u[-30:], h, r.status_code, r.headers.get("access-control-allow-origin"), r.text[:120])
