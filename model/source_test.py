"""A private side-by-side test of two free data sources against what the site uses now. Nothing here feeds the model or the site.

SharpAPI (DraftKings and FanDuel odds and props) and Playbook API (injuries, betting splits) are read, compared and thrown away. Only counts are kept: this
repository, its logs and its branches are public, and neither service allows passing its raw data on. Never print a row, a price or an error body here.

    python source_test.py --data-dir <model-data> --out source_test.json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

LAST_DAY = "2027-01-08"      # the test ends by itself
SHARP, PLAY = "https://api.sharpapi.io/api/v1", "https://api.playbook-api.com/v1"
LEAGUES = {"nba": "NBA", "nhl": "NHL", "nfl": "NFL", "ncaaf": "CFB", "ncaab": None}      # our name (and SharpAPI's): Playbook's
MAX_PAGES = 45               # 200 rows each, for one league's props
GAP = 5.5                    # seconds between calls: the free plan allows 12 a minute
SPLIT_COST, UNITS_LEFT = 5, 150      # stop using Playbook below this many units, if it says how many are left
STATS = {"player_points": "pts", "player_rebounds": "reb", "player_assists": "ast", "player_threes": "fg3m", "player_three_pointers": "fg3m", "player_threes_made": "fg3m", "player_three_pointers_made": "fg3m",
         "player_points_rebounds_assists": "pra", "player_shots_on_goal": "sog"}
HOCKEY = {"player_points": "hpts", "player_assists": "hast"}      # same words, different stats
OURS = {"nba": ("pts", "reb", "ast", "fg3m", "pra"), "nhl": ("sog", "hpts", "hast")}
BOOKS = {"draftkings": "DraftKings", "fanduel": "FanDuel"}
LINES = {"moneyline": "moneyline", "point_spread": "spread", "puck_line": "spread", "total_points": "total", "total_goals": "total"}
dec = lambda a: 1 + (a / 100 if a > 0 else 100 / -a)
number = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)


def plain(s) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"\b(jr|sr|ii|iii|iv)\b", "", re.sub(r"[^a-z0-9 ]", "", s.replace("-", " "))).strip()


def when(s):
    try: t = datetime.fromisoformat(str(s).replace("Z", "+00:00")); return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except ValueError: return None


class Source:
    """One service: spaced-out calls, and a plain word for what went wrong. Never the key, the address or the reply."""
    def __init__(self, base, key, gap=0., get=requests.get, sleep=time.sleep):
        self.base, self.key, self.gap, self.http, self.sleep, self.calls, self.trouble, self.last = base, key, gap, get, sleep, 0, {}, None

    def get(self, path, **params):
        for attempt in range(2):
            if self.calls and self.gap: self.sleep(self.gap)
            self.calls += 1
            try: r = self.http(self.base + path, params=params, headers={"X-API-Key": self.key, "Accept": "application/json"}, timeout=30); code = r.status_code
            except requests.RequestException: r, code = None, "no answer"
            self.last = code
            if code == 200:
                try: return r.json()
                except ValueError: code = "not JSON"
            self.trouble[str(code)] = self.trouble.get(str(code), 0) + 1
            if code != 429 and code != "no answer": return None
            self.sleep(61 if code == 429 else 3)
        return None


def rows(api: Source, pages: int, **params):
    """Every row, following the cursor. Also says whether we ran out of pages first."""
    out, cursor = [], None
    for _ in range(pages):
        j = api.get("/odds", limit=200, **params, **({"cursor": cursor} if cursor else {}))
        if j is None: return out, None
        out += j.get("data") or []; page = j.get("pagination") or {}; cursor = page.get("next_cursor")
        if not page.get("has_more") or not cursor: return out, True
    return out, False


def alike(team: dict, theirs: str) -> int:
    a, b = plain(team.get("name")), plain(theirs)
    if not a or not b: return 0
    if a == b: return 3
    short = plain(team.get("short"))
    if short and (b.startswith(short + " ") or b == short): return 2
    return 1 if a.split()[-1] in b.split() else 0


def pair_games(cards: list[dict], found: list[dict]) -> dict:
    """{their event id: our game key}: both teams alike and within 90 minutes, and only one such game."""
    events = {}
    for r in found:
        if r.get("event_id") and r.get("home_team"): events.setdefault(r["event_id"], (r["home_team"], r.get("away_team"), when(r.get("event_start_time"))))
    out = {}
    for eid, (home, away, start) in events.items():
        fits = []
        for c in cards:
            s = when(c["start_utc"]); h, a = alike(c["home"], home), alike(c["away"], away)
            if start and s and abs(start - s) <= timedelta(minutes=90) and h and a: fits.append((h + a, f"{c['sport']}:{c['event_id']}"))
        fits.sort(reverse=True)
        if fits and (len(fits) == 1 or fits[0][0] > fits[1][0]): out[eid] = fits[0][1]
    return out


def their_lines(found, games) -> dict:
    """{game: {market: {book: {side: (line, price)}}}} for main lines, sides as home/away or over/under."""
    out = {}
    for r in found:
        g, m, b = games.get(r.get("event_id")), LINES.get(r.get("market_type")), BOOKS.get(r.get("sportsbook")); side = r.get("selection_type")
        if not g or not m or not b or r.get("is_live") or r.get("is_main_line") is False or not number(r.get("odds_american")): continue
        if side not in ("home", "away", "over", "under"):
            side = "home" if plain(r.get("selection")) == plain(r.get("home_team")) else "away" if plain(r.get("selection")) == plain(r.get("away_team")) else None
        if side: out.setdefault(g, {}).setdefault(m, {}).setdefault(b, {})[side] = (r.get("line"), r["odds_american"])
    return out


def compare_lines(cards, theirs) -> dict:
    c = {"games": 0, "matched": 0}
    add = lambda k, n=1: c.__setitem__(k, round(c.get(k, 0) + n, 3))
    for card in cards:
        g = f"{card['sport']}:{card['event_id']}"; have = theirs.get(g)
        add("games"); add("matched", bool(have))
        for m in card.get("markets") or []:
            k = m.get("market"); mine = {b["book"]: b for b in m.get("books") or [] if b.get("book") in BOOKS.values() and not b.get("stale")}
            if k not in ("moneyline", "spread", "total") or not m.get("books"): continue
            up, down = ("over", "under") if k == "total" else ("away", "home")
            add(f"{k}_ours"); got = (have or {}).get(k) or {}; add(f"{k}_theirs", bool(got))
            for b in mine:
                if b not in got or up not in got[b] or down not in got[b]: continue
                add(f"{k}_same_book"); a, h = mine[b]["a"], mine[b]["b"]; same = k == "moneyline" or got[b][up][0] == a.get("line")
                add(f"{k}_same_line", same)
                if same: add(f"{k}_price_close", all(number(x.get("price")) and abs(1 / dec(x["price"]) - 1 / dec(got[b][s][1])) <= .01 for x, s in ((a, up), (h, down))))
            line = (m.get("consensus") or {}).get("line"); two = [v[up if k == "total" else "home"][0] for v in got.values() if (up if k == "total" else "home") in v and number(v[up if k == "total" else "home"][0])]
            if k != "moneyline" and number(line) and two:      # our spread consensus is the home side's or the away side's; compare by size
                gap = abs(abs(line) - abs(sum(two) / len(two))); add(f"{k}_avg_n"); add(f"{k}_avg_gap", gap); add(f"{k}_avg_off_1", gap >= 1)
    return c


def their_props(found, games) -> dict:
    """{game: {player: {stat: {book: {line: {side: price}}}}}}"""
    out = {}
    for r in found:
        g, s, b, side = games.get(r.get("event_id")), (HOCKEY if r.get("league") == "nhl" else {}).get(r.get("market_type")) or STATS.get(r.get("market_type")), BOOKS.get(r.get("sportsbook")), r.get("selection_type")
        if g and s and b and side in ("over", "under") and number(r.get("line")) and number(r.get("odds_american")) and not r.get("is_live"):
            out.setdefault(g, {}).setdefault(plain(r.get("player_name")), {}).setdefault(s, {}).setdefault(b, {}).setdefault(float(r["line"]), {})[side] = r["odds_american"]
    return out


def even(lines: dict):
    """A book's main line: the most evenly priced one with both sides, as props.py picks it."""
    best = None
    for ln, q in lines.items():
        if len(q) < 2: continue
        a, b = 1 / dec(q["over"]), 1 / dec(q["under"])
        if 1 <= a + b <= 1.15 and (best is None or abs(a / (a + b) - .5) < best[0]): best = (abs(a / (a + b) - .5), ln, q["over"], q["under"])
    return best and best[1:]


