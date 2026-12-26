import json, requests
O = {"Origin": "https://russthebus417.github.io", "Referer": "https://russthebus417.github.io/", "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1", "Accept": "*/*"}
U = {"espn_score": "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates=20261225", "espn_nfl": "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard?dates=20261225",
 "espn_inj": "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries",
 "an_nba": "https://api.actionnetwork.com/web/v2/scoreboard/nba?bookIds=15,30,49,68,69,71,75&date=20261226&periods=event",
 "an_props": "https://api.actionnetwork.com/web/v2/scoreboard/nba/markets?customPickTypes=core_bet_type_27_points&date=20261226",
 "raw": "https://raw.githubusercontent.com/russthebus417/sports-projections-model/model-data/dashboard.json?v=1"}
for k, u in U.items():
    r = requests.get(u, headers=O, timeout=30); h = r.headers
    print("PROP", k, r.status_code, len(r.content), {x: h.get(x) for x in ("access-control-allow-origin", "access-control-allow-credentials", "cache-control", "age", "vary", "x-cache")})
s = requests.get(U["espn_score"], headers=O, timeout=30).json()["events"]
for e in s: c = e["competitions"][0]; print("PROP ev", e["id"], json.dumps(c["status"])[:260], [(x["homeAway"], x["team"]["abbreviation"], x["score"]) for x in c["competitors"]])
j = requests.get(U["an_nba"], headers=O, timeout=30).json(); g = j["games"][0]
print("PROP an", list(g), json.dumps({k: g.get(k) for k in ("id", "status", "start_time", "away_team_id", "home_team_id")})); m = g.get("markets") or {}
print("PROP anm", list(m), json.dumps(m)[:1800])
