"""Run today's real games with the new breakdown and print it. Publishes nothing."""
import base64, json, os, subprocess, sys, tempfile, urllib.request, zlib
B = "https://raw.githubusercontent.com/russthebus417/sports-projections-model/model-data/"; T = tempfile.mkdtemp()
get = lambda f: json.loads(urllib.request.urlopen(B + f).read())
live = get("dashboard.json"); json.dump(live, open(T + "/prev.json", "w"))
props = get("props.json"); PP = os.path.join(os.environ.get("RUNNER_TEMP", T), "previous-props.json"); json.dump(props, open(PP, "w"))
os.environ["POSTED_PROPS"] = PP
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
from datetime import date, timedelta
os.makedirs(T + "/next", exist_ok=True); stub = {**d, "slate": [], "recent": [], "meta": {**d["meta"], "date": (date.fromisoformat(d["meta"]["date"]) + timedelta(days=1)).isoformat()}}; json.dump(stub, open(T + "/next/d.json", "w"))
p = subprocess.run([sys.executable, "college.py", "--dashboard", T + "/next/d.json", "--data-dir", T + "/next"], capture_output=True, text=True, env=env); print("PROP tomorrow", p.returncode, (p.stdout + p.stderr)[-500:].replace("\n", " / "))
college = json.load(open(T + "/next/d.json"))["slate"]; print("PROP college", len(college)); d["slate"] += college
keep = {}
for g in d["slate"]:
    k = g["sport"] + str(g["event_id"]); h = g.get("how"); o = old.get(k)
    keep[k] = h
    if h and h.get("pieces"):
        s = sum(v for _, v in h["pieces"]); t = h.get("total") or {}; ot = dict(t.get("pieces") or {}).get("other", 0); z = g["proj"]
        print("PROP game", k, g["away"]["abbr"], g["home"]["abbr"], "sum", round(s, 2), "margin", z.get("margin_home"), "other", dict(h["pieces"]).get("other", 0), "| total", z.get("total"), "start", t.get("start"), "sum", round(t.get("start", 0) + sum(v for _, v in t.get("pieces", [])), 2), "other", ot, "| live", (o or {}).get("proj", {}).get("margin_home"), (o or {}).get("proj", {}).get("total"))
    elif g["sport"] in ("nfl", "nba", "nhl", "soccer", "ufc"): print("PROP none", k, g.get("status"))
slim = [{k: v for k, v in g.items() if k in ("sport", "event_id", "away", "home", "start_utc", "status", "result", "proj", "how", "ufc", "soccer", "neutral", "markets", "matchup")} for g in d["slate"]]
for g in slim:
    for m in g.get("markets") or []: m.pop("books", None)
s = base64.b64encode(zlib.compress(json.dumps(slim).encode(), 9)).decode()
for i in range(0, len(s), 1100): print("PROP z", s[i:i + 1100])
