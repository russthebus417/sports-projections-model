"""Shape, coverage and history of multi-book NBA player props."""
import json, collections
import requests
S = requests.Session(); S.headers["User-Agent"] = "Mozilla/5.0"
def mk(lg, types, date=None):
    p = {"customPickTypes": ",".join(types)}
    if date: p["date"] = date
    r = S.get(f"https://api.actionnetwork.com/web/v2/scoreboard/{lg}/markets", params=p, timeout=40)
    try: return r.status_code, r.json()
    except ValueError: return r.status_code, {}
P = "core_bet_type_27_points"
c, j = mk("nba", [P]); print("RULE", json.dumps(j["market_rules"])[:1500])
for b, m in j["markets"].items():
    o = m["event"][P]; print("BOOK", b, len(o), json.dumps(o[:2])[:900])
b = S.get("https://api.actionnetwork.com/web/v1/books", timeout=30).json().get("books", []); want = set(j["markets"]); print("NAMES", {x["id"]: x.get("display_name") for x in b if str(x["id"]) in want})
guess = {"nba": [f"core_bet_type_{n}_{s}" for n, s in ((23, "rebounds"), (26, "assists"), (21, "3fgm"), (24, "steals"), (25, "blocks"), (85, "points_rebounds_assists"), (86, "points_rebounds"), (87, "points_assists"), (88, "rebounds_assists"))],
         "nfl": [f"core_bet_type_{n}_{s}" for n, s in ((9, "passing_yards"), (12, "rushing_yards"), (15, "receptions"), (16, "receiving_yards"), (10, "pass_completions"), (11, "passing_tds"), (18, "rushing_attempts"), (62, "anytime_touchdown_scorer"))]}
for lg in guess:
    for t in guess[lg]:
        c, j = mk(lg, [t]); print("TYPE", lg, t, c, {b: len(m.get("event", {}).get(t, [])) for b, m in (j.get("markets") or {}).items()})
for d in ("20261223", "20261120", "20260315", "20251220", "20250315", "20241120", "20240315", "20231120", "20230315"):
    c, j = mk("nba", [P], d); m = j.get("markets") or {}
    print("HIST", d, c, len(j.get("games") or []), {b: len(x["event"].get(P, [])) for b, x in m.items()}, [json.dumps(x["event"][P][0])[:600] for x in list(m.values())[:1] if x["event"].get(P)])
