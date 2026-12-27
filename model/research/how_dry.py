"""Run today's real games with the new breakdown and print it. Publishes nothing."""
import base64, json, os, subprocess, sys, tempfile, urllib.request, zlib
B = "https://raw.githubusercontent.com/russthebus417/sports-projections-model/model-data/"; T = tempfile.mkdtemp()
get = lambda f: json.loads(urllib.request.urlopen(B + f).read())
live = get("dashboard.json"); json.dump(live, open(T + "/prev.json", "w"))
print("PROP run", flush=True)
env = {**os.environ, "SPORTS_MODEL_PUSH": "0"}
r = subprocess.run([sys.executable, "automation_cycle.py", "--out", T + "/d.json", "--previous", T + "/prev.json"], capture_output=True, text=True, env=env)
for l in (r.stdout + r.stderr).splitlines():
    if any(k in l for k in ("breakdown", "skipped", "Traceback", "Error", "WARNING")): print("PROP log", l[:300])
d = json.load(open(T + "/d.json")); old = {g["sport"] + str(g["event_id"]): g for g in live["slate"]}
for m in ("college", "ufc", "soccer"):
    p = subprocess.run([sys.executable, m + ".py", "--dashboard", T + "/d.json", "--data-dir", T], capture_output=True, text=True, env=env)
    print("PROP ran", m, p.returncode, " / ".join(l for l in (p.stdout + p.stderr).splitlines() if any(k in l for k in ("WARN", "Error", "breakdown")))[:900], flush=True)
d = json.load(open(T + "/d.json"))
keep = {}
for g in d["slate"]:
    k = g["sport"] + str(g["event_id"]); h = g.get("how"); o = old.get(k)
    keep[k] = h
    if h and h.get("pieces"):
        s = sum(v for _, v in h["pieces"]); t = h.get("total") or {}; ot = dict(t.get("pieces") or {}).get("other", 0); z = g["proj"]
        print("PROP game", k, g["away"]["abbr"], g["home"]["abbr"], "sum", round(s, 2), "margin", z.get("margin_home"), "other", dict(h["pieces"]).get("other", 0), "| total", z.get("total"), "start", t.get("start"), "sum", round(t.get("start", 0) + sum(v for _, v in t.get("pieces", [])), 2), "other", ot, "| live", (o or {}).get("proj", {}).get("margin_home"), (o or {}).get("proj", {}).get("total"))
    elif g["sport"] in ("nfl", "nba", "nhl", "soccer", "ufc"): print("PROP none", k, g.get("status"))
s = base64.b64encode(zlib.compress(json.dumps(keep).encode(), 9)).decode()
for i in range(0, len(s), 1100): print("PROP z", s[i:i + 1100])
