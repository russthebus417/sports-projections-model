import json, subprocess, time, re
from datetime import datetime, timezone
import props, team_stats
subprocess.run("git fetch -q origin model-data && git show FETCH_HEAD:dashboard.json > /tmp/dash.json", shell=True, check=True)
d = json.load(open("/tmp/dash.json")); print("PROP dash", d["meta"]["date"], len(d["slate"]))
if not any(g["sport"] == "nhl" for g in d["slate"]):
    from zoneinfo import ZoneInfo
    for u in d["upcoming"]:
        t = datetime.strptime(u["start_time_et"].replace(" ET", "") + " 2026", "%a %b %d %I:%M %p %Y").replace(tzinfo=ZoneInfo("America/New_York")); a, h = u["matchup"].split(" @ ")
        d["slate"].append({**u, "start_utc": t.astimezone(timezone.utc).isoformat(), "away": {"abbr": a, "name": a}, "home": {"abbr": h, "name": h}, "result": None, "proj": {}, "markets": []})
    json.dump(d, open("/tmp/dash.json", "w"))
t = time.time(); props.main(["--dashboard", "/tmp/dash.json", "--out", "/tmp/props.json", "--results", "/tmp/res.json"]); print("PROP secs", round(time.time() - t))
team_stats.main(["--out", "/tmp/teams.json"])
p = json.load(open("/tmp/props.json"))
for sp in ("nba", "nfl", "nhl"):
    rows = [r for k, g in p["games"].items() if k.startswith(sp) for r in g.values()]
    print("PROP", sp, "games", sum(k.startswith(sp) for k in p["games"]), "players", len(rows), "with last ten", sum(any(m.get("l10") for m in r["stats"].values()) for r in rows))
print("PROP top", json.dumps(p["top"])[:3000])
for name in ("props", "teams", "dash"):
    s = open(f"/tmp/{name}.json").read(); s = json.dumps(json.loads(s), separators=(",", ":")); print("PROP size", name, len(s))
    for i in range(0, len(s), 4000): print("BLOB", name, s[i:i + 4000].encode().hex())
