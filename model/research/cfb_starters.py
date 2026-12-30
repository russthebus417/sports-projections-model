"""Do passing props name college football's starting quarterback? Compares every game's props with who threw first and most (saved box scores)."""
import io, time, json, re
import datetime as dt
from concurrent.futures import ThreadPoolExecutor
import pandas as pd, requests
from research.factor_lab import say, D
S = requests.Session(); S.headers["User-Agent"] = "Mozilla/5.0"
def get(params, t="core_bet_type_9_passing_yards"):
    for k in range(4):
        try:
            r = S.get("https://api.actionnetwork.com/web/v2/scoreboard/ncaaf/markets", params={"customPickTypes": t, "division": "FBS", **params}, timeout=40)
            if r.status_code == 200: return r.json()
            if r.status_code in (400, 404): return {"bad": r.status_code}
        except Exception: pass
        time.sleep(2 * k + 1)
    return {"bad": -1}
def rows(j):
    names = {int(p["id"]): (p["full_name"], p.get("team_id")) for p in j.get("players") or []}; games = {int(g["id"]): g for g in j.get("games") or []}; out = set()
    for b, m in (j.get("markets") or {}).items():
        for o in m.get("event", {}).get("core_bet_type_9_passing_yards", []):
            if o.get("is_live") or o.get("odds") is None or o.get("is_alt_market"): continue
            g = games.get(int(o["event_id"])); n = names.get(int(o["player_id"]))
            if g and n:
                tm = next((x for x in g.get("teams") or [] if x["id"] == n[1]), {}); out.add((g["start_time"], g.get("season"), g.get("week"), int(o["event_id"]), str(tm.get("full_name")), str(tm.get("abbr")), n[0], int(b), float(o["value"])))
    return out, len(games)
if __name__ == "__main__":
    for y in (2024, 2025, 2026):
        for w in (3, 11):
            for st in ("reg",):
                j = get({"season": y, "week": w, "seasonType": st}); r, n = rows(j) if "bad" not in j else ([], 0); say(y, w, "games", n, "bad", j.get("bad"), "rows", len(r), "games with props", len({x[3] for x in r}), "books", sorted({x[7] for x in r}), sorted(r, key=str)[:2])
    for d in ("20261230", "20261231", "20270101"):
        j = get({"date": d}); r, n = rows(j) if "bad" not in j else ([], 0); say(d, "games", n, "rows", len(r), sorted({(x[5], x[6], x[8]) for x in r})[:24])
    al = []
    W = [(y, w) for y in (2024, 2025, 2026) for w in range(1, 17)]
    with ThreadPoolExecutor(6) as ex:
        for j in ex.map(lambda q: get({"season": q[0], "week": q[1], "seasonType": "reg"}), W):
            if "bad" not in j: al += list(rows(j)[0])
    d = pd.DataFrame(al, columns=["start", "season", "week", "event", "team", "abbr", "player", "book", "line"]); say("all rows", len(d), d.groupby("season").event.nunique().to_dict())
    if len(d):
        import college_player_context as P
        d["day"] = pd.to_datetime(d.start, utc=True).dt.tz_convert("America/New_York").dt.strftime("%Y-%m-%d"); nm = lambda s: P.name_key(s); H = []; Mx = {}
        for y in sorted(d.season.unique()):
            p = pd.read_csv(f"https://github.com/sportsdataverse/sportsdataverse-data/releases/download/espn_cfb_player_box/player_box_{int(y)}.csv", low_memory=False); g = pd.read_csv(f"https://github.com/sportsdataverse/sportsdataverse-data/releases/download/espn_cfb_schedules/cfb_schedule_{int(y)}.csv", low_memory=False)
            when = dict(zip(g.game_id, pd.to_datetime(g.game_date, utc=True, format="ISO8601").dt.tz_convert("America/New_York").dt.strftime("%Y-%m-%d"))); x = P.clean_box(p); x["day"] = x.gid.astype(int).map(when); x = x[x.att > 0]
            who = {}
            for (day, gid, t), q in x.groupby(["day", "gid", "team"]):
                q = q.sort_values("att", ascending=False)
                for n in q.name: who.setdefault((day, nm(n)), []).append((gid, t))
                Mx[(gid, t)] = (nm(q.name.iloc[0]), q.att.iloc[0] / q.att.sum())
            for (day, ev, ab), q in d[d.season == y].groupby(["day", "event", "abbr"]):
                men = q.groupby("player").agg(b=("book", "nunique"), l=("line", "median")).sort_values(["b", "l"], ascending=False); top = men.index[0]; hit = who.get((day, nm(top)), []); H.append((y, day, ev, ab, top, len(men), int(men.b.iloc[0]), hit[0][0] if len(hit) == 1 else None, hit[0][1] if len(hit) == 1 else None, float(Mx[hit[0]][0] == nm(top)) if len(hit) == 1 else 0. if not hit else None))
        h = pd.DataFrame(H, columns=["season", "day", "event", "abbr", "qb", "n", "books", "gid", "team", "main"]); say("team-games", len(h), "one QB listed", int((h.n == 1).sum())); say("props QB was the main passer by season", h.groupby("season").main.agg(["mean", "size"]).round(3).to_dict("index"), "threw at all", round(h.gid.notna().mean(), 3))
        say("by books", h.groupby("books").main.agg(["mean", "size"]).round(3).to_dict("index")); h.to_csv(D / "cfb_props_qb.csv", index=False)
        for i, c in enumerate(range(0, len(h), 60)): print("CSV", ";".join(f"{r.gid},{r.team},{nm(r.qb)}" for r in h.iloc[c:c + 60].itertuples() if r.gid), flush=True)
