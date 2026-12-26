"""Who is missing from a bowl or playoff game, and what that has been worth. Runs inside the normal update, with no outside help.

Names come from three public bowl trackers, read at most every three hours and only while each site's robots.txt allows it.
Two different sites must agree before a player is listed. The adjustment comes from our own box scores (research/college_absences.py):
on football 2019-24, a missing regular quarterback was worth about 4 points, and missing runners and receivers up to 8 times their share
of the team's yards. Both also improved forecasts in 2025 and 2026, which weren't used to set them.
"""
from __future__ import annotations

import html
import io
import re
import time
from collections import defaultdict
from datetime import datetime, timezone
from urllib import robotparser
from urllib.parse import urlparse

import pandas as pd

import config
from data import http

AGENT = {"User-Agent": "Mozilla/5.0 (compatible; sports-projections-model; +https://github.com/russthebus417/sports-projections-model)", "Accept": "text/html"}
SITES = {"Sports Betting Dime": lambda y: f"https://www.sportsbettingdime.com/news/college-football/{y}-bowl-opt-out-tracker-players-injuries/",
         "Sportsbook Review": lambda y: f"https://www.sportsbookreview.com/picks/college-football/opt-out-tracker-injuries-transfers-coaching-changes-bowl-games-{y}-{(y + 1) % 100:02d}/",
         "Covers": lambda y: "https://www.covers.com/ncaaf/bowl-game-opt-out-tracker"}
EVERY, KEEP = 3 * 3600, 36 * 3600         # seconds between reads, and how long the last good copy of a page may stand in
QB_MARGIN, SKILL_MARGIN, QB_TOTAL, SKILL_TOTAL, USUAL = 3.85, 8.0, -2.1, -7.8, 0.107      # USUAL: share of yards missing in an ordinary game
FADE, QB_SHARE = 0.85, 0.40               # older games count less; the regular quarterback has at least this share of recent passes
WEIGHT = {"Out": 1.0, "Doubtful": .75, "In portal": .75, "Questionable": 0.0}       # a judgement: most portal players sit, some don't
COACH = re.compile(r"^(HC|OC|DC|AC|STC|GM|QBC|Co-?.*|.*coach.*)$", re.I)
squash = lambda s: re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def person(name: str) -> tuple[str, str]:
    """(last name, first letter), so "Rico Flores" and "Rico Flores Jr." are one player."""
    w = [x for x in re.sub(r"[^\w\s'’.-]", "", name).replace(".", " ").split() if x.lower() not in ("jr", "sr", "ii", "iii", "iv", "v")]
    return (squash(w[-1]), squash(w[0])[:1]) if len(w) > 1 else (squash(name), "")


# ---------- Reading the pages ----------
def tidy(page: str) -> str:
    page = re.sub(r"<(script|style|svg|head)\b.*?</\1>", " ", page, flags=re.S | re.I)
    return re.sub(r"\s+", " ", page)


text = lambda x: re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", x))).replace(" ,", ",").strip()


def team_finder(teams: list[dict]):
    """Heading -> our team abbreviation. A school's short name first, then the only team whose full name starts that way."""
    short = {squash(t["short"]): t["abbr"] for t in teams}; full = {squash(t["name"]): t["abbr"] for t in teams}
    def find(label: str):
        k = squash(label)
        if not k: return None
        if k in short or k in full: return short.get(k) or full.get(k)
        hit = {a for n, a in full.items() if n.startswith(k)}
        return hit.pop() if len(hit) == 1 else None
    return find


def judge(status: str, note: str = "") -> str | None:
    """out, portal, absent (hasn't been playing), maybe, in, or None when it says nothing about the game."""
    s, n = status.lower().replace("’", "'"), note.lower().replace("’", "'"); both = s + " " + n
    if re.search(r"hired|fired|parted ways|promoted|first half", s): return None
    if re.search(r"\b(cleared|plans? to play|will play|expected to play|intends to play)\b", both): return "in"
    if re.search(r"questionable|doubtful|\btbd\b|watch|emergency", s): return "maybe"
    if re.search(r"\bopt(ed|s|ing)?[ -]?outs?\b|\bout\b|ineligible|suspended|season-ending|won't play|not playing", s) or re.match(r"out\b", n): return "out"
    if re.search(r"portal|transfer", s): return "portal"
    if "hasn't played" in n: return "absent"
    return "maybe" if re.search(r"injur|declared", s) else None


