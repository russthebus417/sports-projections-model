import json, subprocess, time
import numpy as np, pandas as pd
import props
from research import skill_props_study as R
from models import skill_props as K
subprocess.run("git fetch -q origin model-data && git show FETCH_HEAD:dashboard.json > /tmp/dash.json", shell=True, check=True)
t = time.time(); props.main(["--dashboard", "/tmp/dash.json", "--out", "/tmp/props.json", "--results", "/tmp/res.json"]); print("PROP secs", round(time.time() - t))
p = json.load(open("/tmp/props.json"))
for sp in ("nba", "nfl", "nhl"):
    rows = [(n, r) for k, g in p["games"].items() if k.startswith(sp) for n, r in g.items()]; print("PROP", sp, "players", len(rows), "projected", sum(any("proj" in m for m in r["stats"].values()) for _, r in rows), "no projection", [n for n, r in rows if not any("proj" in m for m in r["stats"].values())][:14])
    for s in props.TYPES[sp]:
        v = [(m["proj"], m["line"]) for _, r in rows for q, m in r["stats"].items() if q == s and "proj" in m]
        if v: a = np.array(v); print("PROP   ", s, len(v), "mean proj", round(a[:, 0].mean(), 2), "mean line", round(a[:, 1].mean(), 2), "corr", round(np.corrcoef(a.T)[0, 1], 3))
for k, v in p["top"].items(): print("PROP top", k, [(x["player"], x["side"], x["line"], x["stat"], x["price"], x["book"], x["proj"], x["market"], x["ours"], x["gap"]) for x in v])
for k, g in p["games"].items():
    if k.startswith("nfl"): print("PROP", k, {n: (r.get("sit"), {s: (m["line"], m.get("proj")) for s, m in r["stats"].items()}) for n, r in list(g.items())[:9]})
