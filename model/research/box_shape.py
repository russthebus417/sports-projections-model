import json
from datetime import datetime, timedelta, timezone
import props
from data import espn
off = json.load(open("research/offered.json")); now = datetime.now(timezone.utc)
T = {"nba:401909099": "2026-12-25T22:00:00Z", "nba:401909100": "2026-12-26T01:00:00Z", "nfl:401873143": "2026-12-26T01:15:00Z", "nba:401909101": "2026-12-26T03:30:00Z"}
saved = {"games": {k: {"start": T[k], "final": None, "players": {n: {"team": t, "close": {}} for n, t in v.items()}} for k, v in off.items()}}
r = props.update_results(saved, {"games": {}}, {}, now, espn.summary)
for k, g in r["games"].items(): print("PROP", k, json.dumps(g["final"]))
# every player with a prop line in the current NFL week, against a final box score of the same week
