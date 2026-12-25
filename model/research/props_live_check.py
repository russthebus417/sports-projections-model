import json, subprocess, sys
import pandas as pd
import props
for lg in ("nba", "nfl"):
    q = pd.read_csv(f"research/data/props_{lg}.csv.gz", usecols=["away", "home"]); a = sorted(set(q.home.dropna()) | set(q.away.dropna()))
    print("PROP", lg, len(a), a, "->", sorted({props.NORM[lg](props.ALIASES.get(x, x)) for x in a}))
subprocess.run("git fetch -q origin model-data && git show FETCH_HEAD:dashboard.json > /tmp/dash.json", shell=True, check=True)
import time; t = time.time(); props.main(["--dashboard", "/tmp/dash.json", "--out", "/tmp/props.json"]); print("PROP secs", round(time.time() - t))
s = open("/tmp/props.json").read(); print("PROP size", len(s))
for i in range(0, len(s), 900): print("PROPJ" + s[i:i + 900] + "|")
