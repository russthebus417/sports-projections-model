import json, os, requests, pandas as pd, config
q = "research/data/props_nfl.csv.gz"
print("PROP nfl file", os.path.exists(q))
if os.path.exists(q):
    d = pd.read_csv(q); print("PROP", d.shape, list(d.columns), d.start.min(), d.start.max()); print("PROP", d.groupby([d.start.str[:7], "stat"]).size().unstack().to_dict("index")); print("PROP books", d.book.value_counts().to_dict(), d.head(2).to_dict("records"))
H = {"User-Agent": config.USER_AGENT, "Accept": "application/json"}
for t in ("31_shots_on_goal", "280_points", "279_assists"):
    for day in ("20261222", "20261220", "20261210", "20261115", "20260410", "20260115", "20251115", "20250315", "20241115", "20240315"):
        j = requests.get("https://api.actionnetwork.com/web/v2/scoreboard/nhl/markets", params={"customPickTypes": "core_bet_type_" + t, "date": day}, headers=H, timeout=30).json()
        print("PROP nhl", t, day, len(j.get("games") or []), {b: len((m.get("event") or {}).get("core_bet_type_" + t) or []) for b, m in (j.get("markets") or {}).items()})