def nba_plays(players: dict, need: int) -> list[tuple]:
    """top_props() in props.py with a different number of books, so we can see what two books would leave us with. The live rule isn't touched."""
    from models.nba_props import over_chance
    from price_watch import logit_mean
    best = []
    for name, r in players.items():
        if "minutes" not in r or r.get("sit", 0) >= .25: continue
        found = []
        for stat, m in r["stats"].items():
            if stat not in OURS["nba"] or "proj" not in m or len(m.get("l10") or []) < 10: continue
            at = [b for b in m["books"] if b["line"] == m["line"]]
            if len(at) < need or len(at) < len(m["books"]): continue
            ours, again = over_chance(stat, m.get("own", m["proj"]), m["line"]), over_chance(stat, m["proj"], m["line"])
            for side, up in (("over", True), ("under", False)):
                chance = lambda p: p if up else 1 - p
                b = max(at, key=lambda q: dec(q[side])); rest = logit_mean([(1 / dec(q["over"])) / (1 / dec(q["over"]) + 1 / dec(q["under"])) for q in at if q is not b]); gap, o = chance(ours) - chance(m["p_over"]), dec(b[side])
                if gap > .03 and chance(again) >= chance(m["p_over"]) and 1.6 <= o <= 2.6 and chance(rest) * o - 1 > -.01: found.append((gap, name, stat, side))
        if found: best.append(max(found))
    return [x[1:] for x in sorted(best, reverse=True)[:3]]


