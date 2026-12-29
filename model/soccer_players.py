"""Soccer players rated from match lineups, and what missing regulars cost their club.

A regular is anyone who has played at least 35% of his club's matches this season. Before lineups are out, a man who sat
the last match or more is expected to sit again as often as such men really have. Once lineups are out, we use those.
Sizes: model/research/soccer_players.py (12,745 matches in six leagues; fitted on 2021-23, judged on 2024-26)."""
from __future__ import annotations
import json, time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path

BASE = "https://site.api.espn.com/apis/site/v2/sports/soccer/"
LEAGUES = ("eng.1", "esp.1", "ger.1", "ita.1", "fra.1", "usa.1")
SAT = (0., .5, .65, .75, .8, .9)    # chance he sits again after missing this many in a row
EXPECTED, KNOWN = .04, .07          # goals of margin for one every-match regular missing: expected to sit, or known to
BENCH = .88                         # named on the bench, so he may still come on
USUAL, MIN_GAMES, CAP, BUDGET, WINDOW = .35, 6, .6, 1200, 100 * 60
VERSION = "soccer_players_v1"


def group(pos: str) -> str:
    s = pos or ""
    if s in ("G", "GK"): return "G"
    if s.startswith(("CD", "LB", "RB", "D", "SW", "LWB", "RWB", "WB")) and not s.startswith("DM"): return "D"
    return "F" if s.startswith(("F", "CF", "ST", "LF", "RF", "S", "W", "LW", "RW", "AM")) else "M"


def season(slug: str, d: date) -> int:
    return d.year if slug == "usa.1" or d.month >= 8 else d.year - 1


def months(slug: str, today: date) -> list[str]:
    y = season(slug, today); m = date(y, 1 if slug == "usa.1" else 8, 1); out = []
    while m <= today: out.append(f"{m:%Y%m}"); m = (m + timedelta(days=32)).replace(day=1)
    return out


def lineup(payload: dict) -> dict[str, list[dict]]:
    """Every named man by club. Empty for a club without a full eleven."""
    out = {}
    for t in (payload or {}).get("rosters") or []:
        men = []
        for x in t.get("roster") or []:
            a = x.get("athlete") or {}; s = {k.get("name"): float(k.get("value") or 0) for k in x.get("stats") or []}
            if a.get("id"):
                sot = s.get("shotsOnTarget", 0.)
                men.append({"id": str(a["id"]), "name": a.get("displayName") or "", "k": group((x.get("position") or {}).get("abbreviation")), "st": bool(x.get("starter")), "sub": bool(x.get("subbedIn")),
                            "g": s.get("totalGoals", 0.), "a": s.get("goalAssists", 0.), "xg": sot * .3 + (s.get("totalShots", 0.) - sot) * .04})
        if sum(m["st"] for m in men) == 11: out[str((t.get("team") or {}).get("id"))] = men
    return out


def add(club: dict, men: list[dict]) -> None:
    """One finished match into a club's record. A man: [name, position, matches (a substitute counts .3), goals + .7 assists, chances, last match, starts]."""
    i = club["n"]; club["n"] = i + 1
    for m in men:
        if not (m["st"] or m["sub"]): continue
        v = club["men"].setdefault(m["id"], [m["name"], m["k"], 0., 0., 0., 0, 0])
        if m["st"] or not v[6]: v[1] = m["k"]
        v[0] = m["name"]; v[2] = round(v[2] + (1. if m["st"] else .3), 1); v[3] = round(v[3] + m["g"] + .7 * m["a"], 1); v[4] = round(v[4] + m["xg"], 2); v[5] = i; v[6] += m["st"]


def refresh(store: dict, today: date, get, budget: int = BUDGET) -> int:
    """Read lineups of matches finished since last time. get(url) returns parsed JSON or None."""
    leagues = store.setdefault("leagues", {}); jobs = []
    for slug in LEAGUES:
        y = season(slug, today); lg = leagues.get(slug)
        if not lg or lg.get("season") != y: lg = leagues[slug] = {"season": y, "done": [], "read": [], "clubs": {}}
        now = f"{today:%Y%m}"; jobs += [(slug, m) for m in months(slug, today) if m not in lg["read"] or m == now]
    if not jobs: return 0
    with ThreadPoolExecutor(8) as ex: boards = list(ex.map(lambda j: get(f"{BASE}{j[0]}/scoreboard?dates={j[1]}&limit=400"), jobs))
    want = []; short = set()
    for (slug, m), b in zip(jobs, boards):
        if not isinstance(b, dict) or "events" not in b: short.add((slug, m)); continue
        done = set(leagues[slug]["done"])
        for e in b["events"] or []:
            c = (e.get("competitions") or [{}])[0]
            if ((c.get("status") or {}).get("type") or {}).get("completed") and str(e.get("id")) not in done: want.append((e.get("date") or "", slug, m, str(e["id"])))
    want.sort(); short |= {(w[1], w[2]) for w in want[budget:]}; want = want[:budget]; n = 0
    with ThreadPoolExecutor(16) as ex: got = list(ex.map(lambda w: get(f"{BASE}{w[1]}/summary?event={w[3]}"), want))
    for (_, slug, m, eid), p in zip(want, got):
        lg = leagues[slug]
        if not p: short.add((slug, m)); continue
        men = lineup(p); lg["done"].append(eid); n += bool(men)
        for t, v in men.items(): add(lg["clubs"].setdefault(t, {"n": 0, "men": {}}), v)
    for slug, m in jobs:
        lg = leagues[slug]; old = m < f"{today - timedelta(days=4):%Y%m}"      # a month stays open a few days, for late results
        if old and (slug, m) not in short and m not in lg["read"]: lg["read"].append(m)
    return n


