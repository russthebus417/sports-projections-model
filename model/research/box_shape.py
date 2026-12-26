import json, props
from data import espn
ev = {"401873141": None, "401873142": None}
sums = {}
for e in ev:
    s = espn.summary("nfl", e); b = props.box_score("nfl", s); sums[frozenset(props.NORM["nfl"](t["team"]["abbreviation"]) for t in s["boxscore"]["players"])] = (e, b)
seen = {}
for stat in props.TYPES["nfl"]:
    j = props.fetch("nfl", stat, {}); teams = {}
    for g in j["games"]:
        two = [g["away_team"], g["home_team"]]
        k = frozenset(props.NORM["nfl"](props.ALIASES.get(x["abbr"], x["abbr"])) for x in two)
        if k in sums:
            for x in two: teams[x["id"]] = (k, props.NORM["nfl"](props.ALIASES.get(x["abbr"], x["abbr"])))
    for p in j["players"]:
        if p.get("team_id") in teams: seen[(p["full_name"], *teams[p["team_id"]])] = 1
for k, (e, b) in sums.items():
    mine = [(n, t) for n, kk, t in seen if kk == k]; hit = {n: props.find_player(b, n, t) for n, t in mine}
    print("PROP", e, sorted(k), "players", len(mine), "found", sum(v is not None for v in hit.values()), "not found", [n for n, v in hit.items() if v is None])
    print("PROP sample", json.dumps({n: b[v] for n, v in list(hit.items())[:8] if v}))
