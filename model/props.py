"""Player props for today's NBA, NFL and NHL games: fair lines, every book's price, recent games and our NBA projection.

Runs after the dashboard is built and writes props.json next to it on the model-data branch. On past NBA
games our projections did not beat the books' lines overall (research/nba_props_market.py). The one selection rule that
was positive in both periods tested, at the best price, is top_props(). It is unproven, so every pick is graded in public.

It also keeps prop_results.json: each offered player's last pregame line and final stats, so the app can grade logged props.
"""
from __future__ import annotations

import argparse
import json
import math
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import requests

import clv_gate
import config
from models.nba_lineup import norm_name
from price_watch import ET, dec, logit_mean, when, write

URL = "https://api.actionnetwork.com/web/v2/scoreboard/{}/markets"
BOOKS = {68: "DraftKings", 69: "FanDuel", 75: "BetMGM", 49: "Caesars", 71: "BetRivers"}
TYPES = {
    "nba": {"pts": "27_points", "reb": "23_rebounds", "ast": "26_assists", "fg3m": "21_3fgm", "pra": "85_points_rebounds_assists"},
    "nfl": {"pass_yds": "9_passing_yards", "pass_tds": "11_passing_tds", "rush_yds": "12_rushing_yards", "rec": "15_receptions", "rec_yds": "16_receiving_yards"},
    "nhl": {"sog": "31_shots_on_goal", "hpts": "280_points", "hast": "279_assists"},
}
NORM = {"nba": config.norm_nba, "nfl": config.norm_nfl, "nhl": lambda a: NHL_ABBR.get(a, a)}
NHL_ABBR = {"TB": "TBL", "NJ": "NJD", "SJ": "SJS", "LA": "LAK", "UTAH": "UTA", "WAS": "WSH", "MON": "MTL", "VEG": "VGK", "CLB": "CBJ"}
ALIASES = {"PHO": "PHX", "BRK": "BKN", "JAC": "JAX"}
MAX_LOG_AGE_DAYS = 5
PARAMS = Path(__file__).parent / "models" / "skill_props_params.json"
PAST = Path(__file__).parent / "models" / "past_props_seed.json"      # this season's prop lines against our projections, up to when the live record began
SOG_MIX = (-0.02955, 0.72633, 0.29817)      # intercept, price, our projection; fitted before 2026-03-16


def fetch(sport: str, stat: str, params: dict) -> dict:
    t = "core_bet_type_" + TYPES[sport][stat]
    for attempt in range(3):
        try:
            r = requests.get(URL.format(sport), params={"customPickTypes": t, **params}, timeout=30,
                             headers={"User-Agent": config.USER_AGENT, "Accept": "application/json"})
            if r.status_code == 200 and isinstance(j := r.json(), dict) and "markets" in j:
                return j
        except (requests.RequestException, ValueError):
            pass
        time.sleep(1 + 2 * attempt)
    raise RuntimeError(f"{sport} {stat} prices unavailable")


def parse(sport: str, stat: str, j: dict, slate: dict) -> dict:
    """{game key: {player name: {"team", "quotes": [(book, line, over, under)]}}}. slate: (away, home) -> [(key, start)]."""
    t = "core_bet_type_" + TYPES[sport][stat]
    norm, players, where, teams = NORM[sport], {}, {}, {}
    for g in j.get("games") or []:
        two = [g.get("away_team") or {}, g.get("home_team") or {}]
        ab = {x.get("id"): norm(ALIASES.get(x.get("abbr"), str(x.get("abbr")))) for x in two}
        pair, start = tuple(ab.values()), when(g.get("start_time"))
        matches = [k for k, s in slate.get(pair, []) if start and abs(start - s) < timedelta(hours=2)]
        key = matches[0] if len(matches) == 1 else None
        if key and g.get("status", "scheduled") == "scheduled":
            where[g["id"]], teams = key, {**teams, **ab}
    for p in j.get("players") or []:
        players[p["id"]] = (p.get("full_name"), teams.get(p.get("team_id")))
    sides: dict = {}
    for book, m in (j.get("markets") or {}).items():
        if int(book) not in BOOKS:
            continue
        for o in (m.get("event") or {}).get(t) or []:
            ok = o.get("event_id") in where and not o.get("is_live") and not o.get("is_alt_market") and o.get("line_status", "normal") == "normal"
            if ok and o.get("side") in ("over", "under") and dec(o.get("odds")) and isinstance(o.get("value"), (int, float)):
                sides.setdefault((o["event_id"], o.get("player_id"), int(book), float(o["value"])), {})[o["side"]] = o["odds"]
    best: dict = {}
    for (event, pid, book, line), q in sides.items():
        if len(q) == 2 and players.get(pid, (None,))[0]:
            a, b = 1 / dec(q["over"]), 1 / dec(q["under"])
            if 1 <= a + b <= 1.15:      # one line per book: the most evenly priced
                gap = abs(a / (a + b) - 0.5)
                if gap < best.get((event, pid, book), (9,))[0]:
                    best[(event, pid, book)] = (gap, line, q["over"], q["under"])
    out: dict = {}
    for (event, pid, book), (_, line, over, under) in sorted(best.items(), key=lambda x: x[0][2]):
        name, team = players[pid]
        out.setdefault(where[event], {}).setdefault(name, {"team": team, "quotes": []})["quotes"].append((BOOKS[book], line, over, under))
    return out