def club_of(store: dict, team_id: str, slug: str) -> dict | None:
    """His club's record, from its own league when this is a Champions League match."""
    ls = store.get("leagues") or {}
    for s in ([slug] if slug in ls else ls):
        c = (ls[s].get("clubs") or {}).get(str(team_id))
        if c and c["n"] >= MIN_GAMES: return c
    return None


def rating(v: list) -> float:
    """Goals plus chances a match, pulled towards his position's usual."""
    return (v[3] + v[4] + 5 * {"F": .55, "M": .3, "D": .13, "G": 0.}[v[1]]) / (v[2] + 5)


def missing(club: dict, named: list[dict] | None) -> tuple[float, list[dict]]:
    """How much weaker the club is, in goals, and who is missing."""
    n = club["n"]; here = {m["id"]: m["st"] for m in named or []}; out = []
    for pid, v in club["men"].items():
        part = v[2] / n
        if part < USUAL: continue
        sat = n - 1 - v[5]
        if named is not None: chance = 0. if here.get(pid) else BENCH if pid in here else 1.; size = KNOWN
        else: chance = SAT[min(sat, 5)]; size = EXPECTED
        if chance: out.append({"id": pid, "name": v[0], "pos": v[1], "share": round(part, 2), "sat": sat, "chance": chance, "bench": pid in here, "attack": round(rating(v), 2), "cost": round(size * part * chance, 3)})
    out.sort(key=lambda p: (-p["cost"], p["name"])); return min(CAP, sum(p["cost"] for p in out)), out


def said(men: list[dict], known: bool) -> str:
    if not men: return ""
    one = lambda p: p["name"] + (" (on the bench)" if p["bench"] else "" if known else f" (missed the last {p['sat']})" if p["sat"] > 1 else " (missed the last match)")
    more = len(men) - 5
    return ("Not starting: " if known else "May sit again: ") + ", ".join(one(p) for p in men[:5]) + (f" and {more} more" if more > 0 else "") + "."


def check(store: dict, match: dict, now: datetime, get) -> dict | None:
    """What missing regulars do to one coming match. None when we can't say for both clubs."""
    slug = match["league"]; ids = {s: str(match[s].get("team_id") or "") for s in ("home", "away")}; clubs = {s: club_of(store, t, slug) for s, t in ids.items()}
    if not all(clubs.values()) or match.get("completed"): return None
    wait = (match["start"] - now).total_seconds(); named = lineup(get(f"{BASE}{slug}/summary?event={match['event_id']}") or {}) if 0 < wait <= WINDOW else {}
    known = all(ids[s] in named for s in ids)
    if not known and slug not in LEAGUES: return None      # clubs rest men before European nights, so sitting out a league match says little
    cost, men = {}, {}
    for s in ids: cost[s], men[s] = missing(clubs[s], named[ids[s]] if known else None)
    return {"version": VERSION, "lineups": "confirmed" if known else "expected", "margin": round(cost["away"] - cost["home"], 3), "cost": {s: round(c, 3) for s, c in cost.items()},
            "players": {s: men[s][:8] for s in men}, "notes": {f"missing_{s}": {"text": said(men[s], known)} for s in men if men[s]}}


STRETCH = 1.15      # our goal margins sat too close to even: the real margin ran 1.08 (older half) and 1.14 (newer) times ours over 2,609 matches


def shifted(home: float, away: float, info: dict | None, stretch: float = STRETCH) -> tuple[float, float]:
    """Missing players, then the stretch. Half the change goes to each side: totals showed no effect in testing."""
    m = (home - away + float((info or {}).get("margin") or 0)) * stretch; t = home + away
    return max(.3, (t + m) / 2), max(.25, (t - m) / 2)


def load(path: Path) -> dict:
    try: d = json.loads(path.read_text())
    except (OSError, ValueError): d = {}
    return d if isinstance(d, dict) and d.get("version") == 1 else {"version": 1}


def save(store: dict, path: Path) -> None:
    path.write_text(json.dumps(store, separators=(",", ":"), ensure_ascii=False))


def getter(seconds: float = 90.):
    """Reads ESPN until the time is used up, so a slow site can't cost us the matches."""
    import requests
    s = requests.Session(); s.headers["User-Agent"] = "Mozilla/5.0"; end = time.monotonic() + seconds
    def get(u):
        for k in range(2):
            if time.monotonic() > end: return None
            try:
                r = s.get(u, timeout=12)
                if r.status_code == 200: return r.json()
                if r.status_code in (400, 404): return None
            except (requests.RequestException, ValueError): pass
            time.sleep(.5)
        return None
    return get
