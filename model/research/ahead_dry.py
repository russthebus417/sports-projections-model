"""Dry run: the coming-days forecasts on real games. Nothing is published."""
import json, subprocess, time
from pathlib import Path
import requests, ahead, college
B = "https://raw.githubusercontent.com/russthebus417/sports-projections-model/model-data/"; d = Path("research/data/ahead_dry"); d.mkdir(parents=True, exist_ok=True)
[f.unlink() for f in d.glob("*.json")]
for f in ("dashboard.json", "college.json", "college_ahead.json", "props.json", "college_availability_results.json"): (d / f).write_text(requests.get(B + f, timeout=60).text)
import os; os.environ["POSTED_PROPS"] = str((d / "props.json").resolve())
t = time.time(); ahead.main(["--dashboard", str(d / "dashboard.json"), "--out", str(d / "ahead.json")]); print("PROP pro seconds", round(time.time() - t))
before = (d / "dashboard.json").read_text(); t = time.time(); college.main(["--dashboard", str(d / "dashboard.json"), "--data-dir", str(d)]); print("PROP college seconds", round(time.time() - t))
for f in ("ahead.json", "college_preview.json"):
    s = (d / f).read_text(); x = json.loads(s); print("PROP", f, len(s) // 1000, "KB", len(x["games"]), "games")
    for g in x["games"]:
        p = g["proj"]; c = {m["market"]: m["consensus"].get("line") for m in g["markets"]}; rest = {k: v.get("rest_days", v) if isinstance(v, dict) else v for k, v in ((g.get("nba_inputs") or {}).get("rest") or {}).items()}
        print("PROP", g["sport"], g["start_utc"][:16], g["away"]["abbr"], "@", g["home"]["abbr"], "margin", p.get("margin_home"), "total", p.get("total"), "| line", c.get("spread"), c.get("total"), "|", g["data_quality_badge"], "how" if g.get("how") else "NO HOW", rest)
