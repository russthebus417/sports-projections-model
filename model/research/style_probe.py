import requests, json, time
S = requests.Session(); S.headers["User-Agent"] = "Mozilla/5.0"
def say(*a): print("PROP", *[str(x)[:900] for x in a], flush=True)
tags = []
for p in (1, 2, 3):
    r = S.get(f"https://api.github.com/repos/sportsdataverse/sportsdataverse-data/releases?per_page=100&page={p}", timeout=30)
    if r.ok:
        for x in r.json():
            if "cfb" in x["tag_name"] or "football" in x["tag_name"]: say(x["tag_name"], [a["name"] for a in x["assets"] if a["name"].endswith((".csv", ".parquet"))][-6:])
i = "401628374"
for u in (f"https://site.api.espn.com/apis/site/v2/sports/football/college-football/summary?event={i}", f"https://sports.core.api.espn.com/v2/sports/football/leagues/college-football/events/{i}/competitions/{i}/competitors/333/statistics", f"https://site.api.espn.com/apis/site/v2/sports/football/college-football/summary?event={i}&enable=boxscore"):
    t = time.time(); r = S.get(u, timeout=30); j = r.json() if r.ok else {}; say(u[-60:], r.status_code, len(r.content), round(time.time() - t, 2), list(j)[:12])
    if j.get("boxscore"): say(json.dumps(j["boxscore"].get("teams", [])[:1]))
