import json, subprocess, sys
import pandas as pd
import props
import config
for lg, st, ps in (("nba", "pts", [{"date": f"202612{d:02d}"} for d in range(14, 24)]), ("nfl", "rec", [{}])):
    names = {x.get("abbr") for q in ps for g in props.fetch(lg, st, q)["games"] for x in (g.get("home_team") or {}, g.get("away_team") or {})}
    print("PROP", lg, len(names), sorted(props.NORM[lg](props.ALIASES.get(x, x)) for x in names))
subprocess.run("git fetch -q origin model-data && git show FETCH_HEAD:dashboard.json > /tmp/dash.json", shell=True, check=True)
import time; t = time.time(); props.main(["--dashboard", "/tmp/dash.json", "--out", "/tmp/props.json"]); print("PROP secs", round(time.time() - t))
s = open("/tmp/props.json").read(); print("PROP size", len(s))
for i in range(0, len(s), 900): print("PROPJ" + s[i:i + 900] + "|")
