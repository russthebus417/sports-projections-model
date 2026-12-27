"""Why are today's college basketball games not shown?"""
from datetime import date
import college as C
from models import college_rating as R
day = date(2026, 12, 27)
r = R.CollegeRating("ncaab", R.tidy("ncaab", R.read("ncaab", R.season_for("ncaab", day))), day.isoformat(), None, None)
for g in C.scoreboard("ncaab", day):
    print("PROP", g["start"], g["status"], [(g[s]["name"], g[s]["id"], r.games.get(g[s]["id"])) for s in ("away", "home")], g["note"])
import data.espn as E
from data import http
for grp in (50, 100, None):
    j = http.get(f"{E.SITE}/{C.SPORTS['ncaab']['path']}/scoreboard", params={"dates": "20261227", "limit": 500, **({"groups": grp} if grp else {})})
    print("PROP groups", grp, len(j.get("events") or []))
