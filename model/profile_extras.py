"""Display-only rosters and UFC fight histories from free ESPN feeds.

Published separately from the existing team pages, so a slow or failed extra feed cannot
replace those pages or change any projection. The published files are also the cache.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
import re
import threading
import time
import unicodedata
from collections import Counter, defaultdict, deque
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

SITE = "https://site.api.espn.com/apis/site/v2/sports"
CORE = "https://sports.core.api.espn.com/v2/sports"
ET = ZoneInfo("America/New_York")
PATHS = {
    "ncaab": "basketball/mens-college-basketball",
    "ncaaf": "football/college-football",
    "mlb": "baseball/mlb",
}
SOCCER = {
    "EPL": ("eng.1", "Premier League"),
    "La Liga": ("esp.1", "La Liga"),
    "Serie A": ("ita.1", "Serie A"),
    "Bundesliga": ("ger.1", "Bundesliga"),
    "Ligue 1": ("fra.1", "Ligue 1"),
    "MLS": ("usa.1", "MLS"),
    "UCL": ("uefa.champions", "Champions League"),
}
SOCCER_NAMES = {slug: name for slug, name in SOCCER.values()}
SPORTS = ("ufc", "ncaab", "ncaaf", "soccer", "mlb")
LIMIT = 10
FIGHTS = 5
ROSTER_TTL = 3 * 86400
FIGHT_TTL = 86400
RETRY = 6 * 3600
BUDGET = 22
MAX_TASKS = 260
SHARDS = 8


class OutOfTime(RuntimeError):
    pass


def load(path: Path) -> dict:
    try:
        d = json.loads(path.read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n")
    tmp.replace(path)


def shard(abbr: str) -> int:
    """Spread teams across small files so a phone only downloads the teams near the one it opens."""
    h = 0
    raw = str(abbr).encode("utf-16-le")
    for i in range(0, len(raw), 2):
        h = (h * 31 + int.from_bytes(raw[i:i + 2], "little")) % SHARDS
    return h


def shard_path(data_dir: Path, sport: str, i: int) -> Path:
    return data_dir / "teams" / "profiles" / f"{sport}-{i}.json"


def load_profiles(data_dir: Path, sport: str) -> dict:
    out = {"sport": sport, "teams": {}}
    for i in range(SHARDS):
        d = load(shard_path(data_dir, sport, i))
        out["teams"].update(d.get("teams") or {})
        if i == 0 and d.get("directory"):
            out["directory"] = d["directory"]
    return out


def save_profiles(data_dir: Path, sport: str, doc: dict) -> None:
    for i in range(SHARDS):
        d = {"sport": sport, "teams": {a: v for a, v in doc["teams"].items() if shard(a) == i}}
        if i == 0 and doc.get("directory"):
            d["directory"] = doc["directory"]
        path = shard_path(data_dir, sport, i)
        if (d["teams"] or d.get("directory") or path.exists()) and load(path) != d:
            save(path, d)


def key(s) -> str:
    s = unicodedata.normalize("NFD", str(s or ""))
    return re.sub(r"[^a-z0-9]", "", "".join(c for c in s if not unicodedata.combining(c)).lower())


def ref_id(obj, kind: str) -> str:
    ref = str((obj or {}).get("$ref") or "") if isinstance(obj, dict) else ""
    m = re.search(r"/" + re.escape(kind) + r"/(\d+)(?:[/?]|$)", ref)
    return m.group(1) if m else ""


def numeric(v):
    try:
        x = float(str(v).replace(",", ""))
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


class Fetcher:
    def __init__(self, budget: float = BUDGET, get=None):
        self.deadline = time.monotonic() + budget
        self.local = threading.local()
        self.lock = threading.Lock()
        self.memo: dict[str, Future] = {}
        self.custom = get
        self.requests = 0
        self.failures = 0

    def expired(self) -> bool:
        return time.monotonic() >= self.deadline

    def get(self, url: str, optional: bool = False) -> dict:
        if self.expired():
            raise OutOfTime("time budget reached")
        with self.lock:
            if self.failures >= 20:
                raise OutOfTime("ESPN is not responding")
            self.requests += 1
        try:
            if self.custom:
                data = self.custom(url)
            else:
                if not hasattr(self.local, "session"):
                    self.local.session = requests.Session()
                    self.local.session.headers.update({"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
                remaining = max(1.0, min(5.0, self.deadline - time.monotonic() + 1.0))
                r = self.local.session.get(url, timeout=remaining)
                if optional and r.status_code == 404:
                    return {}
                r.raise_for_status()
                data = r.json()
            if not isinstance(data, dict):
                raise ValueError("unexpected ESPN response")
            with self.lock:
                self.failures = 0
            return data
        except Exception:
            with self.lock:
                self.failures += 1
            raise

    def shared(self, url: str) -> dict:
        with self.lock:
            fut = self.memo.get(url)
            owner = fut is None
            if owner:
                fut = self.memo[url] = Future()
        if owner:
            try:
                fut.set_result(self.get(url))
            except Exception as e:
                fut.set_exception(e)
        return fut.result(timeout=12)


def directory(fetcher: Fetcher, sport: str, standings: list[dict], pages: dict) -> dict[str, str]:
    data = fetcher.get(f"{SITE}/{PATHS[sport]}/teams?limit=1000")
    teams = [x.get("team") or {} for s in data.get("sports") or [] for lg in s.get("leagues") or [] for x in lg.get("teams") or []]
    names, abbrs = defaultdict(set), defaultdict(set)
    for t in teams:
        tid = str(t.get("id") or "")
        if not tid.isdigit():
            continue
        if t.get("displayName"):
            names[key(t["displayName"])].add(tid)
        if t.get("abbreviation"):
            abbrs[str(t["abbreviation"])].add(tid)
    out = {}
    by_abbr = {str(t.get("abbr")): t for t in standings}
    for abbr in pages:
        t = by_abbr.get(abbr) or {}
        exact = names.get(key(t.get("name")), set()) if t.get("name") else set()
        if len(exact) == 1:
            out[abbr] = next(iter(exact))
        elif not exact and len(abbrs.get(abbr, set())) == 1:
            # Accept an abbreviation only when the school names also agree in part.
            tid = next(iter(abbrs[abbr]))
            candidate = next(x for x in teams if str(x.get("id")) == tid)
            a, b = key(t.get("name")), key(candidate.get("location") or candidate.get("displayName"))
            if a and b and (a.startswith(b) or b.startswith(a)):
                out[abbr] = tid
    return out


def flatten(roster: dict) -> list[dict]:
    out, seen = [], set()

    def walk(rows):
        for a in rows or []:
            if not isinstance(a, dict):
                continue
            if isinstance(a.get("items"), list):
                walk(a["items"])
                continue
            aid = str(a.get("id") or "")
            name = a.get("displayName") or a.get("fullName")
            if aid.isdigit() and name and aid not in seen:
                seen.add(aid)
                out.append(a)
    walk(roster.get("athletes"))
    return out


def compact(a: dict) -> dict:
    p = {"id": str(a["id"]), "name": str(a.get("displayName") or a.get("fullName"))}
    pos = a.get("position") or {}
    if isinstance(pos, dict) and (pos.get("abbreviation") or pos.get("name")):
        p["pos"] = str(pos.get("abbreviation") or pos.get("name"))
    if a.get("jersey") not in (None, ""):
        p["jersey"] = str(a["jersey"])
    exp = a.get("experience") or {}
    if isinstance(exp, dict) and exp.get("abbreviation"):
        p["class"] = str(exp["abbreviation"])
    head = (a.get("headshot") or {}).get("href") if isinstance(a.get("headshot"), dict) else None
    if head and str(head).startswith("https://a.espncdn.com/i/headshots/"):
        p["photo"] = 1
    return p


def fmt(v) -> str:
    x = numeric(v)
    if x is None:
        return str(v)
    return str(int(x)) if x == int(x) else f"{x:.1f}"


def leader_map(data: dict) -> dict[str, list[tuple[str, str, float]]]:
    out = {}
    for c in data.get("categories") or []:
        rows = []
        for x in c.get("leaders") or []:
            aid = ref_id(x.get("athlete"), "athletes")
            val = numeric(x.get("value"))
            if aid and val is not None:
                shown = x.get("displayValue")
                rows.append((aid, str(shown) if shown is not None else fmt(val), val))
        out[str(c.get("name"))] = rows
    return out


def select_leaders(sport: str, athletes: list[dict], leaders: dict) -> tuple[list[dict], bool]:
    roster = {str(a["id"]): a for a in athletes}
    values = {cat: {aid: (shown, val) for aid, shown, val in rows} for cat, rows in leaders.items()}
    chosen: list[str] = []

    def add(aid):
        if aid in roster and aid not in chosen and len(chosen) < LIMIT:
            chosen.append(aid)

    if sport == "ncaab":
        order = ["pointsPerGame", "minutesPerGame", "reboundsPerGame", "assistsPerGame"]
        for cat in order:
            for aid, _, val in leaders.get(cat, []):
                if val > 0:
                    add(aid)
    else:
        order = (["passingYards", "rushingYards", "receivingYards", "totalTackles", "sacks", "interceptions"]
                 if sport == "ncaaf" else ["homeRuns", "strikeouts", "OPS", "ERA", "RBIs", "wins", "saves", "stolenBases"])
        for i in range(30):
            for cat in order:
                rows = [r for r in leaders.get(cat, []) if r[0] in roster and r[2] > 0]
                if i < len(rows):
                    add(rows[i][0])
            if len(chosen) >= LIMIT:
                break
    ranked = bool(chosen)
    if not ranked:
        # No season statistics: show a spread of positions from the published roster.
        groups = defaultdict(deque)
        for a in athletes:
            pos = (a.get("position") or {}).get("abbreviation") or ""
            groups[pos].append(str(a["id"]))
        if sport == "ncaaf":
            preferred = ["QB", "RB", "WR", "TE", "LB", "CB", "S", "DB", "DE", "DL", "DT", "PK"]
            ordered = [p for p in preferred if p in groups] + [p for p in groups if p not in preferred]
            while len(chosen) < LIMIT and any(groups.values()):
                for p in ordered:
                    if groups[p]:
                        add(groups[p].popleft())
        else:
            for a in athletes:
                add(str(a["id"]))

    out = []
    for aid in chosen:
        p = compact(roster[aid])
        stats = []

        def stat(cat, label, always=False):
            v = values.get(cat, {}).get(aid)
            if v and (always or v[1] != 0):
                shown = v[0] if cat in ("avg", "OPS", "ERA") else fmt(v[1])
                stats.append(f"{shown} {label}" if label else shown)

        if sport == "ncaab":
            stat("pointsPerGame", "pts")
            stat("reboundsPerGame", "reb")
            stat("assistsPerGame", "ast")
        elif sport == "ncaaf":
            # Show the category in which this player ranks best among the team's leaders.
            options = []
            for cat, label in (("passingYards", "pass yds"), ("rushingYards", "rush yds"),
                               ("receivingYards", "rec yds"), ("totalTackles", "tackles"),
                               ("sacks", "sacks"), ("interceptions", "INT")):
                ids = [x[0] for x in leaders.get(cat, [])]
                if aid in ids and values[cat][aid][1] > 0:
                    options.append((ids.index(aid), cat, label))
            for _, cat, label in sorted(options)[:2]:
                stat(cat, label)
        elif sport == "mlb":
            if p.get("pos") in ("P", "SP", "RP", "CP") or ("ERA" in values and aid in values["ERA"] and aid not in values.get("homeRuns", {})):
                stat("ERA", "ERA", always=True)
                stat("strikeouts", "K")
                stat("wins", "W")
                stat("saves", "SV")
            else:
                stat("homeRuns", "HR")
                stat("RBIs", "RBI")
                stat("avg", "AVG", always=True)
        if stats:
            p["stats"] = " · ".join(stats)
        out.append(p)
    return out, ranked


def soccer_league(page: dict) -> str:
    comps = page.get("competitions") or {}
    for code, c in comps.items():
        if code in SOCCER and code != "UCL" and isinstance(c, dict) and "gp" in c:
            return SOCCER[code][0]
    league = str(page.get("league") or "")
    if league in SOCCER_NAMES and league != "uefa.champions":
        return league
    for g in reversed(page.get("games") or []):
        code = g[5] if len(g) > 5 else None
        if code in SOCCER and code != "UCL":
            return SOCCER[code][0]
    return league if league in SOCCER_NAMES else "uefa.champions"


def soccer_stats(a: dict) -> dict:
    out = {}
    for c in ((a.get("statistics") or {}).get("splits") or {}).get("categories") or []:
        for s in c.get("stats") or []:
            v = numeric(s.get("value", s.get("displayValue")))
            if v is not None:
                out[s.get("name")] = v
    return out


def select_soccer(athletes: list[dict]) -> tuple[list[dict], bool]:
    stats = {str(a["id"]): soccer_stats(a) for a in athletes}
    ranked = any("appearances" in s for s in stats.values())

    def score(a):
        s = stats[str(a["id"])]
        return (s.get("appearances", 0), s.get("totalGoals", 0) + s.get("goalAssists", 0), s.get("totalGoals", 0))

    ordered = sorted(athletes, key=score, reverse=True) if ranked else list(athletes)
    chosen = ordered[:LIMIT]
    if not ranked:
        # Offseason rosters may have no statistics. Include players from each position.
        groups = defaultdict(deque)
        for a in athletes:
            groups[(a.get("position") or {}).get("abbreviation") or ""].append(a)
        chosen = []
        while len(chosen) < LIMIT and any(groups.values()):
            for pos in ("F", "M", "D", "G", *[p for p in groups if p not in ("F", "M", "D", "G")]):
                if groups.get(pos) and len(chosen) < LIMIT:
                    chosen.append(groups[pos].popleft())
    is_gk = lambda a: (a.get("position") or {}).get("abbreviation") in ("G", "GK")
    if chosen and not any(is_gk(a) for a in chosen):
        gk = next((a for a in ordered if is_gk(a)), None)
        if gk is not None:
            if len(chosen) == LIMIT:
                chosen[-1] = gk
            else:
                chosen.append(gk)
    out = []
    for a in chosen:
        p = compact(a)
        s = stats[str(a["id"])]
        bits = []
        if "appearances" in s:
            bits.append(f'{fmt(s["appearances"])} apps')
        if is_gk(a):
            if "saves" in s:
                bits.append(f'{fmt(s["saves"])} saves')
        else:
            if "totalGoals" in s:
                bits.append(f'{fmt(s["totalGoals"])} ' + ("goal" if s["totalGoals"] == 1 else "goals"))
            if "goalAssists" in s:
                bits.append(f'{fmt(s["goalAssists"])} ' + ("assist" if s["goalAssists"] == 1 else "assists"))
        if bits:
            p["stats"] = " · ".join(bits)
        out.append(p)
    return out, ranked


def build_roster(fetcher: Fetcher, sport: str, tid: str, page: dict, season) -> dict:
    if sport == "soccer":
        league = soccer_league(page)
        roster = fetcher.get(f"{SITE}/soccer/{league}/teams/{tid}/roster")
        athletes = flatten(roster)
        if league == "uefa.champions":
            defaults = Counter()
            for a in athletes:
                ref = str((a.get("defaultLeague") or {}).get("$ref") or "")
                m = re.search(r"/leagues/([a-z0-9.]+)", ref)
                if m and m.group(1) in SOCCER_NAMES and m.group(1) != "uefa.champions":
                    defaults[m.group(1)] += 1
            if defaults:
                domestic = defaults.most_common(1)[0][0]
                try:
                    other = fetcher.get(f"{SITE}/soccer/{domestic}/teams/{tid}/roster")
                    if flatten(other):
                        roster, athletes, league = other, flatten(other), domestic
                except Exception:
                    pass
        check_team(roster, tid)
        if not athletes:
            raise ValueError("empty roster")
        players, ranked = select_soccer(athletes)
        out = {"id": tid, "players": players, "ranked": ranked, "competition": SOCCER_NAMES[league]}
        year = (roster.get("season") or {}).get("year")
        if year:
            out["season"] = year
        return out

    path = PATHS[sport]
    roster = fetcher.get(f"{SITE}/{path}/teams/{tid}/roster")
    check_team(roster, tid)
    athletes = flatten(roster)
    if not athletes:
        raise ValueError("empty roster")
    league = path.split("/")[1]
    partial = False
    leaders = {}
    if season:
        try:
            leaders = leader_map(fetcher.get(f"{CORE}/{path.split('/')[0]}/leagues/{league}/seasons/{int(season)}/types/2/teams/{tid}/leaders", optional=True))
        except Exception:
            partial = True
    if sport in ("ncaaf", "ncaab") and leaders:
        # ESPN's college roster feed sometimes omits active season leaders.
        known = {str(a["id"]) for a in athletes}
        cats = (["passingYards", "rushingYards", "receivingYards", "totalTackles", "sacks", "interceptions"]
                if sport == "ncaaf" else ["pointsPerGame", "reboundsPerGame", "assistsPerGame"])
        missing = []
        for cat in cats:
            for aid, _, val in leaders.get(cat, [])[:2]:
                if val > 0 and aid not in known and aid not in missing:
                    missing.append(aid)
        for aid in missing[:6]:
            try:
                a = fetcher.get(f"{CORE}/{path.split('/')[0]}/leagues/{league}/athletes/{aid}", optional=True)
                if str(a.get("id") or "") == aid and (a.get("displayName") or a.get("fullName")) and ref_id(a.get("team"), "teams") == str(tid) and a.get("active") is not False:
                    athletes.append(a)
            except Exception:
                partial = True
    players, ranked = select_leaders(sport, athletes, leaders)
    out = {"id": tid, "players": players, "ranked": ranked}
    if season:
        out["season"] = int(season)
    if partial:
        out["partial"] = True
    return out


def check_team(roster: dict, tid: str) -> None:
    actual = str((roster.get("team") or {}).get("id") or "")
    if actual and actual != str(tid):
        raise ValueError("ESPN returned a different team")


def parse_fight(event: dict, comp_id: str, aid: str, status: dict | None = None) -> dict | None:
    comp = next((c for c in event.get("competitions") or [] if str(c.get("id")) == str(comp_id)), None)
    if not comp:
        return None
    st = comp.get("status") or {}
    if not (st.get("type") or {}).get("completed"):
        return None
    competitors = comp.get("competitors") or []
    me = next((c for c in competitors if str(c.get("id")) == str(aid)), None)
    others = [c for c in competitors if str(c.get("id")) != str(aid)]
    if not me or len(others) != 1:
        return None
    opp = others[0]
    athlete = opp.get("athlete") or {}
    name = athlete.get("displayName") or athlete.get("fullName")
    raw = comp.get("date") or event.get("date")
    if not name or not raw:
        return None
    day = datetime.fromisoformat(str(raw).replace("Z", "+00:00")).astimezone(ET).date().isoformat()
    result = (status or {}).get("result") or {}
    method = str(result.get("displayName") or "")
    low = (str(result.get("name") or "") + " " + method).lower()
    if me.get("winner") is True and opp.get("winner") is not True:
        outcome = "W"
    elif opp.get("winner") is True and me.get("winner") is not True:
        outcome = "L"
    elif "no contest" in low or "no-contest" in low or "nocontest" in low:
        outcome = "NC"
    elif "draw" in low:
        outcome = "D"
    else:
        outcome = ""
    fight = {"id": str(comp_id), "event_id": str(event.get("id") or ""), "date": day,
             "opponent": str(name), "opponent_id": str(opp.get("id") or ""), "result": outcome}
    if event.get("name"):
        fight["event"] = str(event["name"])
    if method:
        fight["method"] = method
    if isinstance(st.get("period"), int) and st["period"] > 0:
        fight["round"] = st["period"]
    return fight


def build_fights(fetcher: Fetcher, aid: str, previous: dict) -> dict:
    log = fetcher.get(f"{CORE}/mma/leagues/ufc/athletes/{aid}/eventlog?limit=100")
    items = (log.get("events") or {}).get("items") or []
    saved = {str(f.get("id")): f for f in previous.get("fights") or []}
    fights, partial = [], False
    for item in items:
        if len(fights) >= FIGHTS:
            break
        if item.get("played") is False:
            continue
        eid, cid = ref_id(item.get("event"), "events"), ref_id(item.get("competition"), "competitions")
        if not eid or not cid:
            continue
        old = saved.get(cid)
        if old and old.get("method"):
            fights.append(old)
            continue
        try:
            event = fetcher.shared(f"{SITE}/mma/ufc/scoreboard/{eid}")
            fight = parse_fight(event, cid, aid)
            if not fight:
                continue
            try:
                status = fetcher.shared(f"{CORE}/mma/leagues/ufc/events/{eid}/competitions/{cid}/status")
                fight = parse_fight(event, cid, aid, status) or fight
            except Exception:
                partial = True
            fights.append(fight)
        except Exception:
            if old:
                fights.append(old)
            partial = True
            if fetcher.expired():
                break
    fights.sort(key=lambda f: f["date"], reverse=True)
    if not fights and items and partial:
        raise ValueError("fight history unavailable")
    out = {"id": aid, "fights": fights[:FIGHTS]}
    if partial:
        out["partial"] = True
    return out


def upcoming(data_dir: Path, dash: dict, now: datetime) -> dict[str, set]:
    out = {s: set() for s in SPORTS}
    docs = [dash, load(data_dir / "dashboard.json"), load(data_dir / "college_ahead.json"),
            load(data_dir / "soccer.json"), load(data_dir / "ufc.json")]
    college = load(data_dir / "college.json")
    docs += [college.get(s) or {} for s in ("ncaab", "ncaaf")]
    today = now.astimezone(ET).date()
    for d in docs:
        for part in ("slate", "cards", "upcoming", "games"):
            for g in d.get(part) or []:
                if not isinstance(g, dict):
                    continue
                sp = g.get("sport")
                if sp not in out or g.get("result"):
                    continue
                start = g.get("start_utc")
                if start:
                    try:
                        dt = datetime.fromisoformat(str(start).replace("Z", "+00:00"))
                        if dt < now - timedelta(hours=6) or dt > now + timedelta(days=35):
                            continue
                    except (ValueError, TypeError):
                        pass
                for side in ("away", "home"):
                    t = g.get(side) or {}
                    if isinstance(t, dict) and t.get("abbr"):
                        out[sp].add(str(t["abbr"]))
                if isinstance(g.get("matchup"), str) and " @ " in g["matchup"]:
                    out[sp].update(x.strip() for x in g["matchup"].split(" @ "))
    soccer = load(data_dir / "teams" / "soccer.json").get("teams") or {}
    for abbr, p in soccer.items():
        nxt = p.get("next") or {}
        try:
            dt = datetime.fromisoformat(str(nxt.get("date")).replace("Z", "+00:00"))
            if today <= dt.astimezone(ET).date() <= today + timedelta(days=7):
                out["soccer"].add(abbr)
        except (ValueError, TypeError):
            pass
    return out


def latest_finished(dash: dict, data_dir: Path) -> dict[str, int]:
    """Latest completed UFC fight on the board, so a new result refreshes that fighter."""
    out = {}
    state = load(data_dir / "ufc.json")
    for d in (dash, state):
        for part in ("slate", "recent", "cards"):
            for g in d.get(part) or []:
                if g.get("sport") != "ufc" or not g.get("result"):
                    continue
                try:
                    ts = int(datetime.fromisoformat(str(g["start_utc"]).replace("Z", "+00:00")).timestamp())
                except (KeyError, ValueError, TypeError):
                    continue
                for side in ("away", "home"):
                    aid = str((g.get(side) or {}).get("athlete_id") or "")
                    if aid:
                        out[aid] = max(out.get(aid, 0), ts)
    return out


def run(data_dir: Path, dash: dict, now: datetime | None = None, fetcher: Fetcher | None = None,
        max_tasks: int = MAX_TASKS, workers: int = 12) -> dict:
    now = now or datetime.now(timezone.utc)
    ts = int(now.timestamp())
    fetcher = fetcher or Fetcher()
    standings = load(data_dir / "teams.json").get("sports") or {}
    soon = upcoming(data_dir, dash, now)
    finished = latest_finished(dash, data_dir)
    docs, originals, pages, seasons, queues = {}, {}, {}, {}, {}

    # Resolve team directories in parallel; reuse the published mapping for a week.
    for sp in SPORTS:
        pages[sp] = load(data_dir / "teams" / f"{sp}.json")
        saved = load_profiles(data_dir, sp)
        docs[sp] = copy.deepcopy(saved)
        docs[sp].setdefault("teams", {})
        originals[sp] = saved
        seasons[sp] = pages[sp].get("season")

    def resolve(sp):
        d = docs[sp]
        teams = pages[sp].get("teams") or {}
        directory_doc = d.get("directory") or {}
        if sp == "ufc":
            return {a: str(p.get("athlete_id")) for a, p in teams.items() if str(p.get("athlete_id") or "").isdigit()}
        if sp == "soccer":
            return {a: str(p.get("team_id")) for a, p in teams.items() if str(p.get("team_id") or "").isdigit()}
        ids = dict(directory_doc.get("ids") or {})
        fresh = ts - int(directory_doc.get("checked_at") or 0) < 7 * 86400
        if teams and (not fresh or any(a not in ids for a in teams)) and ts >= int(directory_doc.get("retry_at") or 0):
            try:
                found = directory(fetcher, sp, (standings.get(sp) or {}).get("teams") or [], teams)
                ids.update(found)
                d["directory"] = {"checked_at": ts, "ids": ids}
                if any(a not in ids for a in teams):
                    # Unmatched schools should not cause a directory download every run.
                    d["directory"]["retry_at"] = ts + 86400
            except Exception as e:
                print(f"WARNING: no {sp} team directory: {e!r}")
                d["directory"] = {**directory_doc, "ids": ids, "retry_at": ts + RETRY}
        return {a: ids[a] for a in teams if a in ids}

    with ThreadPoolExecutor(max_workers=5) as pool:
        ids = dict(zip(SPORTS, pool.map(resolve, SPORTS)))

    for sp in SPORTS:
        d = docs[sp]
        teams = pages[sp].get("teams") or {}
        if teams:
            # Keep only teams and fighters that still have a published page.
            d["teams"] = {a: v for a, v in d["teams"].items() if a in teams}
        tasks = []
        for a, tid in ids[sp].items():
            old = d["teams"].get(a) or {}
            same = str(old.get("id") or "") == tid
            if not same:
                old = {}
            if ts < int(old.get("retry_at") or 0):
                continue
            checked = int(old.get("checked_at") or 0)
            has = bool(old.get("players") or old.get("fights"))
            ttl = FIGHT_TTL if sp == "ufc" else ROSTER_TTL
            changed_season = sp in PATHS and seasons[sp] and old.get("season") and int(old["season"]) != int(seasons[sp])
            new_fight = sp == "ufc" and finished.get(tid, 0) > checked
            if checked and ts - checked < ttl and not changed_season and not new_fight:
                continue
            priority = 0 if not checked else 2
            if a in soon[sp] or sp == "ufc" or new_fight:
                priority -= 1
            tasks.append((priority, checked, a, tid, old, has))
        tasks.sort(key=lambda x: (x[0], x[1]))
        queues[sp] = deque(tasks)

    # Interleave sports within each priority level.
    ordered = []
    for priority in (-1, 0, 1, 2):
        buckets = {sp: deque(t for t in queues[sp] if t[0] == priority) for sp in SPORTS}
        while any(buckets.values()):
            for sp in SPORTS:
                if buckets[sp]:
                    ordered.append((sp, buckets[sp].popleft()))
    ordered = ordered[:max_tasks]

    def work(job):
        sp, (_, _, a, tid, old, has) = job
        if fetcher.expired():
            raise OutOfTime("time budget reached")
        if sp == "ufc":
            return build_fights(fetcher, tid, old)
        return build_roster(fetcher, sp, tid, (pages[sp].get("teams") or {}).get(a) or {}, seasons[sp])

    counts = Counter()
    iterator = iter(ordered)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        pending = {}

        def fill():
            while len(pending) < workers and not fetcher.expired():
                job = next(iterator, None)
                if job is None:
                    break
                pending[pool.submit(work, job)] = job

        fill()
        while pending:
            done, _ = wait(pending, return_when=FIRST_COMPLETED)
            for fut in done:
                sp, (_, _, a, tid, old, has) = pending.pop(fut)
                target = docs[sp]["teams"]
                try:
                    result = fut.result()
                    partial = result.pop("partial", False)
                    if partial and has:
                        # Keep the last complete copy and try again later.
                        target[a] = {**old, "retry_at": ts + RETRY}
                    else:
                        result["checked_at"] = ts
                        if partial:
                            result["retry_at"] = ts + RETRY
                            # Force a refresh after the retry delay.
                            result["checked_at"] = ts - (FIGHT_TTL if sp == "ufc" else ROSTER_TTL) + RETRY
                        target[a] = result
                    counts[sp] += 1
                except OutOfTime:
                    continue
                except Exception:
                    target[a] = {**(old or {"id": tid}), "retry_at": ts + RETRY}
                    counts[sp + " failed"] += 1
            fill()

    for sp in SPORTS:
        if docs[sp] != originals[sp]:
            save_profiles(data_dir, sp, docs[sp])
    print(f"Profile extras: {dict(counts)}; {fetcher.requests} requests")
    return docs


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dashboard", type=Path, required=True)
    ap.add_argument("--data-dir", type=Path, required=True)
    a = ap.parse_args(argv)
    if os.environ.get("SPORTS_MODEL_OFFLINE") == "1":
        print("Profile extras: offline, keeping saved files")
        return
    run(a.data_dir, load(a.dashboard))


if __name__ == "__main__":
    main()