def swap(players: dict, quotes) -> dict:
    """Our players and projections with other prices. quotes(name, stat) -> [(book, line, over, under)]"""
    from props import market
    out = {}
    for name, r in players.items():
        stats = {}
        for s, m in r["stats"].items():
            q = quotes(name, s, m)
            if q: stats[s] = {**m, **market(q)}
        if stats: out[name] = {**r, "stats": stats}
    return out


def compare_props(sport, ours: dict, theirs: dict) -> dict:
    c = {}
    add = lambda k, n=1: c.__setitem__(k, c.get(k, 0) + n)
    for g, players in ours.items():
        if not g.startswith(sport + ":"): continue
        got = theirs.get(g) or {}; add("games"); add("games_theirs", bool(got))
        for name, r in players.items():
            for s, m in r["stats"].items():
                if s not in OURS.get(sport, ()): continue
                mine = {b["book"]: b for b in m["books"] if b["book"] in BOOKS.values()}; them = {b: e for b, x in ((got.get(plain(name)) or {}).get(s) or {}).items() if (e := even(x))}
                add(f"{s}_ours"); add(f"{s}_ours_two", bool(mine)); add(f"{s}_theirs", bool(them)); add(f"{s}_theirs_both", len(them) == 2)
                for b in mine:
                    if b in them: add(f"{s}_same_book"); same = mine[b]["line"] == them[b][0]; add(f"{s}_same_line", same); add(f"{s}_price_close", same and all(abs(1 / dec(mine[b][k]) - 1 / dec(them[b][i])) <= .01 for k, i in (("over", 1), ("under", 2))))
        if sport == "nba":
            now = set(nba_plays(players, 3)); mine2 = set(nba_plays(swap(players, lambda n, s, m: [(b["book"], b["line"], b["over"], b["under"]) for b in m["books"] if b["book"] in BOOKS.values()]), 2))
            them2 = set(nba_plays(swap(players, lambda n, s, m: [(b, *e) for b, x in ((got.get(plain(n)) or {}).get(s) or {}).items() if (e := even(x))]), 2))
            add("plays_now", len(now)); add("plays_two_books", len(mine2)); add("plays_two_books_kept", len(now & mine2)); add("plays_theirs", len(them2)); add("plays_theirs_kept", len(now & them2))
    return c


