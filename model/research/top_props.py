import json, requests, config
from data import espn, http
for sp, ev in (("nba", "401910187"), ("nfl", "401873145"), ("nhl", "401892994")):
    s = espn.summary(sp, ev)
    for a in s.get("againstTheSpread") or []: print("PROP ats", sp, a["team"]["abbreviation"], json.dumps(a.get("records"))[:900])
    for a in (s.get("lastFiveGames") or [])[:1]: print("PROP last5", sp, a["team"]["abbreviation"], [{k: e.get(k) for k in ("gameDate", "gameResult", "score", "atVs", "homeTeamScore", "awayTeamScore")} for e in a["events"]][:5])
    print("PROP goalies", json.dumps(s.get("goalies"))[:300])
s = espn.summary("nhl", "401892811")
for t in s["boxscore"]["players"][:1]:
    for g in t["statistics"]: print("PROP nhlbox", g.get("name"), g.get("labels"), json.dumps({**g["athletes"][0], "athlete": g["athletes"][0]["athlete"]["displayName"]})[:400])
for u in ("https://api.nhle.com/stats/rest/en/skater/summary?isAggregate=false&isGame=true&start=0&limit=5&sort=%5B%7B%22property%22:%22gameDate%22,%22direction%22:%22DESC%22%7D%5D&cayenneExp=gameDate%3E=%222026-12-20%22%20and%20gameTypeId=2",):
    try: r = requests.get(u, headers={"User-Agent": config.USER_AGENT}, timeout=40); print("PROP nhlapi", r.status_code, r.text[:900])
    except Exception as x: print("PROP nhlapi", repr(x)[:200])
import collections
j = requests.get("https://api.actionnetwork.com/web/v2/scoreboard/nhl/markets", params={"customPickTypes": "core_bet_type_31_shots_on_goal", "date": "20261226"}, headers={"User-Agent": config.USER_AGENT}, timeout=30).json()
print("PROP teams", sorted({x["abbr"] for g in j["games"] for x in (g["home_team"], g["away_team"])}), json.dumps(list(j["markets"].values())[0]["event"]["core_bet_type_31_shots_on_goal"][:2])[:700])
