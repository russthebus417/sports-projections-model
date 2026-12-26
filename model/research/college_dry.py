"""Runs the real college step on live feeds without publishing."""
import json, pathlib, urllib.request, college, college_outs, time
D=pathlib.Path("/tmp/dry");D.mkdir(exist_ok=True)
(D/"dashboard.json").write_bytes(urllib.request.urlopen("https://raw.githubusercontent.com/russthebus417/sports-projections-model/model-data/dashboard.json").read())
t=time.time();college.main(["--dashboard",str(D/"dashboard.json"),"--data-dir",str(D)]);print("PROP secs",round(time.time()-t))
s=json.loads((D/"college.json").read_text())
for k,v in (s.get("news") or {}).items(): print("PROP",k,len(v["rows"]),{x:sum(r["kind"]==x for r in v["rows"]) for x in("out","portal","absent","maybe","in")},len({r["team"] for r in v["rows"]}))
for c in s["ncaaf"]["cards"]:
    print("PROP",c["away"]["abbr"],c["home"]["abbr"],c["proj"]["margin_home"],c["proj"]["total"],"line",c["markets"][1]["consensus"]["line"],c["markets"][2]["consensus"]["line"],c["drivers"][2:])
    print("PROP  ",[(x["team"],x["player"],x["position"],x["status"],x["detail"],x.get("starting_qb")) for x in c["injury_report"] or []])
t=time.time();college.main(["--dashboard",str(D/"dashboard.json"),"--data-dir",str(D)]);print("PROP again secs",round(time.time()-t))
