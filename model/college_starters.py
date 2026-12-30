"""College football: who starts at quarterback, and how he compares with the quarterbacks behind his team's rating.

A team's rating is built from games other quarterbacks may have played. In mid-October and later, two thirds of our 6+ point gaps to the closing line had a regular
quarterback missing, against a quarter of other games. ESPN's college injury feed is dead, but sportsbooks only post passing props for the man they expect to start:
in 2,847 team-games from 2024 to 2026 he was the main passer 96% of the time, against 86% for last game's main passer (research/cfb_starters.py).
Sizes were fitted on 2016-21 lines with the real starter known (research/cfb_qb_mix.py). README has what it did for 2024-26.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta

import pandas as pd
import requests

import config
from college_player_context import name_key, qb_record

URL = "https://api.actionnetwork.com/web/v2/scoreboard/ncaaf/markets"
TYPE = "core_bet_type_9_passing_yards"
QUALITY, EXPERIENCE = .54, 2.04      # points for a yard an attempt better, and for a full college record against none
LEAST, HALF, SHRINK, USUAL, MOST = 8, 200., 100., 6.5, 5.


def read_props(day: str) -> dict:
    r = requests.get(URL, params={"customPickTypes": TYPE, "division": "FBS", "date": day}, timeout=20, headers={"User-Agent": config.USER_AGENT, "Accept": "application/json"}); r.raise_for_status(); return r.json()


def posted(j: dict) -> list[tuple[datetime, str, int]]:
    """(kickoff, quarterback, books) for every passing prop up right now."""
    names = {p.get("id"): p.get("full_name") for p in j.get("players") or []}; starts = {g.get("id"): g.get("start_time") for g in j.get("games") or [] if g.get("status", "scheduled") == "scheduled"}; seen = defaultdict(set)
    for book, m in (j.get("markets") or {}).items():
        for o in (m.get("event") or {}).get(TYPE) or []:
            if not o.get("is_live") and not o.get("is_alt_market") and o.get("odds") is not None and starts.get(o.get("event_id")) and names.get(o.get("player_id")): seen[(o["event_id"], o["player_id"])].add(book)
    return [(datetime.fromisoformat(starts[e].replace("Z", "+00:00")), names[p], len(b)) for (e, p), b in seen.items()]


def value(rec) -> tuple[float, float]:
    """(yards an attempt with touchdowns and interceptions counted, pulled toward an average passer; how complete his record is, 0 to 1)."""
    a, v = rec; return (v + USUAL * SHRINK) / (a + SHRINK), a / (a + SHRINK)


def behind(box: pd.DataFrame, order: dict[str, str], before: str, teams: set[str]) -> dict[str, list]:
    """{team: [(day, {passer: share of the throws})]} for this season's finished games."""
    from college_player_context import clean_box
    x = clean_box(box); x = x[(x["att"] > 0) & x["team"].isin(teams)]; x = x.assign(day=x["gid"].map(order)).dropna(subset=["day"]); x = x[x["day"] < before]; out = defaultdict(list)
    for (day, _, t), q in x.groupby(["day", "gid", "team"]):
        if q["att"].sum() >= LEAST: out[t].append((day, dict(zip(q["player"], q["att"] / q["att"].sum()))))
    return dict(out)


def compare(start: str, past: list, people: dict, day: str) -> float:
    """Points for tonight's quarterback against the mix behind the rating."""
    w = [.5 ** ((pd.Timestamp(day) - pd.Timestamp(d)).days / HALF) for d, _ in past]; mix = defaultdict(float)
    for x, (_, m) in zip(w, past):
        for p, s in m.items(): mix[p] += x * s / sum(w)
    val = lambda p: value(qb_record(p, people.get(p) or {})); now = val(start); old = [(s, val(p)) for p, s in mix.items()]
    q, e = (now[i] - sum(s * v[i] for s, v in old) for i in (0, 1)); return max(-MOST, min(MOST, QUALITY * q + EXPERIENCE * e))