def market(quotes: list) -> dict:
    """The most common line, its fair chance of going over, and every book's price."""
    n = Counter(q[1] for q in quotes)
    mid = sorted(q[1] for q in quotes)[len(quotes) // 2]
    line = max(n, key=lambda x: (n[x], -abs(x - mid), -x))
    ps = [(1 / dec(o)) / (1 / dec(o) + 1 / dec(u)) for _, ln, o, u in quotes if ln == line]
    return {"line": line, "p_over": round(logit_mean(ps), 3), "n": len(ps),
            "books": [{"book": b, "line": ln, "over": o, "under": u} for b, ln, o, u in quotes]}


def drop_leftovers(rows: dict) -> None:
    """When the other books have pulled a player, usually because he is out, one old price can stay up. Hide it."""
    books = {n: max(len(m["books"]) for m in r["stats"].values()) for n, r in rows.items()}
    if books and sorted(books.values())[len(books) // 2] >= 3:
        for n, count in books.items():
            if count < 2:
                del rows[n]


class NbaProjector:
    def __init__(self, today: str) -> None:
        from data import advanced, espn
        from models import nba_props
        from models.adjustments import injury_miss_prob
        d = date.fromisoformat(today)
        self.P, season = nba_props, d.year + (d.month >= 9)
        logs = pd.concat([advanced.nba_player_game_logs(season - 1).assign(season=season - 1), advanced.nba_season_logs(season)[1].assign(season=season)])
        self.state, self.ids, self.last10 = nba_props.State(), {}, {}
        for s, day, _, box, names in nba_props.box_scores(logs):
            if day >= today:
                break
            self.state.add_game(s, day, box)
            for team, who in names.items():
                for name, pid in who.items():
                    self.ids[name] = pid
                    self.last10.setdefault(pid, []).append((s, *box[team][pid]))
        latest = max(self.state.last.values(), default="")
        if self.state.season != season or (d - date.fromisoformat(latest)).days > MAX_LOG_AGE_DAYS:
            raise RuntimeError(f"player logs stop at {latest}")
        self.miss = {}
        for items in espn.league_injuries("nba").values():
            for i in items:
                pid = self.ids.get(norm_name(i.get("player")))
                if pid is not None:
                    self.miss[pid] = injury_miss_prob(i.get("status"))
        if not self.miss:
            raise RuntimeError("no injury report")

    def game(self, away: str, home: str, start: datetime, names: dict[str, str]) -> dict[str, dict]:
        """names: player name -> team. Returns {name: {minutes, sit, stat: {proj, l10}}}; l10 is this season's last ten games, oldest first."""
        day = start.astimezone(ET).date()
        out: dict = {}
        for n in names:
            pid = self.ids.get(norm_name(n))
            recent = [g for g in self.last10.get(pid, []) if g[0] == self.state.season][-10:]
            out[n] = {s: {"l10": [int(g[k + 2]) for g in recent]} for k, s in enumerate(self.P.STATS)}
            if self.miss.get(pid, 0.0) >= 0.95:
                out[n]["sit"] = 1.0
        for team, opp in ((away, home), (home, away)):
            who = {self.ids[norm_name(n)]: n for n, t in names.items() if norm_name(n) in self.ids and t == team}
            b2b = self.state.last.get(team) == (day - timedelta(days=1)).isoformat()
            for pid, f in self.state.project(team, opp, list(who), self.miss, team == home, b2b).items():
                r = out[who[pid]]
                if r.get("sit") == 1.0:
                    continue
                r.update(minutes=round(f["minutes"], 1), sit=round(self.miss.get(pid, 0.0), 2))
                for s in self.P.STATS:
                    r[s]["proj"] = round(self.P.mean(self.P.COEF[s], f["x"][s]), 2)
        return out


def recent_games(sport: str, today: str) -> dict:
    """{(team, name): [stats per game, oldest first]} for this season, from public game logs."""
    from data import advanced
    d, out = date.fromisoformat(today), {}
    if sport == "nfl":
        t = advanced.nflverse_player_week(d.year - (d.month < 8)).sort_values("week")
        cols = {"pass_yds": "passing_yards", "pass_tds": "passing_tds", "rush_yds": "rushing_yards", "rec": "receptions", "rec_yds": "receiving_yards"}
        ids, names, teams = t["player_id"], t["player_display_name"], t["team"].map(lambda x: NORM["nfl"](str(x)))
    else:
        t = advanced.nhl_skater_boxscores(d.year + (d.month >= 9)).sort_values("game_date")
        t = t[t["game_date"].astype(str) < today]
        cols = {"sog": "shots_on_goal", "hpts": "points", "hast": "assists"}
        ids, names, teams = t["player_id"], t["player_name"], t["team_abbrev"].map(lambda x: NORM["nhl"](str(x)))
    logs, who = {}, {}
    for pid, name, team, *v in zip(ids, names, teams, *(t[c].fillna(0) for c in cols.values())):
        logs.setdefault(pid, []).append(dict(zip(cols, map(int, v))))
        who[pid] = (team, norm_name(name))
    for pid, key in who.items():
        out[key] = None if key in out else logs[pid]      # two players who can't be told apart
    return {k: v[-10:] for k, v in out.items() if v}


def top_props(rows: dict) -> list[dict]:
    """Up to three per game: our chance at least 3 points above the market's, at a best price within 1% of fair or better.

    Fixed in research/nba_top_props.py. Best price among three or more books at the main line, odds -167 to +160,
    ten games played, one per player.
    """
    from models.nba_props import over_chance
    best = []
    for name, r in rows.items():
        if "minutes" not in r or r.get("sit", 0) >= 0.25:
            continue
        found = []
        for stat, m in r["stats"].items():
            at = [b for b in m["books"] if b["line"] == m["line"]]
            # Every book on the same line: overs lost 3% to 11% in testing when one book's line was different, and broke even when none was.
            if len(at) < 3 or len(at) < len(m["books"]) or "proj" not in m or len(m.get("l10") or []) < 10:
                continue
            ours, again = over_chance(stat, m.get("own", m["proj"]), m["line"]), over_chance(stat, m["proj"], m["line"])      # our number alone, as tested; then with his past lines
            for side, sign in (("over", 1), ("under", -1)):
                b = max(at, key=lambda q: dec(q[side]))
                rest = logit_mean([(1 / dec(q["over"])) / (1 / dec(q["over"]) + 1 / dec(q["under"])) for q in at if q is not b])
                chance = lambda p: p if sign > 0 else 1 - p
                gap, o = chance(ours) - chance(m["p_over"]), dec(b[side])
                if gap > 0.03 and chance(again) >= chance(m["p_over"]) and 1.6 <= o <= 2.6 and chance(rest) * o - 1 > -0.01:
                    found.append({"player": name, "team": r["team"], "stat": stat, "side": side, "line": m["line"], "price": b[side], "book": b["book"],
                                  "market": round(chance(m["p_over"]), 3), "ours": round(chance(ours), 3), "proj": m["proj"], "gap": round(gap, 4)})
        if found:
            best.append(max(found, key=lambda x: x["gap"]))
    return sorted(best, key=lambda x: -x["gap"])[:3]


class SkillProjector:
    """NFL and NHL projections. Same code and fitted numbers as research/skill_props_study.py."""

    def __init__(self, sport: str, today: str, dash: dict) -> None:
        from data import advanced, espn
        from models import skill_props
        from models.adjustments import injury_miss_prob
        self.sport, self.K, d, old = sport, skill_props, date.fromisoformat(today), 30 * 86400
        self.params = json.loads(PARAMS.read_text())[sport]
        self.lines, self.miss, self.men = {}, {}, {}
        if sport == "nfl":
            season, self.state = d.year - (d.month < 8), skill_props.NflState()
            ys = (season - 2, season - 1, season)
            stats = pd.concat([advanced.nflverse_player_week(y, 3600 if y == season else old) for y in ys])
            snaps = pd.concat([advanced.nflverse_snap_counts(y, 3600 if y == season else old) for y in ys])
            weeks = skill_props.nfl_weeks(stats, snaps)
            for s, _, games in weeks:
                self.state.add_week(s, games)
            if not weeks or weeks[-1][0] != season:
                raise RuntimeError("no NFL stats this season")
            for abbr, items in espn.league_injuries("nfl").items():
                for i in items:
                    pid = self.state.names.get((NORM["nfl"](abbr), norm_name(i.get("player"))))
                    if pid:
                        self.miss[pid] = injury_miss_prob(i.get("status"))
            for g in dash.get("slate") or []:
                if g["sport"] == "nfl":
                    by = {m["market"]: (m.get("consensus") or {}).get("line") for m in g.get("markets") or []}
                    self.lines[f"nfl:{g['event_id']}"] = (by.get("spread"), by.get("total"))
        else:
            season, self.state = d.year + (d.month >= 9), skill_props.NhlState()
            box = pd.concat([advanced.nhl_skater_boxscores(y, 3600 if y == season else old) for y in (season - 2, season - 1, season)])
            for s, day, _, teams, _ in skill_props.nhl_games(box, NORM["nhl"]):
                if day < today:
                    self.state.add_game(s, day, teams)
            latest = max(self.state.last_day.values(), default="")
            if not latest or (d - date.fromisoformat(latest)).days > 10:
                raise RuntimeError(f"NHL logs stop at {latest}")

    def game(self, key: str, away: str, home: str, start: datetime, rows: dict) -> dict:
        """{player name: {stat: projection}}, plus his chance of sitting where an injury report lists him."""
        out: dict = {}
        day = start.astimezone(ET).date()
        for team, opp in ((away, home), (home, away)):
            who = {}
            for name, r in rows.items():
                k = find_player(self.state.names, name, team) if r["team"] == team else None
                if k:
                    who[self.state.names[k]] = name
            if self.sport == "nfl":
                spread, total = self.lines.get(key, (None, None))
                side = None if spread is None else spread if team == home else -spread
                found = self.state.project(team, opp, list(who), self.miss, total, side, team == home)
            else:
                found = self.state.project(team, opp, list(who), team == home, self.state.last_day.get(team) == (day - timedelta(days=1)).isoformat())
            for pid, x in found.items():
                r = out[who[pid]] = {"proj": {}, "sit": round(self.miss.get(pid, 0.0), 2)}
                for s, v in x.items():
                    p = self.params[s]
                    mu = self.K.mean(p["coef"], v)
                    # Yardage is lopsided: a few huge games pull the average up. Show the middle result, which is what a line is set against.
                    show = lambda m: round(self.K.middle(p["table"], m) if "table" in p else m, 2)
                    k = self.K.past_factor(self.men, norm_name(who[pid]), s) if self.sport == "nfl" else 1.0
                    r["proj"][s] = show(mu * k)
                    if k != 1.0:
                        r.setdefault("own", {})[s] = show(mu)      # before the books' past lines, which is what the next comparison uses
        return out


def top_shots(rows: dict) -> list[dict]:
    """Up to three NHL shots-on-goal props per game: our chance and the price's chance combined, worth at least 2% at the best price.

    Fixed and tested in research/skill_props_market.py. It broke even on the seasons it was fitted to and returned +6.3% on
    666 later picks (90% interval -0.4% to +13.3%), so it is unproven. Nearly every pick is an under.
    """
    from models.nba_props import prob_over
    logit = lambda p: math.log(p / (1 - p))
    p, best = json.loads(PARAMS.read_text())["nhl"]["sog"], []
    for name, r in rows.items():
        m = r["stats"].get("sog")
        if not m or "proj" not in m or not 0 < m["p_over"] < 1:
            continue
        ours = min(max(prob_over(m["proj"], p["alpha"], m["line"]), 0.01), 0.99)
        z = SOG_MIX[0] + SOG_MIX[1] * logit(min(max(m["p_over"], 0.01), 0.99)) + SOG_MIX[2] * logit(ours)
        over, at = 1 / (1 + math.exp(-z)), [b for b in m["books"] if b["line"] == m["line"]]
        for side, chance, market_p, our_p in (("over", over, m["p_over"], ours), ("under", 1 - over, 1 - m["p_over"], 1 - ours)):
            b = max(at, key=lambda q: dec(q[side]))
            ev = chance * dec(b[side]) - 1
            if ev > 0.02 and dec(b[side]) <= 4:
                best.append({"player": name, "team": r["team"], "stat": "sog", "side": side, "line": m["line"], "price": b[side], "book": b["book"],
                             "market": round(market_p, 3), "ours": round(our_p, 3), "proj": m["proj"], "chance": round(chance, 3), "gap": round(ev, 4)})
    return sorted(best, key=lambda x: -x["gap"])[:3]


def build(dash: dict, now: datetime, get=fetch, projector=NbaProjector, history=recent_games, skill=SkillProjector, past: dict | None = None) -> dict:
    out = {"generated_at": now.isoformat(timespec="seconds"), "games": {}, "game_info": {}, "top": {}, "missing": []}
    today = now.astimezone(ET).date().isoformat()
    for sport in TYPES:
        slate: dict = {}
        info = {}
        for g in dash.get("slate") or []:
            start = when(g.get("start_utc"))
            if g["sport"] == sport and start and start > now and not g.get("result"):
                pair, key = (NORM[sport](g["away"]["abbr"]), NORM[sport](g["home"]["abbr"])), f"{sport}:{g['event_id']}"
                slate.setdefault(pair, []).append((key, start))
                info[key] = (*pair, start)
                out["game_info"][key] = {"start_utc": start.isoformat(), "away": pair[0], "home": pair[1]}
        if not slate:
            continue
        days = sorted({s.astimezone(ET).strftime("%Y%m%d") for v in info.values() for s in v[2:]}) if sport != "nfl" else [None]
        for stat in TYPES[sport]:
            for day in days:
                try:
                    found = parse(sport, stat, get(sport, stat, {"date": day} if day else {}), slate)
                except Exception as e:  # one missing market must not lose the others
                    print(f"WARNING: {e}")
                    out["missing"].append(f"{sport} {stat}")
                    continue
                for key, players in found.items():
                    for name, p in players.items():
                        row = out["games"].setdefault(key, {}).setdefault(name, {"team": p["team"], "stats": {}})
                        row["stats"][stat] = market(p["quotes"])
        for key in info:
            drop_leftovers(out["games"].get(key, {}))
        if sport == "nba" and any(k in out["games"] for k in info):
            try:
                from models.skill_props import past_factor
                model = projector(today); men = ((past or {}).get("nba") or {}).get("men") or {}
                for key, (away, home, start) in info.items():
                    rows = out["games"].get(key, {})
                    for name, f in model.game(away, home, start, {n: r["team"] for n, r in rows.items()}).items():
                        rows[name].update({k: f[k] for k in ("minutes", "sit") if k in f})
                        for stat, m in rows[name]["stats"].items():
                            m.update(f.get(stat, {}))
                            k = past_factor(men, norm_name(name), stat, "nba")
                            if k != 1.0 and "proj" in m:
                                m["own"], m["proj"] = m["proj"], round(m["proj"] * k, 2)
                    out["top"][key] = top_props(rows)
            except Exception as e:
                print(f"WARNING: NBA prop projections unavailable: {e!r}")
                out["missing"].append("nba projections")
        elif any(k in out["games"] for k in info):
            try:
                logs = history(sport, today)
                for key in info:
                    for name, r in out["games"].get(key, {}).items():
                        games = logs.get(find_player(logs, name, r["team"])) or []
                        for stat, m in r["stats"].items():
                            m["l10"] = [g[stat] for g in games]
            except Exception as e:
                print(f"WARNING: {sport} game logs unavailable: {e!r}")
                out["missing"].append(f"{sport} game logs")
            try:
                model = skill(sport, today, dash)
                model.men = ((past or {}).get(sport) or {}).get("men") or {}
                for key, (away, home, start) in info.items():
                    rows = out["games"].get(key, {})
                    for name, f in model.game(key, away, home, start, rows).items():
                        if f["sit"]:
                            rows[name]["sit"] = f["sit"]
                        for stat, v in f["proj"].items():
                            if stat in rows[name]["stats"]:
                                rows[name]["stats"][stat]["proj"] = v
                                if stat in f.get("own", {}):
                                    rows[name]["stats"][stat]["own"] = f["own"][stat]
                    if sport == "nhl":
                        out["top"][key] = top_shots(rows)
            except Exception as e:
                print(f"WARNING: {sport} prop projections unavailable: {e!r}")
                out["missing"].append(f"{sport} projections")
    return out


# ESPN box score labels
NBA_BOX = {"pts": "PTS", "reb": "REB", "ast": "AST", "fg3m": "3PT"}
NFL_BOX = {"passing": {"YDS": "pass_yds", "TD": "pass_tds"}, "rushing": {"YDS": "rush_yds"}, "receiving": {"REC": "rec", "YDS": "rec_yds"}}
KEEP_DAYS = 14


def box_score(sport: str, s: dict) -> dict | None:
    """{(team, name): stats, or None if he sat out}. None until the game is final."""
    status = s["header"]["competitions"][0]["status"]["type"]
    if not status.get("completed") or "FINAL" not in str(status.get("name")):
        return None
    out: dict = {}
    for t in s["boxscore"]["players"]:
        team = NORM[sport](t["team"]["abbreviation"])
        for g in t["statistics"]:
            for a in g["athletes"]:
                key, line = (team, norm_name(a["athlete"].get("displayName"))), dict(zip(g["labels"], a.get("stats") or []))
                if sport == "nba":
                    if a.get("didNotPlay") or not line:
                        out[key] = None
                        continue
                    r = {k: int(str(line[c]).split("-")[0]) for k, c in NBA_BOX.items()}
                    out[key] = {**r, "pra": r["pts"] + r["reb"] + r["ast"]}
                elif sport == "nhl":
                    if "S" in line and "G" in line and "A" in line:
                        out[key] = {"sog": int(line["S"]), "hpts": int(line["G"]) + int(line["A"]), "hast": int(line["A"])}
                else:      # anyone in the box score played, so a missing group means zero
                    r = out.setdefault(key, {k: 0 for k in TYPES["nfl"]})
                    r.update({k: int(line[c]) for c, k in NFL_BOX.get(g.get("name"), {}).items() if line})
    return out


def find_player(box: dict, name: str, team: str | None):
    """The box score key for a sportsbook's player name, or None unless exactly one player fits."""
    n = norm_name(name)
    same = [k for k in box if k[1] == n and team in (None, k[0])] or [k for k in box if k[1] == n]
    if not same and n:      # Nic and Nicolas, Cam and Cameron
        same = [k for k in box if k[0] == team and k[1][:1] == n[:1] and k[1].split()[-1:] == n.split()[-1:]]
    return same[0] if len(same) == 1 else None


def strength(t: dict) -> int | None:
    """How strong a play looked when posted, 1 to 5. Same cut-offs as strength() in app.js. Never changed afterwards, so the record is fair."""
    if t.get("chance") is not None:                 # NHL shots: edge at the posted price
        ev = t["chance"] * dec(t["price"]) - 1
        return 5 if ev >= 0.06 else 4 if ev >= 0.04 else 3 if ev >= 0.03 else 2 if ev >= 0.025 else 1
    if t.get("ours") is None or t.get("market") is None:
        return None
    gap = t["ours"] - t["market"]                   # NBA: our chance against the market's
    return 3 if gap >= 0.06 else 2                  # bigger gaps did no better once our over chance was fixed (research/prop_unders.py)


# Plays posted before strength was saved (Dec 26, 2026), worked out from the props file published at the time.
EARLIER = Path(__file__).with_name("strength_backfill.json")


OFFICIAL = 3      # also counted on their own: the first three plays posted on a game, which one person could have followed. The main record is still every play.


def official(plays) -> None:
    """Mark plays from before this rule (Dec 30, 2026) by it too: the first three posted, best strength first when they went up together."""
    plays = [t for t in plays if not t.get("held")]
    if any("official" not in t for t in plays):
        for i, t in enumerate(sorted(plays, key=lambda t: (str(t.get("entry")), -(t.get("strength") or 0)))): t["official"] = i < OFFICIAL


def mark_official(found: dict, saved: dict) -> None:
    """Say on each pick shown whether it is, or will be, one of its game's official three."""
    for key, picks in found["top"].items():
        have = ((saved.get("games") or {}).get(key) or {}).get("clv_picks") or {}; official(have.values()); n = sum(bool(x.get("official")) for x in have.values() if not x.get("held"))
        for t in picks:
            old = have.get(f"{t['player']}:{t['stat']}:{t['side']}")
            if old and "official" in old: t["official"] = old["official"]
            else: t["official"] = n < OFFICIAL; n += t["official"]


def tally(saved: dict) -> None:
    """Every record of posted plays, worked out again from the plays themselves so old and new ones follow one rule."""
    alpha = clv_gate.alphas(); every, chosen = {}, {}
    for key, g in (saved.get("posted") or {}).items():
        sport = key.split(":")[0]; official(g["plays"])
        for t in g["plays"]:
            if t.get("status") not in ("W", "L", "P") or not dec(t["price"]): continue
            v = clv_gate.prop_value(sport, t, g["start"], alpha); t["beat"] = None if v is None else v > 0
            for box in (every, chosen) if t.get("official") else (every,):
                r = box.setdefault(sport, {"w": 0, "l": 0, "p": 0, "units": 0.0, "beat": 0, "closed": 0, "value": 0.0}); r[t["status"].lower()] += 1
                r["units"] = round(r["units"] + (dec(t["price"]) - 1 if t["status"] == "W" else -1 if t["status"] == "L" else 0), 4)
                if v is not None: r["closed"] += 1; r["beat"] += int(v > 0); r["value"] = round(r["value"] + v, 4)
    if every: saved["posted_record"], saved["official_record"] = every, chosen


def track_prop_prices(g, rows, picks, now, game_key=None, held=()):
    """First observed flagged prop and later pregame consensus, separate from last-pick grading."""
    tracked = g.setdefault("clv_picks", {})
    if game_key and any("strength" not in t for t in tracked.values()):
        known = json.loads(EARLIER.read_text()).get(game_key, {}) if EARLIER.exists() else {}
        for k, t in tracked.items():
            now_shown = next((x for x in picks if f"{x['player']}:{x['stat']}:{x['side']}" == k and (x["line"], x["price"]) == (t["line"], t["price"])), None)
            t.setdefault("strength", known.get(k) or (strength(now_shown) if now_shown else None))
    official(tracked.values())
    for t in picks:
        key = f"{t['player']}:{t['stat']}:{t['side']}"; new = key not in tracked
        tracked.setdefault(key, {"player": t["player"], "stat": t["stat"], "side": t["side"], "line": t["line"], "price": t["price"],
                                 "book": t.get("book"), "team": t.get("team"), "proj": t.get("proj"), "strength": strength(t), "entry": now.isoformat()})
        if new: tracked[key]["official"] = sum(bool(x.get("official")) for x in tracked.values()) < OFFICIAL
    for t in held:
        tracked.setdefault(f"{t['player']}:{t['stat']}:{t['side']}", {"player": t["player"], "stat": t["stat"], "side": t["side"], "line": t["line"], "price": t["price"],
                                                                       "book": t.get("book"), "team": t.get("team"), "strength": strength(t), "entry": now.isoformat(), "held": True})
    for t in tracked.values():
        m = (rows.get(t["player"], {}).get("stats") or {}).get(t["stat"]) or {}
        if not isinstance(m.get("n"), int) or m["n"] < 2 or not isinstance(m.get("line"), (int, float)):
            continue
        po = m.get("p_over")
        if not isinstance(po, (float, int)) or not 0 < po < 1 or now <= when(t["entry"]):
            continue
        t["close"] = {"at": now.isoformat(), "line": m["line"], "p": po if t["side"] == "over" else 1-po}


def one_side(top, saved):
    """Once we've posted a side, the other side of that player's stat is never a play, even if the line moves past our number."""
    for key, picks in top.items():
        other = {"over": "under", "under": "over"}; first = {}
        for t in ((saved.get("games") or {}).get(key) or {}).get("clv_picks", {}).values():
            first.setdefault((t["player"], t["stat"]), t["side"])
        top[key] = [t for t in picks if first.get((t["player"], t["stat"])) != other[t["side"]]]


def hold_back(found, saved):
    """Kinds that keep losing to the closing price are no longer shown, but are still recorded so they can earn their way back."""
    off = clv_gate.paused(saved.get("kinds"))
    found["held"] = {}
    for key, picks in found["top"].items():
        out = [t for t in picks if f"{key.split(':')[0]}:{t['stat']}" in off]
        if out:
            found["held"][key] = out; found["top"][key] = [t for t in picks if t not in out]


def grade_prop_prices(saved, game, sport):
    start = when(game["start"])
    for t in game.get("clv_picks", {}).values():
        c = t.get("close") or {}
        at, entry = when(c.get("at")), when(t["entry"])
        if not at or not start or not entry or not entry < at < start or start-at > timedelta(minutes=60):
            continue
        if t.get("held") or not isinstance(game["final"].get(t["player"]), dict):
            continue
        d = dec(t["price"])
        if d is None:
            continue
        a = saved.setdefault("clv", {}).setdefault(sport, {"n": 0, "positive": 0, "sum": 0., "moved_n": 0, "moved_positive": 0})
        if c["line"] == t["line"]:
            v = c["p"] * d - 1
            a["n"] += 1
            a["positive"] += int(v > 0)
            a["sum"] += v
        else:
            a["moved_n"] += 1
            a["moved_positive"] += int(c["line"] > t["line"] if t["side"] == "over" else c["line"] < t["line"])


def beat_close(t, start, sport="nba"):
    """Was the posted bet worth more than it cost at the last price before the start? A moved line is priced the same way as in clv_gate.py. None if we have no late price."""
    c = t.get("close") or {}
    at, entry, d = when(c.get("at")), when(t.get("entry")), dec(t["price"])
    if not at or not start or not entry or not d or not entry < at < start or start - at > timedelta(minutes=60):
        return None
    v = clv_gate.prop_value(sport, t, start.isoformat(), clv_gate.alphas()); return None if v is None else v > 0


def grade_posted(saved, key, game, sport):
    """Every play we showed, at the first price we showed, even if it was gone by the start. Kept for good."""
    plays = list(game.get("clv_picks", {}).values())
    if not plays or key in saved.setdefault("posted", {}):
        return
    main = saved.setdefault("posted_record", {}).setdefault(sport, {"w": 0, "l": 0, "p": 0, "units": 0.0, "beat": 0, "closed": 0})
    for t in plays:
        r = (game.get("final") or {}).get(t["player"])
        value = r.get(t["stat"]) if isinstance(r, dict) else None
        if value is None or not dec(t["price"]):
            t["status"] = "V"
            continue
        diff = (value - t["line"]) * (1 if t["side"] == "over" else -1)
        t["status"], t["result"], t["beat"] = "W" if diff > 0 else "L" if diff < 0 else "P", value, beat_close(t, when(game["start"]), sport)
        if t.get("held"):
            record = saved.setdefault("held_record", {}).setdefault(f"{sport}:{t['stat']}", {"w": 0, "l": 0, "p": 0, "units": 0.0, "beat": 0, "closed": 0})
        else:
            record = main
        record[t["status"].lower()] += 1
        record["units"] = round(record["units"] + (dec(t["price"]) - 1 if diff > 0 else -1 if diff < 0 else 0), 4)
        if t["beat"] is not None:
            record["closed"] += 1
            record["beat"] += int(t["beat"])
    saved["posted"][key] = {"start": game["start"], "plays": [t for t in plays if not t.get("held")]}
    held = [t for t in plays if t.get("held")]
    if held:
        saved.setdefault("paused_plays", {})[key] = {"start": game["start"], "plays": held}


def past_lines(saved: dict, now: datetime) -> dict:
    """NFL and NBA: how each player's prop lines have compared with our projections this season. Each game counts once, after it starts."""
    from models import skill_props as K
    day = now.astimezone(ET).date(); every = saved.setdefault("past_props", {})
    for sport, rule in K.PAST.items():
        season = day.year - (day.month < 8); x = every.get(sport)
        if not x:
            try: x = json.loads(PAST.read_text())[sport]
            except (OSError, ValueError, KeyError): x = None
        if not x or x.get("season") != season: x = {"season": season, "men": {}, "done": []}
        for key, g in sorted((saved.get("games") or {}).items(), key=lambda kv: str(kv[1].get("start"))):
            start = when(g.get("start"))
            if not key.startswith(sport + ":") or key in x["done"] or not start or start > now: continue
            for name, p in g["players"].items():
                for s, (line, chance) in p.get("close", {}).items():
                    ours = p.get("own", {}).get(s, p.get("proj", {}).get(s))
                    if s in rule["stats"] and isinstance(ours, (int, float)) and isinstance(line, (int, float)) and isinstance(chance, (int, float)):
                        K.past_add(x["men"], norm_name(name), s, K.past_gap(s, line, chance, ours, sport), sport)
            x["done"] = (x["done"] + [key])[-300:]      # more than two weeks of games, which is all the detail we keep
        every[sport] = x
    return every


def count_splits(saved: dict, g: dict, sport: str) -> None:
    """For testing only: how overs and unders did when one book's line was lower or higher than the rest. Past data mixed in lines from after the start, so this has to be learned live."""
    for name, p in g["players"].items():
        r = (g.get("final") or {}).get(name)
        for s, (low, high) in p.get("lines", {}).items():
            c = p.get("close", {}).get(s)
            if not isinstance(r, dict) or s not in r or not c or r[s] == c[0]: continue
            k = "lower" if low < c[0] <= high == c[0] else "higher" if low == c[0] < high else "same" if low == high == c[0] else "both"
            x = saved.setdefault("line_splits", {}).setdefault(sport, {}).setdefault(k, {"n": 0, "over": 0, "expected": 0.0}); x["n"] += 1; x["over"] += r[s] > c[0]; x["expected"] = round(x["expected"] + c[1], 3)


def update_results(saved: dict, board: dict, dash: dict, now: datetime, summary) -> dict:
    games = saved.setdefault("games", {})
    starts = {f"{g['sport']}:{g['event_id']}": g.get("start_utc") for g in dash.get("slate") or []}
    record = saved.setdefault("record", {"since": now.isoformat(timespec="seconds"), "w": 0, "l": 0, "p": 0, "units": 0.0})
    for key, rows in board["games"].items():
        start = when(starts.get(key) or (games.get(key) or {}).get("start"))
        if not start or start <= now or (games.get(key) or {}).get("final") is not None:
            continue
        g = games.setdefault(key, {"players": {}, "final": None})
        if key in board.get("top", {}):
            g["top"] = board["top"][key]      # the picks shown at the last update before the start are the ones graded
        g["start"] = starts.get(key) or g.get("start")
        track_prop_prices(g, rows, board.get("top", {}).get(key, []), now, key, (board.get("held") or {}).get(key, ()))
        for name, r in rows.items():
            p = g["players"].setdefault(name, {"team": r["team"], "close": {}})
            p["close"].update({s: [m["line"], m["p_over"]] for s, m in r["stats"].items()})
            p.setdefault("lines", {}).update({s: [min(b["line"] for b in m["books"]), max(b["line"] for b in m["books"])] for s, m in r["stats"].items() if len(m.get("books") or []) >= 3})
            # Quote and projection must be from the same snapshot; don't pair old projections with new lines.
            projections = p.setdefault("proj", {})
            for stat, m in r["stats"].items():
                if isinstance(m.get("proj"), (int, float)):
                    projections[stat] = m["proj"]
                else:
                    projections.pop(stat, None)
                own = p.setdefault("own", {})
                if isinstance(m.get("own"), (int, float)): own[stat] = m["own"]
                else: own.pop(stat, None)
            if not p["own"]: del p["own"]
    for key, g in list(games.items()):
        start = when(g.get("start"))
        if not start or now - start > timedelta(days=KEEP_DAYS):
            grade_posted(saved, key, g, key.split(":", 1)[0])     # no box score ever came: void, never dropped silently
            del games[key]
        elif g["final"] is None and now - start > timedelta(minutes=100):
            sport, event = key.split(":", 1)
            try:
                box = box_score(sport, summary(sport, event))
            except Exception as e:  # try again next run
                print(f"WARNING: no box score for {key}: {e!r}")
                continue
            if not box:
                continue
            g["final"] = {}
            for name, p in g["players"].items():
                k = find_player(box, name, p["team"])
                if k:
                    g["final"][name] = box[k] or "dnp"
            # Cumulative paired accuracy survives the rolling raw-game retention window.
            accuracy = saved.setdefault("accuracy", {"since": now.isoformat(timespec="seconds"), "by_sport": {}})
            by_stat = accuracy["by_sport"].setdefault(sport, {})
            for name, p in g["players"].items():
                actual = g["final"].get(name)
                if not isinstance(actual, dict):
                    continue
                for stat, pred in p.get("proj", {}).items():
                    if stat not in actual or stat not in p["close"]:
                        continue
                    line = p["close"][stat][0]
                    if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in (pred, line, actual[stat])):
                        continue
                    a = by_stat.setdefault(stat, {"n": 0, "model_abs": 0., "line_abs": 0.})
                    a["n"] += 1
                    a["model_abs"] += abs(pred-actual[stat])
                    a["line_abs"] += abs(line-actual[stat])
            for t in g.get("top") or []:
                r = g["final"].get(t["player"])
                if not isinstance(r, dict):
                    t["status"] = "V"
                    continue
                diff = (r[t["stat"]] - t["line"]) * (1 if t["side"] == "over" else -1)
                t["status"], t["result"] = "W" if diff > 0 else "L" if diff < 0 else "P", r[t["stat"]]
                for x in (record, record.setdefault("by_sport", {}).setdefault(sport, {"w": 0, "l": 0, "p": 0, "units": 0.0})):
                    x[t["status"].lower()] += 1
                    x["units"] = round(x["units"] + (dec(t["price"]) - 1 if diff > 0 else -1 if diff < 0 else 0), 4)
            count_splits(saved, g, sport)
            grade_prop_prices(saved, g, sport)
            grade_posted(saved, key, g, sport)
            # Keep the graded picks indefinitely, separate from recent detailed player box scores.
            if g.get("top"):
                saved.setdefault("graded_picks", {})[key] = {"start": g["start"], "top": g["top"]}
            print(f"Prop results {key}: {len(g['final'])} of {len(g['players'])} players found, not found {[n for n in g['players'] if n not in g['final']]}")
    saved["updated_at"] = now.isoformat(timespec="seconds")
    return saved


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dashboard", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--results", type=Path)
    args = ap.parse_args(argv)
    dash, now = json.loads(args.dashboard.read_text()), datetime.now(timezone.utc)
    saved = json.loads(args.results.read_text()) if args.results and args.results.exists() else {}
    try: past = past_lines(saved, now)
    except Exception as e:
        print(f"WARNING: past prop lines not read: {e!r}"); past = None
    found = build(dash, now, past=past)
    one_side(found["top"], saved)
    hold_back(found, saved)
    mark_official(found, saved)
    write(args.out, found, indent=None)
    rows = [r for g in found["games"].values() for r in g.values()]
    print(f"Props: {len(found['games'])} games, {len(rows)} players, {sum('minutes' in r for r in rows)} projected, missing {found['missing']}")
    if args.results:
        from data import espn
        saved = update_results(saved, found, dash, datetime.now(timezone.utc), espn.summary)
        tally(saved); saved["kinds"] = clv_gate.prop_kinds(saved)
        write(args.results, saved, indent=None)
        print("Closing value:", ", ".join(f"{k} {r['avg']:+.1%} over {r['n']} ({r['status']})" for k, r in saved["kinds"].items() if r["n"]))


if __name__ == "__main__":
    main()

