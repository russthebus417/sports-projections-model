"""Collect past player prop prices into compact files, so the study can be rerun without refetching."""
import sys, time, datetime as dt
from concurrent.futures import ThreadPoolExecutor
import pandas as pd, requests
T = {"nba": {"pts": "27_points", "reb": "23_rebounds", "ast": "26_assists", "fg3m": "21_3fgm", "pra": "85_points_rebounds_assists"},
     "nfl": {"pass_yds": "9_passing_yards", "rush_yds": "12_rushing_yards", "rec": "15_receptions", "rec_yds": "16_receiving_yards", "pass_tds": "11_passing_tds"},
     "nhl": {"sog": "31_shots_on_goal", "hpts": "280_points", "hast": "279_assists"}}
S = requests.Session(); S.headers["User-Agent"] = "Mozilla/5.0"
def get(lg, stat, params):
    t = "core_bet_type_" + T[lg][stat]
    for k in range(4):
        try:
            r = S.get(f"https://api.actionnetwork.com/web/v2/scoreboard/{lg}/markets", params={"customPickTypes": t, **params}, timeout=40)
            if r.status_code == 200: j = r.json(); break
            if r.status_code in (400, 404): return [], r.status_code
        except Exception: pass
        time.sleep(2 * k + 1)
    else: return [], -1
    names = {int(p["id"]): (p["full_name"], p.get("team_id")) for p in j.get("players") or []}
    games = {int(g["id"]): g for g in j.get("games") or []}
    rows = {}
    for b, m in (j.get("markets") or {}).items():
        for o in m.get("event", {}).get(t, []):
            if o.get("is_live") or o.get("is_alt_market") or o.get("side") not in ("over", "under") or o.get("odds") is None: continue
            k = (int(o["event_id"]), int(o["player_id"]), int(b), float(o["value"]))
            rows.setdefault(k, {})[o["side"]] = o["odds"]
    out = []
    for (e, p, b, v), q in rows.items():
        g = games.get(e)
        if g and "over" in q and "under" in q:
            ab = {x["id"]: x["abbr"] for x in g.get("teams") or []}
            out.append((g["start_time"], g.get("season"), g.get("week"), g.get("status"), e, ab.get(g.get("away_team_id")), ab.get(g.get("home_team_id")), names.get(p, ("", None))[0], ab.get(names.get(p, ("", None))[1]), stat, b, v, q["over"], q["under"]))
    return out, 200
COL = ["start", "season", "week", "status", "event", "away", "home", "player", "team", "stat", "book", "line", "over", "under"]
def run(lg, jobs):
    with ThreadPoolExecutor(6) as ex: res = list(ex.map(lambda x: get(lg, *x), jobs))
    d = pd.DataFrame([r for x, _ in res for r in x], columns=COL).drop_duplicates()
    print("FETCH", lg, len(jobs), "failed", sum(c != 200 for _, c in res), "rows", len(d), d.groupby(["season", "book"]).size().unstack().to_dict("index"), flush=True)
    d.to_csv(f"research/data/props_{lg}.csv.gz", index=False)
days = lambda a, b: [(a + dt.timedelta(i)).strftime("%Y%m%d") for i in range((b - a).days + 1)]
if __name__ == "__main__":
    want = sys.argv[1:] or ["nba", "nfl"]
    if "nba" in want:
        D = days(dt.date(2024, 10, 22), dt.date(2025, 6, 22)) + days(dt.date(2025, 10, 21), dt.date(2026, 6, 21)) + days(dt.date(2026, 10, 20), dt.date(2026, 12, 24))
        run("nba", [(s, {"date": d}) for d in D for s in T["nba"]])
    if "nfl" in want:      # NFL 2026 weeks 16+ are a forward-only test and are not collected.
        W = [(y, w) for y in (2024, 2025, 2026) for w in range(1, 19) if not (y == 2026 and w > 15)]
        run("nfl", [(s, {"season": y, "week": w, "seasonType": "reg"}) for y, w in W for s in T["nfl"]])
    if "nhl" in want:
        D = days(dt.date(2024, 10, 8), dt.date(2025, 6, 10)) + days(dt.date(2025, 10, 7), dt.date(2026, 6, 14)) + days(dt.date(2026, 9, 29), dt.date(2026, 12, 22))
        run("nhl", [(s, {"date": d}) for d in D for s in T["nhl"]])