def expected(games: list[dict], people: dict, past: dict, props: list, day: str, rosters: dict | None = None) -> dict[str, dict]:
    """{team id: {"id", "name", "move", "from": "props" or "last game", "books", "last"}} for teams we can say something about."""
    out = {}
    for g in games:
        near = [(n, b) for t, n, b in props if abs(t - g["start"]) < timedelta(hours=3)]; sides = {s: str(g[s]["id"]) for s in ("home", "away")}
        find = lambda t, n: [p for p, v in {**{p: {"name": v.get("name")} for p, v in ((rosters or {}).get(t) or {}).items()}, **((people.get(t) or {}).get("players") or {})}.items() if name_key(v.get("name")) == name_key(n)]
        for s, t in sides.items():
            h = past.get(t); mine = (people.get(t) or {}).get("players") or {}; other = sides["away" if s == "home" else "home"]
            if not h: continue
            hit = [(b, p[0], n) for n, b in near if len(p := find(t, n)) == 1 and not find(other, n)]; last = max(h[-1][1], key=h[-1][1].get); name = lambda p: (mine.get(p) or {}).get("name") or ""
            if hit:
                hit.sort(key=lambda x: -x[0])
                if len(hit) > 1 and hit[0][0] == hit[1][0]: continue      # two men listed alike: nobody is sure
                b, pid, n = hit[0]; src = "props"
            else: b, pid, n, src = 0, last, name(last), "last game"
            out[t] = {"id": pid, "name": n, "move": round(compare(pid, h, mine, day), 2), "from": src, "books": b, "last": name(last)}
    return out


def replaced(games: list[dict], reports: dict, use: dict, known: dict, now: datetime) -> int:
    """Sportsbooks have passing props on somebody else and the regular isn't on any report: list him as out, so losing him is sized like any other missing
    regular quarterback. On 218 such team-games since 2024 the regular didn't play in 197, the closing line charged 1.9 points and compare() only .7; sizing him as out
    came closer in every season (research/cfb_absence_size.py), and in 71 bowls the charge was 4.1 against 1.5. Not used when his conference says he's available."""
    from college_outs import QB_SHARE, person, names, weight
    n = 0
    for g in games:
        if g["start"] <= now: continue
        for s in ("home", "away"):
            t = g[s]; x = known.get(str(t["id"])) or {}; u = use.get(str(t["id"]))
            if x.get("from") != "props" or not u: continue
            lead = max(u, key=lambda z: z[1]); rows = [r for r in reports.get(g["id"]) or [] if r.get("team") == t["abbr"]]
            if lead[1] <= QB_SHARE or name_key(lead[0]) == name_key(x["name"]) or person(lead[0]) in names(x["name"]): continue
            if any(person(lead[0]) in names(r["player"]) and weight(r.get("status")) >= .75 for r in rows): continue
            if any(team == t["abbr"] and who.startswith(name_key(lead[0])[:12]) for team, who in g.get("_reported") or []): continue
            keep = [r for r in reports.get(g["id"]) or [] if not (r.get("team") == t["abbr"] and person(lead[0]) in names(r["player"]))]      # "questionable" gives way to this
            reports[g["id"]] = keep + [{"team": t["abbr"], "player": lead[0], "position": "QB", "status": "Out", "detail": f"Not expected to start. Sportsbooks have passing props on {x['name']} instead", "date": now.isoformat(), "source": "Sportsbook passing props", "report_kind": "inferred", "starting_qb": True}]; n += 1
    return n


def said(x: dict) -> str:
    if x["from"] != "props": return f"{x['name']} played last game. How he compares with everyone who has started this season"
    new = f" {x['last']} played last game." if name_key(x["last"]) != name_key(x["name"]) else ""
    return f"Sportsbooks have passing props on {x['name']}, so we expect him to start.{new} This is how he compares with everyone who has started this season"