def why(status: str, note: str = "") -> str | None:
    s = (status + " " + note).lower()
    for pat, say in ((r"portal|transfer", "Transfer portal"), (r"draft|\bopt(ed)?[ -]?outs?\b", "Opted out"), (r"suspend", "Suspended"), (r"ineligible", "Ineligible"),
                     (r"injur|surgery|acl|knee|ankle|hand|shoulder|leg|foot|season-ending|hasn't played", "Injured")):
        if re.search(pat, s): return say
    return None


def parse(site: str, page: str, find) -> list[dict]:
    page, out, team = tidy(page), [], None
    def add(team, name, pos, status, note=""):
        pos = pos.strip().upper(); kind = judge(status, note)
        if team and kind and name and re.fullmatch(r"[A-Z/]{1,8}", pos) and not COACH.match(pos): out.append({"team": team, "name": name.strip(), "pos": pos, "kind": kind, "why": why(status, note)})
    for tag, body in re.findall(r"<(h[2-5]|li|tr)\b[^>]*>(.*?)</\1>", page, re.S | re.I):
        tag = tag.lower()
        if tag[0] == "h":
            label = text(body)
            if site == "Covers": label = re.sub(r"\s*opt-outs, injuries.*$", "", label)
            if site != "Sportsbook Review": team = find(label)
        elif tag == "li" and site == "Sports Betting Dime":
            m = re.match(r"\s*<strong>(.*?)</strong>\s*\((.*?)\)", body, re.S)
            if m and "," in text(m[1]):
                name, pos = text(m[1]).rsplit(",", 1); add(team, name, pos, text(m[2]))
        elif tag == "tr":
            c = [text(x) for x in re.findall(r"<td\b[^>]*>(.*?)</td>", body, re.S | re.I)]
            if len(c) != 4: continue
            if site == "Sportsbook Review": add(find(c[0]), c[1], c[2], c[3])
            elif site == "Covers" and "," in c[0]:
                name, pos = c[0].rsplit(",", 1); add(team, name, pos, c[1], c[3])
    return out


def allowed(url: str) -> bool:
    p = urlparse(url); raw = http.get(f"{p.scheme}://{p.netloc}/robots.txt", as_json=False, cache_seconds=24 * 3600, headers=AGENT)
    r = robotparser.RobotFileParser(); r.parse(raw.decode("utf-8", "replace").splitlines())
    return r.can_fetch("sports-projections-model", url)


def refresh(saved: dict, season: int, teams: list[dict], now: float | None = None, fetch=None) -> dict:
    """saved: {site: {"at": seconds, "rows": [...]}}. A page that fails or suddenly reads as empty keeps its last good copy for a while."""
    now = now or time.time(); find = team_finder(teams); out = {}
    fetch = fetch or (lambda url: http.get(url, as_json=False, headers=AGENT).decode("utf-8", "replace") if allowed(url) else "")
    for site, url in SITES.items():
        old = saved.get(site) or {}
        if now - old.get("at", 0) < EVERY: out[site] = old; continue
        try:
            rows = parse(site, fetch(url(season)), find)
        except Exception as e:
            print(f"WARNING: {site} not read: {e!r}"); rows = []
        if len(rows) >= 5: out[site] = {"at": now, "rows": rows}
        elif now - old.get("at", 0) < KEEP: out[site] = old
    return out


def agree(pages: dict) -> dict[str, list[dict]]:
    """Team -> players at least two sites name. One site alone is never enough."""
    by = defaultdict(dict)
    for site, p in pages.items():
        for r in p["rows"]:
            k = (r["team"], *person(r["name"])); by[k].setdefault(site, r)
    out = defaultdict(list)
    for (team, *_), seen in by.items():
        kinds = [r["kind"] for r in seen.values()]; n = kinds.count
        if len(seen) < 2: continue
        if n("in"): status = "Questionable" if n("out") else None
        elif n("out") >= 2 or (n("out") and n("portal") + n("absent")): status = "Out"
        elif n("out"): status = "Doubtful"
        elif n("portal"): status = "In portal"
        else: status = "Questionable"
        if not status: continue
        r = max(seen.values(), key=lambda r: len(r["name"])); reasons = [x["why"] for x in seen.values() if x["why"]]
        if reasons.count("Suspended") < 2: reasons = [x for x in reasons if x != "Suspended"]      # never on one site's word
        out[team].append({"team": team, "player": r["name"], "position": r["pos"], "status": status, "detail": (max(reasons, key=reasons.count) if reasons else "Reason not given") + (", not confirmed for this game" if status == "In portal" else ""),
                          "source": ", ".join(sorted(seen))})
    rank = {"Out": 0, "Doubtful": 1, "In portal": 2, "Questionable": 3}
    return {t: sorted(v, key=lambda x: (x["position"] != "QB", rank[x["status"]], x["player"])) for t, v in out.items()}


