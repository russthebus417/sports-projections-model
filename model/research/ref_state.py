import json
from datetime import date
import nba_refs as N, config
from research.factor_lab import say
s = {"season": 2026, "n": 0, "usual": 45.0, "refs": {}}
for y in range(2022, 2027):
    g = N.season_games(y, "2099-01-01"); say("season", y, len(g)); N.add(s, g)
s["usual"] = round(s["usual"], 2); s["refs"] = {k: [round(v[0], 1), v[1]] for k, v in sorted(s["refs"].items())}; open(N.STATE, "w").write(json.dumps(s))
t = json.dumps(s, separators=(",", ":"))
for i in range(0, len(t), 1000): say("STATE", f"{i//1000:03d}", "|" + t[i:i + 1000] + "|")
c = N.crews(date(2026, 12, 27)); L = N.load(date(2026, 12, 27)); say("this season games", L["n"] - s["n"], "usual", round(L["usual"], 1))
for k, w in c.items(): say(k, N.effect(L, w), "unknown", [x for x in w if N.norm_name(x) not in L["refs"]])