def compare_injuries(cards, reply) -> dict:
    """Players we list as out, and whether they do too. Teams playing on our slate only."""
    word = lambda s: "out" if re.search(r"\bout\b|injured reserve|\bir\b|suspen|ltir", s := str(s or "").lower()) else "maybe" if s else ""
    theirs, teams = {}, set()
    for t in (reply or {}).get("data") or []:
        for p in t.get("players") or []: theirs[plain(p.get("name") or p.get("player"))] = word(p.get("gameDesignation") or p.get("status"))
    mine = {plain(p.get("player")): word(p.get("status")) for c in cards for p in c.get("injury_report") or []}
    out = {k for k, v in mine.items() if v == "out"}
    return {"our_out": len(out), "their_out_too": sum(theirs.get(k) == "out" for k in out), "they_list_as_maybe": sum(theirs.get(k) == "maybe" for k in out), "they_miss": sum(k not in theirs for k in out),
            "our_maybe": sum(v == "maybe" for v in mine.values()), "their_maybe_listed": sum(k in theirs for k, v in mine.items() if v == "maybe"), "they_have_in_all": len(theirs)}


def run(dash, props, state, now, sharp: Source | None, play: Source | None) -> dict:
    cards = [c for c in dash.get("slate") or [] if c.get("sport") in LEAGUES and not c.get("result") and (s := when(c.get("start_utc"))) and now < s < now + timedelta(hours=36)]
    look = {"at": now.isoformat(timespec="minutes"), "ours_from": dash.get("generated_at"), "sharp": {}, "playbook": {}}
    for sport in LEAGUES:
        mine = [c for c in cards if c["sport"] == sport]
        if not mine: continue
        if sharp:
            found, done = rows(sharp, 15, league=sport, market="moneyline,point_spread,total_points,puck_line,total_goals", is_main_line="true", is_live="false")
            games = pair_games(mine, found); part = {"rows": len(found), "complete": done, "lines": compare_lines(mine, their_lines(found, games))}
            if sport in OURS:
                got, done = rows(sharp, MAX_PAGES, league=sport, market="props", is_live="false", date_range="today")
                part["props"] = {"rows": len(got), "complete": done, "kinds": sorted({str(r.get("market_type")) for r in got})[:60], **compare_props(sport, {k: v for k, v in (props.get("games") or {}).items()}, their_props(got, {**games, **pair_games(mine, got)}))}
            look["sharp"][sport] = part
        if play and LEAGUES[sport] and state.get("playbook_left", 500) > UNITS_LEFT:
            j = play.get("/injuries", league=LEAGUES[sport])
            look["playbook"][sport] = {"answer": play.last, "injuries": compare_injuries(mine, j) if j else None}
            state["playbook_left"] = state.get("playbook_left", 500) - 1
    day = now.date().isoformat()      # splits cost five units, so one league a day
    turn = [s for s in look["playbook"]]
    if play and turn and state.get("splits_day") != day and state.get("playbook_left", 500) > UNITS_LEFT:
        sport = turn[now.toordinal() % len(turn)]; j = play.get("/splits", league=LEAGUES[sport]); data = (j or {}).get("data") or []
        full = sum(bool(((g.get("splits") or {}).get("spread") or (g.get("splits") or {}).get("moneyline"))) for g in data)
        look["splits"] = {"sport": sport, "answer": play.last, "games_ours": sum(c["sport"] == sport for c in cards), "games_theirs": len(data), "with_percentages": full}
        state["splits_day"], state["playbook_left"] = day, state.get("playbook_left", 500) - SPLIT_COST
    for name, api in (("sharp", sharp), ("playbook", play)):
        look[f"{name}_calls"], look[f"{name}_trouble"] = (api.calls, api.trouble) if api else (0, "no key yet")
    state.setdefault("looks", []).append(look); state["looks"] = state["looks"][-80:]; return state


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(); ap.add_argument("--data-dir", type=Path, required=True); ap.add_argument("--out", type=Path, required=True); a = ap.parse_args(argv); now = datetime.now(timezone.utc)
    if now.date().isoformat() > LAST_DAY: print("The test is over."); return
    key = lambda n: (os.environ.get(n) or "").strip()
    sharp = Source(SHARP, key("SHARPAPI_KEY"), GAP) if key("SHARPAPI_KEY") else None; play = Source(PLAY, key("PLAYBOOK_API_KEY"), 1) if key("PLAYBOOK_API_KEY") else None
    if not sharp and not play: print("No keys yet, so nothing was tested."); return
    read = lambda p: json.loads(p.read_text()) if p.exists() else {}
    state = run(read(a.data_dir / "dashboard.json"), read(a.data_dir / "props.json"), read(a.out), now, sharp, play)
    a.out.write_text(json.dumps(state, indent=1) + "\n"); print(json.dumps(state["looks"][-1], indent=1))


if __name__ == "__main__":
    main()
