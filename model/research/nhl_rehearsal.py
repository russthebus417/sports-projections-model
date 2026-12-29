import json, traceback
from datetime import datetime, timezone, timedelta
import ahead
say = lambda *a: print("PROP", *a, flush=True)
ahead.SPORTS = ("nhl",)
try:
    now = datetime.now(timezone.utc); d = ahead.build((now - timedelta(hours=30)).date(), now, {})
    for g in d["games"]:
        h = g.get("how") or {}; p = h.get("pieces") or []; t = h.get("total") or {}
        say(g["away"]["abbr"], "@", g["home"]["abbr"], "ours", g["proj"]["margin_home"], g["proj"]["total"], g["proj"]["home_win_prob"], [(m["consensus"] or {}).get("fair_prob_b") for m in g["markets"] if m["market"] == "moneyline"], "sum", round(sum(v for _, v in p), 3), {k: v for k, v in p if "missing" in k or k == "other"}, "tot", round((t.get("start") or 0) + sum(v for _, v in t.get("pieces", [])), 2), {k: v for k, v in t.get("pieces", []) if "missing" in k or k == "other"}, [(k, v.get("text")) for k, v in (h.get("notes") or {}).items() if "missing" in k], g.get("live_pilot", {}).get("factor"))
except Exception: say("ERROR", traceback.format_exc()[-1500:].replace("\n", " / "))