# ---------- What they were worth ----------
BOX = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/espn_cfb_player_box/player_box_{season}.csv"


def usage(d: pd.DataFrame, order: dict[str, str]) -> dict:
    """Box rows and {game id: day} -> {ESPN team id: [(name, share of recent passes, share of recent rushing and receiving yards)]}."""
    n = lambda c: pd.to_numeric(d[c], errors="coerce").fillna(0)
    x = pd.DataFrame({"gid": pd.to_numeric(d["game_id"], errors="coerce"), "t": pd.to_numeric(d["team_id"], errors="coerce"), "p": pd.to_numeric(d["athlete_id"], errors="coerce"), "name": d["athlete_name"],
                      "att": pd.to_numeric(d["completions/passingAttempts"].astype(str).str.split("/").str[1], errors="coerce").fillna(0), "yds": n("rushingYards").clip(lower=0) + n("receivingYards").clip(lower=0)}).dropna(subset=["gid", "t", "p"])
    x[["gid", "t", "p"]] = x[["gid", "t", "p"]].astype(int).astype(str); x["day"] = x["gid"].map(order); x = x.dropna(subset=["day"])
    x = x.groupby(["t", "day", "p"], as_index=False).agg(name=("name", "last"), att=("att", "sum"), yds=("yds", "sum")); x.loc[x["att"] >= 5, "yds"] = 0      # a quarterback's own runs belong to the quarterback
    out = {}
    for t, g in x.groupby("t"):
        days = sorted(g["day"].unique())
        if len(days) < 4: continue
        w = g["day"].map({k: FADE ** (len(days) - 1 - i) for i, k in enumerate(days)}); s = g.assign(att=g["att"] * w, yds=g["yds"] * w).groupby("p").agg(name=("name", "last"), att=("att", "sum"), yds=("yds", "sum"))
        out[t] = [(r.name_, r.a, r.y) for r in pd.DataFrame({"name_": s["name"], "a": s["att"] / max(s["att"].sum(), 1), "y": s["yds"] / max(s["yds"].sum(), 1)}).itertuples() if r.a > .02 or r.y > .01]
    return out


def read_box(season: int) -> pd.DataFrame:
    want = {"game_id", "team_id", "athlete_id", "athlete_name", "completions/passingAttempts", "rushingYards", "receivingYards"}
    return pd.read_csv(io.BytesIO(http.get(BOX.format(season=season), as_json=False, cache_seconds=6 * 3600)), usecols=lambda c: c in want, low_memory=False)


def cost(players: list[dict], use: list[tuple] | None) -> tuple[float, float]:
    """(regular quarterback missing, share of yards missing) for one team, and marks the quarterback on his row."""
    qb = skill = 0.0
    if not use: return qb, skill
    lead = max(use, key=lambda u: u[1]); top = {u[0] for u in sorted(use, key=lambda u: -u[2])[:6]}
    for x in players:
        w = WEIGHT.get(x["status"], 0); k = person(x["player"]); hit = [u for u in use if person(u[0]) == k]
        if len(hit) != 1: continue
        if hit[0] is lead and lead[1] > QB_SHARE: x["starting_qb"] = True; qb = w * lead[1]
        elif hit[0][0] in top: skill += w * hit[0][2]
    return qb, skill


def shift(home: tuple[float, float], away: tuple[float, float]) -> tuple[float, float]:
    """Points to add to the home margin and to the total."""
    extra = sum(max(0.0, x[1] - USUAL) for x in (home, away))
    return QB_MARGIN * (away[0] - home[0]) + SKILL_MARGIN * (away[1] - home[1]), QB_TOTAL * (home[0] + away[0]) + SKILL_TOTAL * extra
