"""Run the live NFL model on this week's games and show the injury pieces."""
import json, traceback
from datetime import datetime, timezone, timedelta
import ahead
say = lambda *a: print("PROP", *a, flush=True)
ahead.SPORTS = ("nfl",)
try:
    now = datetime.now(timezone.utc); d = ahead.build((now - timedelta(hours=5)).date(), now, {})
    for g in d["games"]:
        h = g.get("how") or {}; p = h.get("pieces") or []; ln = [m["consensus"].get("line") for m in g["markets"] if m.get("consensus")]
        say(g["away"]["abbr"], "@", g["home"]["abbr"], "ours", g["proj"]["margin_home"], g["proj"]["total"], "line", ln, "sum", round(sum(v for _, v in p), 2), {k: v for k, v in p if "hurt" in k or k in ("other", "results_home")}, [(k, v.get("text")) for k, v in (h.get("notes") or {}).items() if "hurt" in k])
        t = (g.get("player_inputs") or {}).get("teams") or {}
        for a, v in t.items(): say("   ", a, [(x["player"], x["status"], x["component_points"]) for x in v["players"] if x["component_points"]][:6], v["players"][0]["source"] if v["players"] else "")
except Exception: say("ERROR", traceback.format_exc()[-1500:].replace("\n", " / "))
