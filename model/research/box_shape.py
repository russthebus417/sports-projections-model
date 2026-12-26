import json
from data import espn
for sp, e in (("nba", "401909099"), ("nfl", "401873142")):
    s = espn.summary(sp, e); b = s["boxscore"]
    print("PROP", sp, list(s), json.dumps(s["header"]["competitions"][0]["status"])[:300])
    for t in b["players"]:
        print("PROP team", t["team"]["abbreviation"], len(t["statistics"]))
        for g in t["statistics"]:
            print("PROP  group", g.get("name"), g.get("labels"), g.get("keys"), len(g["athletes"]))
            for a in g["athletes"][:2] + [x for x in g["athletes"] if x.get("didNotPlay")][:2] + [x for x in g["athletes"] if not x.get("stats")][:2]:
                print("PROP   ", json.dumps({**a, "athlete": a["athlete"].get("displayName")})[:330])
