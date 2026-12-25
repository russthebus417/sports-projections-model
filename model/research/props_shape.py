import json, props
for lg, s in (("nba", "pts"), ("nfl", "rec")):
    j = props.fetch(lg, s, {"date": "20261225"} if lg == "nba" else {})
    print("PROP", lg, {k: type(v).__name__ + str(len(v)) if hasattr(v, "__len__") else v for k, v in j.items()})
    print("PROP game", json.dumps(j["games"][0])[:1100]); print("PROP player", json.dumps(j["players"][:2])[:700])
    print("PROP teams", json.dumps(j.get("teams"))[:400])
    print("PROP starts", [(g.get("start_time"), g.get("status"), g.get("away_team_id"), g.get("home_team_id")) for g in j["games"]])
