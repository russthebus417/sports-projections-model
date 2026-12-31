"""Free Soccer (All Major Leagues) projections, 3-way Poisson model, and club pages.

Isolated from pro and college sports so soccer feed issues never affect the main slate.
Covers 7 major leagues: Premier League (EPL), La Liga, Serie A, Bundesliga, Ligue 1,
UEFA Champions League (UCL), and MLS.
Uses free public ESPN Soccer scoreboards/standings/odds and Action Network multi-book odds.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import statistics
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

import config
import dashboard
import how
import pregame
import soccer_players
import soccer_xg
def american_to_prob(price: float) -> float | None:
    if not finite(price) or price == 0:
        return None
    return (-price / (-price + 100.0)) if price < 0 else (100.0 / (price + 100.0))


def logit_mean(probs: list[float]) -> float:
    vals = [min(1.0 - 1e-6, max(1e-6, p)) for p in probs if finite(p)]
    if not vals:
        return 0.5
    avg = sum(math.log(p / (1.0 - p)) for p in vals) / len(vals)
    return 1.0 / (1.0 + math.exp(-avg))

SPORT = "soccer"
MODEL_VERSION = "soccer-dixon-coles-v1"
SOCCER_WEIGHT = 0.15
ET = ZoneInfo("America/New_York")
MAX_AGE = 6 * 3600
MAX_QUOTE_AGE_MIN = 90.0
CACHE_DIR = Path(__file__).resolve().parent / "storage" / "cache" / "soccer"
UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

LEAGUES = [
    {"slug": "eng.1", "code": "EPL", "name": "Premier League", "an": "epl", "home_xg": 1.54, "away_xg": 1.28},
    {"slug": "esp.1", "code": "La Liga", "name": "La Liga", "an": "laliga", "home_xg": 1.48, "away_xg": 1.12},
    {"slug": "ita.1", "code": "Serie A", "name": "Serie A", "an": "seriea", "home_xg": 1.44, "away_xg": 1.15},
    {"slug": "ger.1", "code": "Bundesliga", "name": "Bundesliga", "an": "bundesliga", "home_xg": 1.68, "away_xg": 1.34},
    {"slug": "fra.1", "code": "Ligue 1", "name": "Ligue 1", "an": "ligue1", "home_xg": 1.50, "away_xg": 1.18},
    {"slug": "uefa.champions", "code": "UCL", "name": "Champions League", "an": "championsleague", "home_xg": 1.65, "away_xg": 1.32},
    {"slug": "usa.1", "code": "MLS", "name": "MLS", "an": "mls", "home_xg": 1.65, "away_xg": 1.22},
]
LEAGUE_BY_SLUG = {lg["slug"]: lg for lg in LEAGUES}
LEAGUE_BY_AN = {lg["an"]: lg["slug"] for lg in LEAGUES}

ACTION_BOOKS = {
    15: "consensus",
    30: "caesars",
    68: "draftkings",
    69: "fanduel",
    75: "betmgm",
    71: "betrivers",
    123: "bet365",
}
ACTION_BOOK_IDS = "68,69,75,71,30,123,15"

BOOK_DISPLAY = {
    "draftkings": "DraftKings",
    "fanduel": "FanDuel",
    "betmgm": "BetMGM",
    "betrivers": "BetRivers",
    "caesars": "Caesars",
    "bet365": "bet365",
    "espnbet": "ESPN BET",
    "consensus": "Consensus",
}

# ESPN gives these clubs the same code as another club, which sent people to the wrong club's page.
CLUB_CODES = {"174": "ASM", "6851": "PFC", "6997": "SBR", "7318": "TFC", "2250": "SPO"}   # Monaco, Paris FC, Brest, Toronto, Sporting CP

PRIOR_GP = 8.0
DC_RHO = -0.08
MAX_GOALS = 8


def finite(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def when(s: str | None) -> datetime:
    if not s:
        return datetime.now(timezone.utc)
    return datetime.fromisoformat(str(s).replace("Z", "+00:00")).astimezone(timezone.utc)


def _offline() -> bool:
    return os.environ.get("SPORTS_MODEL_OFFLINE", "").strip().lower() in ("1", "true", "yes")


def fetch_json(url: str, ttl: int = 900, timeout: int = 12) -> dict | None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha1(url.encode("utf-8")).hexdigest()
    path = CACHE_DIR / f"{key}.json"
    if path.exists():
        age = datetime.now(timezone.utc).timestamp() - path.stat().st_mtime
        if age < ttl or _offline():
            try:
                return json.loads(path.read_text())
            except Exception:
                pass
    if _offline():
        return None
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        data = json.loads(raw)
        try:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, separators=(",", ":")))
            tmp.replace(path)
        except Exception:
            pass
        return data
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
        if path.exists():
            try:
                return json.loads(path.read_text())
            except Exception:
                pass
        return None


def norm_name(s: str) -> str:
    s = re.sub(r"\b(fc|cf|sc|afc|ac|as|us|ss|rc|cd|ud|sd|ca|sv|tsv|vfb|vfl|rb|fsv|bsc|fk|sk|bk|if|ogc|osc|aj|stade|sporting|real|club|de|la|el|los|las|le|les)\b", " ", str(s or "").lower())
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return s


def norm_book(name: str) -> str:
    n = re.sub(r"[^a-z0-9]+", "", str(name or "").lower())
    if "draftkings" in n:
        return "draftkings"
    if "fanduel" in n:
        return "fanduel"
    if "betmgm" in n or "mgm" in n:
        return "betmgm"
    if "caesar" in n:
        return "caesars"
    if "bet365" in n:
        return "bet365"
    if "espnbet" in n or "espn" in n:
        return "espnbet"
    return n or "consensus"


def book_label(book: str) -> str:
    return BOOK_DISPLAY.get(book, book.title())


def parse_american(val) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)) and math.isfinite(val):
        v = float(val)
        return v if abs(v) >= 100 else None
    s = str(val).strip().upper()
    if s in ("EV", "EVEN", "PK"):
        return 100.0
    m = re.match(r"^[+-]?\d+(?:\.\d+)?$", s)
    if not m:
        return None
    v = float(s)
    return v if abs(v) >= 100 else None


# ---------- Standings & Club Stats ----------
def parse_standings(data: dict | None, league: dict) -> dict[str, dict]:
    """Parse ESPN Soccer standings into a dict keyed by ESPN team ID."""
    clubs: dict[str, dict] = {}
    if not isinstance(data, dict):
        return clubs

    def _consume_entries(entries: list[dict], group_name: str = "") -> None:
        for ent in entries or []:
            team = ent.get("team") or {}
            tid = str(team.get("id") or "")
            if not tid:
                continue
            stats_map = {}
            for st in ent.get("stats") or []:
                name = st.get("name")
                val = st.get("value")
                if name and finite(val):
                    stats_map[name] = float(val)
            gp = int(round(stats_map.get("gamesPlayed", 0)))
            wins = int(round(stats_map.get("wins", 0)))
            draws = int(round(stats_map.get("ties", 0)))
            losses = int(round(stats_map.get("losses", 0)))
            gf = int(round(stats_map.get("pointsFor", 0)))
            ga = int(round(stats_map.get("pointsAgainst", 0)))
            gd = int(round(stats_map.get("pointDifferential", gf - ga)))
            pts = int(round(stats_map.get("points", wins * 3 + draws)))
            rank = int(round(stats_map.get("rank", 0))) or None
            ppg = round(pts / gp, 2) if gp > 0 else 0.0
            logos = team.get("logos") or []
            logo = logos[0].get("href", "") if logos and isinstance(logos[0], dict) else ""
            abbr = CLUB_CODES.get(tid) or str(team.get("abbreviation") or "").upper()
            if not abbr:
                abbr = re.sub(r"[^A-Z0-9]", "", str(team.get("displayName") or "CLB").upper())[:3] or "CLB"
            clubs[tid] = {
                "team_id": tid,
                "abbr": abbr,
                "name": str(team.get("displayName") or team.get("name") or abbr),
                "short_name": str(team.get("shortDisplayName") or team.get("name") or abbr),
                "logo": logo,
                "league": league["slug"],
                "league_code": league["code"],
                "league_name": league["name"],
                "group": group_name,
                "rank": rank,
                "gp": gp,
                "wins": wins,
                "draws": draws,
                "losses": losses,
                "gf": gf,
                "ga": ga,
                "gd": gd,
                "points": pts,
                "ppg": ppg,
                "record": f"{wins}-{draws}-{losses}" if gp > 0 else "",
            }

    for child in data.get("children") or []:
        gname = str(child.get("name") or "")
        st = child.get("standings") or {}
        _consume_entries(st.get("entries") or [], gname)
        for sub in child.get("children") or []:
            _consume_entries((sub.get("standings") or {}).get("entries") or [], str(sub.get("name") or gname))
    if not clubs and isinstance(data.get("standings"), dict):
        _consume_entries(data["standings"].get("entries") or [])
    return clubs


def fetch_all_standings() -> dict[str, dict[str, dict]]:
    """Fetch standings for all 7 major soccer leagues in parallel."""
    def _one(lg: dict) -> tuple[str, dict[str, dict]]:
        url = f"https://site.api.espn.com/apis/v2/sports/soccer/{lg['slug']}/standings"
        return lg["slug"], parse_standings(fetch_json(url, ttl=6 * 3600), lg)

    with ThreadPoolExecutor(max_workers=7) as pool:
        return dict(pool.map(_one, LEAGUES))


# ---------- Scoreboard & Inline Odds ----------
def _extract_espn_odds(comp: dict, now: datetime) -> list[dict]:
    """Extract 3-way moneyline, total, and spread quotes from ESPN competition.odds."""
    quotes = []
    for item in comp.get("odds") or []:
        if not isinstance(item, dict):
            continue
        prov = (item.get("provider") or {}).get("name") or "ESPN"
        book = norm_book(prov)
        hto = item.get("homeTeamOdds") or {}
        ato = item.get("awayTeamOdds") or {}
        dto = item.get("drawOdds") or {}
        h_ml = parse_american(hto.get("moneyLine"))
        a_ml = parse_american(ato.get("moneyLine"))
        d_ml = parse_american(dto.get("moneyLine"))
        ou = item.get("overUnder")
        over_p = parse_american(item.get("overOdds"))
        under_p = parse_american(item.get("underOdds"))
        spread = item.get("spread")
        h_sp = parse_american(hto.get("spreadOdds"))
        a_sp = parse_american(ato.get("spreadOdds"))
        q = {"book": book, "captured_at": now.isoformat(timespec="seconds")}
        if a_ml is not None and h_ml is not None and d_ml is not None:
            q["moneyline"] = {"away": a_ml, "draw": d_ml, "home": h_ml}
        if finite(ou):
            q["total"] = {
                "line": float(ou),
                "over": over_p if over_p is not None else -110.0,
                "under": under_p if under_p is not None else -110.0,
            }
        if finite(spread) and h_sp is not None and a_sp is not None:
            q["spread"] = {"line": float(spread), "away": a_sp, "home": h_sp}
        if len(q) > 2:
            quotes.append(q)
    return quotes


def parse_espn_events(data: dict | None, league: dict, clubs_by_id: dict[str, dict], now: datetime) -> list[dict]:
    """Parse ESPN Soccer scoreboard events into normalized match dicts."""
    if not isinstance(data, dict):
        return []
    matches = []
    for ev in data.get("events") or []:
        comps = ev.get("competitions") or []
        if not comps:
            continue
        comp = comps[0]
        competitors = comp.get("competitors") or []
        home_c = next((c for c in competitors if c.get("homeAway") == "home"), None)
        away_c = next((c for c in competitors if c.get("homeAway") == "away"), None)
        if not home_c or not away_c:
            continue

        st_type = (comp.get("status") or {}).get("type") or {}
        state = str(st_type.get("state") or "pre").lower()
        completed = bool(st_type.get("completed")) or state == "post"
        status_text = str(st_type.get("shortDetail") or st_type.get("description") or "Scheduled")

        def _side(c: dict) -> dict:
            t = c.get("team") or {}
            tid = str(t.get("id") or "")
            st = clubs_by_id.get(tid) or {}
            abbr = CLUB_CODES.get(tid) or str(t.get("abbreviation") or st.get("abbr") or "").upper()
            if not abbr:
                abbr = re.sub(r"[^A-Z0-9]", "", str(t.get("displayName") or "CLB").upper())[:3] or "CLB"
            rec = ""
            for r in c.get("records") or []:
                if r.get("type") == "total" and r.get("summary"):
                    rec = str(r["summary"])
                    break
            if not rec:
                rec = st.get("record") or ""
            return {
                "team_id": tid,
                "abbr": abbr,
                "name": str(t.get("displayName") or st.get("name") or abbr),
                "short_name": str(t.get("shortDisplayName") or st.get("short_name") or abbr),
                "logo": str(t.get("logo") or st.get("logo") or ""),
                "record": rec,
                "form": str(c.get("form") or ""),
                "rank": st.get("rank"),
                "points": st.get("points"),
                "gp": st.get("gp", 0),
                "wins": st.get("wins", 0),
                "draws": st.get("draws", 0),
                "losses": st.get("losses", 0),
                "gf": st.get("gf", 0),
                "ga": st.get("ga", 0),
                "gd": st.get("gd", 0),
                "ppg": st.get("ppg", 0.0),
            }

        away = _side(away_c)
        home = _side(home_c)
        result = None
        if completed:
            try:
                hs = int(float(home_c.get("score")))
                as_ = int(float(away_c.get("score")))
                winner = "home" if hs > as_ else ("away" if as_ > hs else "draw")
                result = {
                    "home_score": hs,
                    "away_score": as_,
                    "winner_side": winner,
                    "status": status_text,
                }
            except (TypeError, ValueError):
                result = None

        venue_obj = comp.get("venue") or {}
        venue = str(venue_obj.get("fullName") or "")
        broadcasts = comp.get("broadcasts") or []
        bcast = ""
        if broadcasts and isinstance(broadcasts[0], dict):
            names = broadcasts[0].get("names") or []
            if names:
                bcast = ", ".join(str(x) for x in names[:2])

        matches.append({
            "event_id": str(ev.get("id") or ""),
            "league": league["slug"],
            "league_code": league["code"],
            "league_name": league["name"],
            "start": when(ev.get("date") or comp.get("date")),
            "state": state,
            "completed": completed,
            "status": "Final" if completed else ("Live" if state == "in" else status_text),
            "away": away,
            "home": home,
            "result": result,
            "venue": venue,
            "broadcast": bcast,
            "espn_odds": _extract_espn_odds(comp, now),
        })
    return matches


def fetch_league_matches(league: dict, clubs_by_id: dict[str, dict], today: date, now: datetime) -> list[dict]:
    """Fetch upcoming (next 10 days) and recent completed matches for one league via ESPN calendar."""
    base_url = f"https://site.api.espn.com/apis/site/v2/sports/soccer/{league['slug']}/scoreboard"
    base = fetch_json(base_url, ttl=600)
    if not base:
        return []
    by_id: dict[str, dict] = {}
    for m in parse_espn_events(base, league, clubs_by_id, now):
        by_id[m["event_id"]] = m

    # Use league calendar to query only active matchdays (fast, zero wasted requests)
    raw_cal = (base.get("leagues") or [{}])[0].get("calendar") or []
    cal_dates = sorted({
        (c[:10] if isinstance(c, str) else str((c or {}).get("startDate") or "")[:10])
        for c in raw_cal
        if isinstance(c, str) or isinstance(c, dict)
    })
    cal_dates = [d for d in cal_dates if re.match(r"^\d{4}-\d{2}-\d{2}$", d)]

    today_s = today.isoformat()
    max_up = (today + timedelta(days=10)).isoformat()
    min_rec = (today - timedelta(days=10)).isoformat()

    upcoming_days = [d for d in cal_dates if today_s <= d <= max_up][:4]
    recent_days = [d for d in cal_dates if min_rec <= d < today_s][-2:]
    query_days = sorted(set(upcoming_days + recent_days))

    if query_days:
        def _day(ds: str) -> list[dict]:
            d_compact = ds.replace("-", "")
            data = fetch_json(f"{base_url}?dates={d_compact}", ttl=600 if ds >= today_s else 3600)
            return parse_espn_events(data, league, clubs_by_id, now)

        with ThreadPoolExecutor(max_workers=4) as pool:
            for ml in pool.map(_day, query_days):
                for m in ml:
                    by_id[m["event_id"]] = m

    return list(by_id.values())


# ---------- Action Network Multi-Book Soccer Odds ----------
def fetch_action_soccer(day: date) -> list[dict]:
    url = f"https://api.actionnetwork.com/web/v2/scoreboard/soccer?bookIds={ACTION_BOOK_IDS}&date={day.strftime('%Y%m%d')}"
    data = fetch_json(url, ttl=600, timeout=14)
    if not isinstance(data, dict):
        return []
    return data.get("games") or []


def parse_action_game_odds(game: dict, now: datetime) -> list[dict]:
    """Extract per-book 3-way moneyline, total, and spread quotes from an Action Network soccer game."""
    markets = game.get("markets") or {}
    quotes = []
    for bid_str, mwrap in markets.items():
        try:
            bid = int(bid_str)
        except (TypeError, ValueError):
            continue
        book = ACTION_BOOKS.get(bid)
        if not book:
            continue
        ev = (mwrap or {}).get("event") or {}
        q: dict = {"book": book, "captured_at": now.isoformat(timespec="seconds")}
        _upd = [x.get("updated_at") for k in ("moneyline", "total", "spread") for x in (ev.get(k) or []) if x.get("updated_at")]
        if _upd:
            q["updated_at"] = max(_upd)

        # 3-way moneyline
        ml_items = [x for x in (ev.get("moneyline") or []) if not x.get("is_live")]
        ml_map = {}
        for x in ml_items:
            side = str(x.get("side") or "").lower()
            odds = parse_american(x.get("odds"))
            if side in ("home", "away", "draw") and odds is not None:
                ml_map[side] = odds
        if {"home", "away", "draw"} <= set(ml_map):
            q["moneyline"] = ml_map

        # Goal total (main line: prefer non-alt, closest to 2.5)
        tot_items = [x for x in (ev.get("total") or []) if not x.get("is_live") and not x.get("is_alt_market")]
        by_val: dict[float, dict] = {}
        for x in tot_items:
            val = x.get("value")
            odds = parse_american(x.get("odds"))
            side = str(x.get("side") or "").lower()
            if finite(val) and odds is not None and side in ("over", "under"):
                by_val.setdefault(float(val), {})[side] = odds
        complete_tots = [(v, d) for v, d in by_val.items() if "over" in d and "under" in d]
        if complete_tots:
            val, d = min(complete_tots, key=lambda kv: abs(kv[0] - 2.5))
            q["total"] = {"line": val, "over": d["over"], "under": d["under"]}

        # Goal spread / handicap
        sp_items = [x for x in (ev.get("spread") or []) if not x.get("is_live") and not x.get("is_alt_market")]
        sp_home = None
        sp_away = None
        for x in sp_items:
            side = str(x.get("side") or "").lower()
            val = x.get("value")
            odds = parse_american(x.get("odds"))
            if finite(val) and odds is not None:
                if side == "home" and sp_home is None:
                    sp_home = (float(val), odds)
                elif side == "away" and sp_away is None:
                    sp_away = (float(val), odds)
        if sp_home and sp_away and abs(sp_home[0] + sp_away[0]) < 0.01:
            q["spread"] = {"line": sp_home[0], "home": sp_home[1], "away": sp_away[1]}

        if len(q) > 2:
            quotes.append(q)
    return quotes


def match_action_odds(match: dict, an_games: list[dict], now: datetime) -> list[dict]:
    """Match an ESPN soccer fixture to Action Network games by team names and kickoff proximity."""
    ha = norm_name(match["home"]["name"])
    aa = norm_name(match["away"]["name"])
    hs = norm_name(match["home"]["short_name"])
    as_ = norm_name(match["away"]["short_name"])
    start = match["start"]

    def _team_match(an_name: str, full: str, short: str) -> bool:
        n = norm_name(an_name)
        if not n:
            return False
        for target in (full, short):
            if not target:
                continue
            if n == target or n in target or target in n:
                return True
            nt, tt = set(n.split()), set(target.split())
            if nt and tt and (nt & tt):
                return True
        return False

    for g in an_games:
        gt = g.get("start_time")
        if gt:
            try:
                if abs((when(gt) - start).total_seconds()) > 18 * 3600:
                    continue
            except Exception:
                pass
        teams = {t.get("id"): t for t in (g.get("teams") or []) if isinstance(t, dict)}
        ht = teams.get(g.get("home_team_id")) or {}
        at = teams.get(g.get("away_team_id")) or {}
        h_name = ht.get("full_name") or ht.get("display_name") or ""
        a_name = at.get("full_name") or at.get("display_name") or ""
        if _team_match(h_name, ha, hs) and _team_match(a_name, aa, as_):
            return parse_action_game_odds(g, now)
    return []


# ---------- Poisson / Dixon-Coles Expected Goals Model ----------
def _poisson_pmf(k: int, lam: float) -> float:
    return math.exp(-lam) * (lam ** k) / math.factorial(k)


def _dc_tau(i: int, j: int, lam_h: float, lam_a: float, rho: float = DC_RHO) -> float:
    if i == 0 and j == 0:
        return max(0.01, 1.0 - lam_h * lam_a * rho)
    if i == 0 and j == 1:
        return max(0.01, 1.0 + lam_h * rho)
    if i == 1 and j == 0:
        return max(0.01, 1.0 + lam_a * rho)
    if i == 1 and j == 1:
        return max(0.01, 1.0 - rho)
    return 1.0


def score_matrix(lam_h: float, lam_a: float, rho: float = DC_RHO) -> list[list[float]]:
    """Compute normalized Dixon-Coles bivariate Poisson scoreline probability matrix."""
    ph = [_poisson_pmf(i, lam_h) for i in range(MAX_GOALS + 1)]
    pa = [_poisson_pmf(j, lam_a) for j in range(MAX_GOALS + 1)]
    grid = [
        [ph[i] * pa[j] * _dc_tau(i, j, lam_h, lam_a, rho) for j in range(MAX_GOALS + 1)]
        for i in range(MAX_GOALS + 1)
    ]
    z = sum(sum(row) for row in grid) or 1.0
    return [[p / z for p in row] for row in grid]


def goal_reasons(home: dict, away: dict, rated: dict | None, base: tuple, h: tuple, a: tuple, margin: float, total: float, out: dict | None = None, more: float = 0.0) -> dict | None:
    """The pieces of our margin and total, from whichever of the two methods made them."""
    gone = [("missing_home", -out["cost"]["home"]), ("missing_away", out["cost"]["away"])] if out else []
    if more: gone = gone + [("stretch", more)]
    try:
        if rated:
            w = rated.get("reasons")
            return {**how.finish(list(w["margin"]) + gone, margin), "total": how.finish_total(w["start"], w["total"], total)} if w else how.finish([("chances", margin - rated["home_edge"] - sum(v for _, v in gone)), ("home", rated["home_edge"])] + gone, margin)
        mid = sum(base) / 2; pick = lambda on, k, v: v if k in on else 1.0
        def goals(on):
            f = pick(on, "form_home", h[2]) / pick(on, "form_away", a[2]); b = base if "home" in on else (mid, mid)
            return (max(0.35, min(3.80, b[0] * pick(on, "attack_home", h[0]) * pick(on, "defense_away", a[1]) * math.sqrt(f))), max(0.25, min(3.40, b[1] * pick(on, "attack_away", a[0]) * pick(on, "defense_home", h[1]) / math.sqrt(f))))
        keys = ["home", "attack_home", "defense_home", "form_home", "attack_away", "defense_away", "form_away"]
        _, m = how.fair(lambda on: goals(on)[0] - goals(on)[1], keys); start, t = how.fair(lambda on: sum(goals(on)), keys); notes = {}
        for s, x in (("home", home), ("away", away)):
            n = float(x.get("gp") or 0)
            if n: notes.update({f"attack_{s}": how.said(f"{float(x.get('gf') or 0) / n:.2f} goals a match"), f"defense_{s}": how.said(f"{float(x.get('ga') or 0) / n:.2f} goals allowed a match"), f"form_{s}": how.said(f"{float(x.get('points') or 0) / n:.2f} points a match")})
        return {**how.finish(list(m) + gone, margin, notes), "total": how.finish_total(start, t, total)}
    except Exception as e:      # an explanation must never cost us the match
        print(f"WARNING: no soccer breakdown: {e!r}"); return None


def project_match(away: dict, home: dict, league: dict, rated: dict | None = None, out: dict | None = None) -> dict:
    """Score chances from soccer_xg.py's expected goals (rated) when we have them, or else from goals and standings."""
    base_h = float(league["home_xg"])
    base_a = float(league["away_xg"])
    lg_avg = (base_h + base_a) / 2.0

    def _rates(team: dict) -> tuple[float, float, float]:
        gp = float(team.get("gp") or 0)
        gf = float(team.get("gf") or 0)
        ga = float(team.get("ga") or 0)
        pts = float(team.get("points") or 0)
        att = ((gf + PRIOR_GP * lg_avg) / (gp + PRIOR_GP)) / lg_avg
        def_ = ((ga + PRIOR_GP * lg_avg) / (gp + PRIOR_GP)) / lg_avg
        # Shrinkage-weighted PPG relative to league neutral ~1.38 PPG
        ppg_s = (pts + PRIOR_GP * 1.38) / (gp + PRIOR_GP)
        form = max(0.86, min(1.16, 1.0 + (ppg_s - 1.38) * 0.12))
        return att, def_, form

    att_h, def_h, form_h = _rates(home)
    att_a, def_a, form_a = _rates(away)

    lam_h = max(0.35, min(3.80, base_h * att_h * def_a * math.sqrt(form_h / form_a)))
    lam_a = max(0.25, min(3.40, base_a * att_a * def_h * math.sqrt(form_a / form_h)))

    if rated:
        lam_h, lam_a = rated["home"], rated["away"]
    more = (lam_h - lam_a + (out["margin"] if out else 0.0)) * (soccer_players.STRETCH - 1) if rated else 0.0
    if out or rated:
        lam_h, lam_a = soccer_players.shifted(lam_h, lam_a, out, soccer_players.STRETCH if rated else 1.0)
    grid = score_matrix(lam_h, lam_a)
    p_home = sum(grid[i][j] for i in range(MAX_GOALS + 1) for j in range(MAX_GOALS + 1) if i > j)
    p_draw = sum(grid[i][i] for i in range(MAX_GOALS + 1))
    p_away = sum(grid[i][j] for i in range(MAX_GOALS + 1) for j in range(MAX_GOALS + 1) if i < j)

    # Round cleanly while guaranteeing exact sum = 1.0000
    r_home = round(p_home, 4)
    r_draw = round(p_draw, 4)
    r_away = round(1.0 - r_home - r_draw, 4)

    exp_h = round(sum(i * grid[i][j] for i in range(MAX_GOALS + 1) for j in range(MAX_GOALS + 1)), 2)
    exp_a = round(sum(j * grid[i][j] for i in range(MAX_GOALS + 1) for j in range(MAX_GOALS + 1)), 2)
    exp_tot = round(exp_h + exp_a, 2)
    exp_margin = round(exp_h - exp_a, 2)

    fav_label = (
        f"{home['name']} ({r_home * 100:.0f}%)"
        if r_home >= r_away and r_home >= r_draw
        else (f"{away['name']} ({r_away * 100:.0f}%)" if r_away >= r_draw else f"Draw ({r_draw * 100:.0f}%)")
    )
    drivers = [
        f"{'Our chances and goals rating' if rated else 'Dixon-Coles goals-based model'} projects {away['short_name']} {exp_a:.2f} – {home['short_name']} {exp_h:.2f} ({exp_tot:.2f} total goals).",
        f"3-way win chances: {away['abbr']} {r_away * 100:.0f}% · Draw {r_draw * 100:.0f}% · {home['abbr']} {r_home * 100:.0f}% (lean: {fav_label}).",
    ]
    if home.get("gp") and away.get("gp"):
        drivers.append(
            f"Season form: {away['abbr']} {away.get('record', '')} ({away.get('gf', 0)} GF / {away.get('ga', 0)} GA) at "
            f"{home['abbr']} {home.get('record', '')} ({home.get('gf', 0)} GF / {home.get('ga', 0)} GA)."
        )

    return {
        "home_score": exp_h,
        "away_score": exp_a,
        "margin_home": exp_margin,
        "total": exp_tot,
        "home_win_prob": r_home,
        "draw_prob": r_draw,
        "away_win_prob": r_away,
        "grid": grid,
        "drivers": drivers,
        "how": goal_reasons(home, away, rated, (base_h, base_a), (att_h, def_h, form_h), (att_a, def_a, form_a), exp_margin, exp_tot, out, more),
    }


def total_over_prob(grid: list[list[float]], line: float) -> float:
    """Conditional no-push Over probability from the Dixon-Coles scoreline grid."""
    over = 0.0
    under = 0.0
    for i, row in enumerate(grid):
        for j, p in enumerate(row):
            tot = i + j
            if tot > line + 1e-9:
                over += p
            elif tot < line - 1e-9:
                under += p
    denom = over + under
    if denom <= 0:
        return 0.5
    return round(max(0.03, min(0.97, over / denom)), 4)


def spread_home_prob(grid: list[list[float]], home_line: float) -> float:
    """Conditional no-push Home cover probability for handicap home_line."""
    cover = 0.0
    miss = 0.0
    for i, row in enumerate(grid):
        for j, p in enumerate(row):
            diff = (i - j) + home_line
            if diff > 1e-9:
                cover += p
            elif diff < -1e-9:
                miss += p
    denom = cover + miss
    if denom <= 0:
        return 0.5
    return round(max(0.03, min(0.97, cover / denom)), 4)


# ---------- Market Builders (3-Way Moneyline, Goal Total, Goal Spread) ----------
def _devig_3way(a_price: float, d_price: float, h_price: float) -> tuple[float, float, float] | None:
    qa = american_to_prob(a_price)
    qd = american_to_prob(d_price)
    qh = american_to_prob(h_price)
    if not (finite(qa) and finite(qd) and finite(qh)):
        return None
    z = qa + qd + qh
    if z <= 0:
        return None
    return qa / z, qd / z, qh / z


def _devig_2way(a_price: float, b_price: float) -> tuple[float, float] | None:
    qa = american_to_prob(a_price)
    qb = american_to_prob(b_price)
    if not (finite(qa) and finite(qb)):
        return None
    z = qa + qb
    if z <= 0:
        return None
    return qa / z, qb / z


def _better_price(p1: float | None, p2: float | None) -> bool:
    if p1 is None:
        return False
    if p2 is None:
        return True
    return p1 > p2


def _quote_staleness(q: dict, now: datetime) -> tuple[bool, float | None]:
    raw = q.get("updated_at") or q.get("captured_at")
    if not raw:
        return True, None
    try:
        ts = when(str(raw))
    except (ValueError, TypeError):
        return True, None
    age_min = max(0.0, (now - ts).total_seconds() / 60.0)
    return age_min > MAX_QUOTE_AGE_MIN, round(age_min, 1)


def build_markets(quotes: list[dict], away_abbr: str, home_abbr: str, proj: dict, now: datetime | None = None) -> list[dict]:
    """Build 3-way moneyline, goal total, and (when posted) goal spread markets."""
    # Deduplicate quotes by book, preserving preferred order
    by_book: dict[str, dict] = {}
    for q in quotes:
        b = q["book"]
        if b not in by_book:
            by_book[b] = dict(q)
        else:
            for k in ("moneyline", "total", "spread"):
                if k in q and k not in by_book[b]:
                    by_book[b][k] = q[k]
    # "Consensus" is an average, not a place to bet: use it only for a market no real sportsbook has posted
    posted = {k for b, q in by_book.items() if b != "consensus" for k in ("moneyline", "total", "spread") if q.get(k)}
    if "consensus" in by_book:
        for k in posted:
            by_book["consensus"].pop(k, None)
    deduped = list(by_book.values())
    ref_now = now or datetime.now(timezone.utc)

    markets = []

    # 1. 3-Way Moneyline (Always present)
    ml_books = []
    fair_trips = []
    best_a = best_d = best_h = None
    for q in deduped:
        ml = q.get("moneyline")
        if not ml:
            continue
        b = q["book"]
        lbl = book_label(b)
        is_stale, age_min = _quote_staleness(q, ref_now)
        ml_books.append({
            "book": lbl,
            "a": {"line": None, "price": ml["away"]},
            "d": {"line": None, "price": ml["draw"]},
            "b": {"line": None, "price": ml["home"]},
            "stale": is_stale,
            "quote_age_min": age_min,
        })
        dv = _devig_3way(ml["away"], ml["draw"], ml["home"])
        if dv:
            fair_trips.append((lbl, *dv))
        if best_a is None or _better_price(ml["away"], best_a["price"]):
            best_a = {"side": away_abbr, "book": b, "book_display": lbl, "line": None, "price": ml["away"]}
        if best_d is None or _better_price(ml["draw"], best_d["price"]):
            best_d = {"side": "DRAW", "book": b, "book_display": lbl, "line": None, "price": ml["draw"]}
        if best_h is None or _better_price(ml["home"], best_h["price"]):
            best_h = {"side": home_abbr, "book": b, "book_display": lbl, "line": None, "price": ml["home"]}

    # Consensus 3-way fair probabilities (prefer non-consensus books if available)
    real_trips = [t for t in fair_trips if t[0] != "Consensus"] or fair_trips
    fa = fd = fh = None
    if real_trips:
        ma = statistics.mean(t[1] for t in real_trips)
        md = statistics.mean(t[2] for t in real_trips)
        mh = statistics.mean(t[3] for t in real_trips)
        z = ma + md + mh
        fh = round(mh / z, 4)
        fd = round(md / z, 4)
        fa = round(1.0 - fh - fd, 4)

    markets.append({
        "market": "moneyline",
        "three_way": True,
        "side_labels": {"a": away_abbr, "d": "DRAW", "b": home_abbr},
        "model": {
            "line": None,
            "prob_a": proj["away_win_prob"],
            "prob_draw": proj["draw_prob"],
            "prob_b": proj["home_win_prob"],
            "proj_value": proj["home_win_prob"],
        },
        "market_informed": None,
        "consensus": {
            "line": None,
            "fair_prob_a": fa,
            "fair_prob_draw": fd,
            "fair_prob_b": fh,
            "n_books": len(real_trips),
            "books": [t[0] for t in real_trips],
        },
        "best": [x for x in (best_a, best_d, best_h) if x],
        "books": ml_books,
    })

    # 2. Goal Total (Over/Under)
    tot_books = []
    tot_rows = []
    best_over = best_under = None
    for q in deduped:
        t = q.get("total")
        if not t:
            continue
        b = q["book"]
        lbl = book_label(b)
        is_stale, age_min = _quote_staleness(q, ref_now)
        tot_books.append({
            "book": lbl,
            "a": {"line": t["line"], "price": t["over"]},
            "b": {"line": t["line"], "price": t["under"]},
            "stale": is_stale,
            "quote_age_min": age_min,
        })
        dv = _devig_2way(t["over"], t["under"])
        if dv:
            tot_rows.append((lbl, t["line"], dv[0]))
        if best_over is None or t["line"] < best_over["line"] or (t["line"] == best_over["line"] and _better_price(t["over"], best_over["price"])):
            best_over = {"side": "over", "book": b, "book_display": lbl, "line": t["line"], "price": t["over"]}
        if best_under is None or t["line"] > best_under["line"] or (t["line"] == best_under["line"] and _better_price(t["under"], best_under["price"])):
            best_under = {"side": "under", "book": b, "book_display": lbl, "line": t["line"], "price": t["under"]}

    real_tot = [r for r in tot_rows if r[0] != "Consensus"] or tot_rows
    tot_line = None
    tot_fair_over = None
    if real_tot:
        lines_list = [r[1] for r in real_tot]
        mid = statistics.median(lines_list)
        tot_line = min(set(lines_list), key=lambda x: (-lines_list.count(x), abs(x - mid), x))
        same = [r[2] for r in real_tot if r[1] == tot_line]
        tot_fair_over = round(logit_mean(same), 4) if same else None

    if tot_line is not None:
        over_p = total_over_prob(proj["grid"], tot_line)
        markets.append({
            "market": "total",
            "total_probability_order": "over_under",
            "side_labels": {"a": "over", "b": "under"},
            "model": {"line": proj["total"], "prob_a": over_p, "prob_b": round(1.0 - over_p, 4), "proj_value": proj["total"]},
            "market_informed": None,
            "consensus": {
                "line": tot_line,
                "fair_prob_a": tot_fair_over,
                "fair_prob_b": None if tot_fair_over is None else round(1.0 - tot_fair_over, 4),
                "n_books": len(real_tot),
                "books": [r[0] for r in real_tot],
            },
            "best": [x for x in (best_over, best_under) if x],
            "books": tot_books,
        })

    # 3. Goal Spread / Handicap (when posted by books)
    sp_books = []
    sp_rows = []
    best_sa = best_sh = None
    for q in deduped:
        s = q.get("spread")
        if not s:
            continue
        b = q["book"]
        lbl = book_label(b)
        hline = s["line"]
        aline = -hline
        is_stale, age_min = _quote_staleness(q, ref_now)
        sp_books.append({
            "book": lbl,
            "a": {"line": aline, "price": s["away"]},
            "b": {"line": hline, "price": s["home"]},
            "stale": is_stale,
            "quote_age_min": age_min,
        })
        dv = _devig_2way(s["away"], s["home"])
        if dv:
            sp_rows.append((lbl, hline, dv[0]))
        if best_sa is None or aline > best_sa["line"] or (aline == best_sa["line"] and _better_price(s["away"], best_sa["price"])):
            best_sa = {"side": away_abbr, "book": b, "book_display": lbl, "line": aline, "price": s["away"]}
        if best_sh is None or hline > best_sh["line"] or (hline == best_sh["line"] and _better_price(s["home"], best_sh["price"])):
            best_sh = {"side": home_abbr, "book": b, "book_display": lbl, "line": hline, "price": s["home"]}

    real_sp = [r for r in sp_rows if r[0] != "Consensus"] or sp_rows
    if real_sp:
        lines_list = [r[1] for r in real_sp]
        mid = statistics.median(lines_list)
        sp_line = min(set(lines_list), key=lambda x: (-lines_list.count(x), abs(x - mid), x))
        same = [r[2] for r in real_sp if r[1] == sp_line]
        sp_fair_a = round(logit_mean(same), 4) if same else None
        home_cov = spread_home_prob(proj["grid"], sp_line)
        markets.append({
            "market": "spread",
            "side_labels": {"a": away_abbr, "b": home_abbr},
            "model": {
                "line": round(-proj["margin_home"], 2),
                "prob_a": round(1.0 - home_cov, 4),
                "prob_b": home_cov,
                "proj_value": proj["margin_home"],
            },
            "market_informed": None,
            "consensus": {
                "line": sp_line,
                "fair_prob_a": sp_fair_a,
                "fair_prob_b": None if sp_fair_a is None else round(1.0 - sp_fair_a, 4),
                "n_books": len(real_sp),
                "books": [r[0] for r in real_sp],
            },
            "best": [x for x in (best_sa, best_sh) if x],
            "books": sp_books,
        })

    return markets


def goal_notes(versus: dict) -> dict:
    """The season numbers behind each piece of our margin."""
    m = {r[0]: r[1:] for r in versus.get("more") or []}; of = versus["of"]; out = {}
    for side, i in (("away", 0), ("home", 2)):
        for key, stat, text in (("attack", "Expected goals a match", "Makes {} expected goals a match"), ("defense", "Expected goals allowed", "Allows {} expected goals a match")):
            if stat in m: out[f"{key}_{side}"] = {"text": f"{text.format(m[stat][i])}, #{m[stat][i + 1]} of {of}."}
    for side, i in (("away", 0), ("home", 2)):
        for key, real, worth, text in (("finishing", "Goals a match", "Expected goals a match", "Scores {} a match from chances worth {}."), ("saves", "Goals allowed", "Expected goals allowed", "Allows {} a match from chances worth {}.")):
            if real in m and worth in m: out[f"{key}_{side}"] = {"text": text.format(m[real][i], m[worth][i])}
    return out


def build_card(match: dict, quotes: list[dict], now: datetime, ratings: soccer_xg.Ratings | None = None, out: dict | None = None) -> dict:
    """Build a dashboard-compatible Soccer fixture card."""
    league = LEAGUE_BY_SLUG[match["league"]]
    away, home = match["away"], match["home"]
    try:
        rated = ratings.expect(league["code"], home, away) if ratings else None
    except Exception as e:      # the standings model still works
        print(f"WARNING: soccer ratings failed for {away['name']} at {home['name']}: {e!r}")
        rated = None
    try:
        versus = ratings.versus(league["code"], home, away) if ratings else None
    except Exception as e:
        print(f"WARNING: no soccer matchup for {away['name']} at {home['name']}: {e!r}")
        versus = None
    proj = project_match(away, home, league, rated, out)
    if proj["how"] and rated and versus:
        proj["how"]["notes"] = goal_notes(versus)
    if proj["how"] and out:
        proj["how"]["notes"] = {**(proj["how"].get("notes") or {}), **out["notes"]}
    mkts = build_markets(quotes, away["abbr"], home["abbr"], proj)
    has_odds = any(bool(m.get("books")) for m in mkts)
    dq = "missing_odds" if not has_odds else "degraded" if not rated else "good"

    def _side_obj(t: dict) -> dict:
        return {
            "abbr": t["abbr"],
            "name": t["name"],
            "short_name": t.get("short_name") or t["name"],
            "team_id": t.get("team_id") or "",
            "logo": t.get("logo") or "",
            "record": t.get("record") or "",
            "form": t.get("form") or "",
            "rank": t.get("rank"),
            "points": t.get("points"),
            "gp": t.get("gp", 0),
            "gf": t.get("gf", 0),
            "ga": t.get("ga", 0),
            "gd": t.get("gd", 0),
            "ppg": t.get("ppg", 0.0),
        }

    return {
        "sport": SPORT,
        "event_id": match["event_id"],
        "snapshot_id": f"soccer_{match['event_id']}_{int(now.timestamp())}",
        "snapshot_captured_at": now.isoformat(timespec="seconds"),
        "model_version": soccer_xg.VERSION if rated else MODEL_VERSION,
        **({"how": proj["how"]} if proj["how"] else {}),
        **({"matchup": versus} if versus else {}),
        "total_probability_order": "over_under",
        "away": _side_obj(away),
        "home": _side_obj(home),
        "start_time_et": dashboard._fmt_start(match["start"].isoformat()),
        "start_utc": match["start"].isoformat(timespec="seconds"),
        "status": match["status"],
        "game_state": match.get("state"),
        "result": match["result"],
        "data_quality_badge": dq,
        "data_quality_reasons": ["soccer_xg_rating_unavailable"] if not rated else [],
        **({"soccer_players": {k: v for k, v in out.items() if k != "notes"}} if out else {}),
        "availability_coverage": {"status": "partial", "detail": "Starting lineups are out, and our number counts each regular who isn't starting." if out["lineups"] == "confirmed" else "Lineups aren't out yet. Our number counts regulars who missed their club's last match or more, by how often such players sit again. Injury reports aren't read."}
        if out else {"status": "not_modeled", "detail": "Individual injuries, suspensions and confirmed lineups are not included in the soccer rating."},
        "top_tier": "none",
        "model_weight": {"spread": SOCCER_WEIGHT, "total": SOCCER_WEIGHT, "moneyline": SOCCER_WEIGHT},
        "proj": {
            "home_score": proj["home_score"],
            "away_score": proj["away_score"],
            "margin_home": proj["margin_home"],
            "total": proj["total"],
            "home_win_prob": proj["home_win_prob"],
            "draw_prob": proj["draw_prob"],
            "away_win_prob": proj["away_win_prob"],
        },
        "soccer": {
            "league": league["slug"],
            "league_code": league["code"],
            "league_name": league["name"],
            "venue": match.get("venue") or "",
            "broadcast": match.get("broadcast") or "",
        },
        "markets": mkts,
        "drivers": proj["drivers"],
        "context_chips": [
            {"kind": "info", "text": f"{league['code']} · {league['name']}"},
            {"kind": "availability", "text": "Lineups in: missing regulars counted" if out["lineups"] == "confirmed" else "Regulars who sat recently counted; lineups not out"} if out else {"kind": "availability", "tone": "warn", "text": "Lineups and injuries not modeled"},
            *([{"kind": "info", "text": match["venue"]}] if match.get("venue") else []),
        ],
        "alerts": [],
        "suspects": [],
    }


# ---------- Club Profile Pages (teams/soccer.json & teams.json) ----------

def _month_keys(today: date) -> list[str]:
    """Previous, current, and next YYYYMM strings."""
    y, m = today.year, today.month
    prev_y, prev_m = (y - 1, 12) if m == 1 else (y, m - 1)
    next_y, next_m = (y + 1, 1) if m == 12 else (y, m + 1)
    return [f"{prev_y:04d}{prev_m:02d}", f"{y:04d}{m:02d}", f"{next_y:04d}{next_m:02d}"]


def _parse_schedule_event(ev: dict, league: dict) -> dict | None:
    eid = str(ev.get("id") or "")
    comps = ev.get("competitions") or []
    if not eid or not comps:
        return None
    comp = comps[0]
    kickoff = ev.get("date") or comp.get("date") or ""
    if not kickoff:
        return None
    st_type = (comp.get("status") or {}).get("type") or {}
    state = str(st_type.get("state") or "").lower()
    completed = bool(st_type.get("completed")) or state == "post"
    venue = ((comp.get("venue") or {}).get("fullName") or "").strip()
    time_valid = bool(comp.get("timeValid", True))
    competitors = []
    for c in comp.get("competitors") or []:
        tm = c.get("team") or {}
        tid = str(tm.get("id") or "")
        if not tid:
            continue
        raw_sc = c.get("score")
        sc_val = None
        if isinstance(raw_sc, dict):
            raw_sc = raw_sc.get("value")
        try:
            if raw_sc is not None and str(raw_sc).strip() != "":
                sc_val = int(float(raw_sc))
        except (TypeError, ValueError):
            sc_val = None
        competitors.append({
            "home_away": str(c.get("homeAway") or "").lower(),
            "team_id": tid,
            "abbr": str(tm.get("abbreviation") or "").upper(),
            "name": str(tm.get("displayName") or ""),
            "short_name": str(tm.get("shortDisplayName") or tm.get("displayName") or ""),
            "score": sc_val,
            "winner": bool(c.get("winner")),
            "shootout_score": c.get("shootoutScore"),
            "form": str(c.get("form") or "").strip().upper(),
        })
    if len(competitors) < 2:
        return None
    return {
        "id": eid,
        "date": kickoff,
        "time_valid": time_valid,
        "venue": venue,
        "state": state,
        "completed": completed,
        "league": league["slug"],
        "league_code": league["code"],
        "league_name": league["name"],
        "competitors": competitors,
    }


def fetch_club_schedules(today: date, now: datetime, cache_dir: Path | None = None) -> list[dict]:
    """Fetch previous, current, and next month across all 7 leagues for club form and next fixture."""
    if _offline():
        return []
    months = _month_keys(today)
    cur_ym = months[1]
    seen: dict[str, dict] = {}
    for lg in LEAGUES:
        slug = lg["slug"]
        for ym in months:
            raw = None
            cache_file = (cache_dir / f"soccer_month_{slug}_{ym}.json") if (cache_dir and ym < cur_ym) else None
            if cache_file and cache_file.exists():
                try:
                    raw = json.loads(cache_file.read_text())
                except Exception:
                    raw = None
            if raw is None:
                url = f"https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/scoreboard?dates={ym}&limit=1000"
                raw = fetch_json(url, ttl=3600, timeout=15)
                if raw and cache_file:
                    try:
                        cache_file.parent.mkdir(parents=True, exist_ok=True)
                        cache_file.write_text(json.dumps(raw, ensure_ascii=False))
                    except Exception:
                        pass
            if not raw:
                continue
            for ev in raw.get("events") or []:
                parsed = _parse_schedule_event(ev, lg)
                if parsed and parsed["id"] not in seen:
                    seen[parsed["id"]] = parsed
    return list(seen.values())


def build_club_pages(
    cards: list[dict],
    standings_by_league: dict[str, dict[str, dict]],
    now: datetime,
    schedule_events: list[dict] | None = None,
) -> tuple[list[dict], dict]:
    """Build teams.json['sports']['soccer']['teams'] and teams/soccer.json."""
    clubs: dict[str, dict] = {}
    id_to_key: dict[str, str] = {}

    # Seed from all 7 leagues' standings first
    for lg in LEAGUES:
        st_map = standings_by_league.get(lg["slug"]) or {}
        for tid, st in st_map.items():
            abbr = st["abbr"]
            key = abbr
            if key in clubs and clubs[key].get("team_id") != tid:
                # Disambiguate rare cross-league abbreviation collisions cleanly
                key = f"{abbr}-{lg['code'].replace(' ', '')[:3].upper()}"
            id_to_key[tid] = key
            clubs[key] = {
                "abbr": key,
                "display_abbr": abbr,
                "team_id": tid,
                "name": st["name"],
                "short": st["short_name"],
                "logo": st["logo"],
                "league": st["league"],
                "league_code": st["league_code"],
                "league_name": st["league_name"],
                "record": st["record"],
                "rank": st["rank"],
                "gp": st["gp"],
                "wins": st["wins"],
                "draws": st["draws"],
                "losses": st["losses"],
                "gf": st["gf"],
                "ga": st["ga"],
                "gd": st["gd"],
                "points": st["points"],
                "ppg": st["ppg"],
                "games": [],
            }

    # Attach match logs from cards (and add any clubs not in standings)
    for c in cards:
        day = when(c.get("start_utc")).astimezone(ET).date().isoformat()
        res = c.get("result")
        sc = c.get("soccer") or {}
        for side, opp_side in (("away", "home"), ("home", "away")):
            t = c.get(side) or {}
            opp = c.get(opp_side) or {}
            tid = str(t.get("team_id") or "")
            key = id_to_key.get(tid) or t.get("abbr")
            if not key:
                continue
            entry = clubs.setdefault(key, {
                "abbr": key,
                "display_abbr": t.get("abbr") or key,
                "team_id": tid,
                "name": t.get("name") or key,
                "short": t.get("short_name") or t.get("name") or key,
                "logo": t.get("logo") or "",
                "league": sc.get("league") or "",
                "league_code": sc.get("league_code") or "Soccer",
                "league_name": sc.get("league_name") or "Soccer",
                "record": t.get("record") or "",
                "rank": t.get("rank"),
                "gp": t.get("gp", 0),
                "wins": 0,
                "draws": 0,
                "losses": 0,
                "gf": t.get("gf", 0),
                "ga": t.get("ga", 0),
                "gd": t.get("gd", 0),
                "points": t.get("points") or 0,
                "ppg": t.get("ppg") or 0.0,
                "games": [],
            })
            if not entry.get("logo") and t.get("logo"):
                entry["logo"] = t["logo"]
            if res and finite(res.get("home_score")) and finite(res.get("away_score")):
                my_s = int(res["home_score"]) if side == "home" else int(res["away_score"])
                op_s = int(res["away_score"]) if side == "home" else int(res["home_score"])
                entry["games"].append([
                    day,
                    opp.get("abbr") or "",
                    1 if side == "home" else 0,
                    my_s,
                    op_s,
                    sc.get("league_code") or "",
                ])

    # Attach completed match logs, ESPN form, and earliest upcoming fixture from monthly schedules
    upcoming_by_key: dict[str, tuple[str, dict]] = {}
    cutoff = now - timedelta(hours=2)
    for ev in schedule_events or []:
        try:
            ko = when(ev.get("date"))
        except Exception:
            continue
        day = ko.astimezone(ET).date().isoformat()
        comps = ev.get("competitors") or []
        home_c = next((c for c in comps if c.get("home_away") == "home"), comps[0] if comps else None)
        away_c = next((c for c in comps if c.get("home_away") == "away"), comps[1] if len(comps) > 1 else None)
        if not home_c or not away_c:
            continue
        for me_c, opp_c, is_home in ((home_c, away_c, 1), (away_c, home_c, 0)):
            key = id_to_key.get(str(me_c.get("team_id") or ""))
            if not key or key not in clubs:
                continue
            opp_key = id_to_key.get(str(opp_c.get("team_id") or "")) or opp_c.get("abbr") or ""
            entry = clubs[key]
            if me_c.get("form") and not entry.get("form"):
                entry["form"] = me_c["form"]
            if ev.get("completed") and me_c.get("score") is not None and opp_c.get("score") is not None:
                entry["games"].append([
                    day,
                    opp_key,
                    is_home,
                    int(me_c["score"]),
                    int(opp_c["score"]),
                    ev.get("league_code") or "",
                ])
            elif ev.get("state") == "pre" and ko >= cutoff:
                iso_ko = ko.isoformat()
                prev = upcoming_by_key.get(key)
                if prev is None or iso_ko < prev[0]:
                    upcoming_by_key[key] = (iso_ko, {
                        "date": ev.get("date") or iso_ko,
                        "time_valid": bool(ev.get("time_valid", True)),
                        "home": is_home,
                        "opp_abbr": opp_key,
                        "opp_name": opp_c.get("short_name") or opp_c.get("name") or opp_key,
                        "league_code": ev.get("league_code") or "",
                        "venue": ev.get("venue") or "",
                    })

    summary_list = []
    pages_by_abbr = {}
    for key in sorted(clubs, key=lambda k: (clubs[k].get("league_code") or "", -(clubs[k].get("points") or 0), clubs[k].get("name") or "")):
        e = clubs[key]
        # Deduplicate game logs and keep last 10
        seen_g = set()
        dedup_g = []
        for g in sorted(e["games"], key=lambda x: x[0]):
            gk = (g[0], g[1], g[2])
            if gk not in seen_g:
                seen_g.add(gk)
                dedup_g.append(g)
        e["games"] = dedup_g[-10:]
        # Keep every competition's standings; the club page opens on its domestic league.
        competitions = {}
        for lg in LEAGUES:
            st = (standings_by_league.get(lg["slug"]) or {}).get(str(e.get("team_id") or ""))
            league_games = [g for g in dedup_g if g[5] == lg["code"]]
            if st is None and not league_games:
                continue
            comp = {"league": lg["slug"], "league_code": lg["code"], "league_name": lg["name"],
                    "games": league_games[-10:]}
            if st is not None:
                for field in ("record", "rank", "gp", "wins", "draws", "losses", "gf", "ga", "gd", "points", "ppg"):
                    comp[field] = st.get(field)
            competitions[lg["code"]] = comp
        e["competitions"] = competitions
        if dedup_g:
            e["form"] = "".join("W" if g[3] > g[4] else "D" if g[3] == g[4] else "L" for g in dedup_g[-5:])
        else:
            e.setdefault("form", "")
        e["next"] = upcoming_by_key[key][1] if key in upcoming_by_key else None
        summary_list.append({
            "abbr": key,
            "name": e["name"],
            "short": e["short"],
            "logo": e["logo"],
            "league_code": e["league_code"],
            "league_name": e["league_name"],
            "record": e["record"],
            "rank": e["rank"],
            "gp": e["gp"],
            "w": e["wins"],
            "d": e["draws"],
            "l": e["losses"],
            "gf": e["gf"],
            "ga": e["ga"],
            "gd": e["gd"],
            "pts": e["points"],
            "ppg": e["ppg"],
        })
        domestic = next((c for code, c in competitions.items() if code != "UCL" and "gp" in c), None)
        if domestic and e["league_code"] == "UCL":
            summary_list[-1].update({
                "league_code": domestic["league_code"], "league_name": domestic["league_name"],
                "record": domestic["record"], "rank": domestic["rank"], "gp": domestic["gp"],
                "w": domestic["wins"], "d": domestic["draws"], "l": domestic["losses"],
                "gf": domestic["gf"], "ga": domestic["ga"], "gd": domestic["gd"],
                "pts": domestic["points"], "ppg": domestic["ppg"],
            })
        pages_by_abbr[key] = e

    return summary_list, {
        "sport": SPORT,
        "generated_at": now.isoformat(timespec="seconds"),
        "teams": pages_by_abbr,
    }


def write_json(path: Path, obj: dict, indent=None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, allow_nan=False, indent=indent) + "\n")
    tmp.replace(path)


def merge(dash: dict, slate_cards: list[dict], recent_cards: list[dict], upcoming_list: list[dict]) -> dict:
    """Merge Soccer slate, recent completed matches, and upcoming fixtures into dashboard.json."""
    dash["slate"] = sorted(
        [g for g in (dash.get("slate") or []) if g.get("sport") != SPORT] + list(slate_cards),
        key=lambda g: (g.get("start_utc") or "", (g.get("soccer") or {}).get("league_code", "")),
    )
    dash["recent"] = sorted(
        [g for g in (dash.get("recent") or []) if g.get("sport") != SPORT] + list(recent_cards),
        key=lambda g: g.get("start_utc") or "",
        reverse=True,
    )
    dash["upcoming"] = [u for u in (dash.get("upcoming") or []) if u.get("sport") != SPORT] + list(upcoming_list)
    sports = list((dash.get("meta") or {}).get("sports") or [])
    if SPORT not in sports:
        sports.append(SPORT)
    dash.setdefault("meta", {})["sports"] = sports
    dash["meta"].setdefault("model_versions", {})[SPORT] = {
        "champion": MODEL_VERSION,
        "challengers": [],
    }
    return dash


def run_update(dash: dict, state: dict, today: date, now: datetime, ratings: soccer_xg.Ratings | None = None, absent=None) -> tuple[dict, dict]:
    """Fetch all 7 major soccer leagues, attach multi-book odds, project, and merge."""
    standings_by_league = fetch_all_standings()

    with ThreadPoolExecutor(max_workers=7) as pool:
        league_lists = list(pool.map(
            lambda lg: fetch_league_matches(lg, standings_by_league.get(lg["slug"]) or {}, today, now),
            LEAGUES,
        ))
    all_matches = [m for ml in league_lists for m in ml]

    # Split into slate (upcoming / live / today's completed matches) and recent (older completed)
    today_et = today
    slate_matches = []
    recent_matches = []
    for m in all_matches:
        et_day = m["start"].astimezone(ET).date()
        if not m["completed"] or et_day == today_et:
            # Keep matches within the next 10 days on the active slate
            if et_day <= today_et + timedelta(days=10):
                slate_matches.append(m)
        else:
            recent_matches.append(m)

    # Sort and cap recent completed matches to the 28 most recent across leagues
    recent_matches.sort(key=lambda m: m["start"], reverse=True)
    recent_matches = recent_matches[:28]

    # Fetch Action Network multi-book odds for unique ET dates of slate matches
    an_dates = sorted({m["start"].astimezone(ET).date() for m in slate_matches})
    an_by_date: dict[date, list[dict]] = {}
    if an_dates and not config.standalone_predictions():
        with ThreadPoolExecutor(max_workers=4) as pool:
            for d, games in zip(an_dates, pool.map(fetch_action_soccer, an_dates)):
                an_by_date[d] = games

    def _build_with_odds(m: dict) -> dict:
        et_day = m["start"].astimezone(ET).date()
        an_pool = an_by_date.get(et_day, []) + an_by_date.get(et_day + timedelta(days=1), [])
        an_quotes = match_action_odds(m, an_pool, now) if an_pool else []
        quotes = [] if config.standalone_predictions() else an_quotes + list(m.get("espn_odds") or [])
        out = None
        try:
            out = absent(m) if absent else None
        except Exception as e:      # our number still works without it
            print(f"WARNING: no missing players for {m['event_id']}: {e!r}")
        return build_card(m, quotes, now, ratings, out)

    slate_cards = [_build_with_odds(m) for m in slate_matches]
    recent_cards = [build_card(m, [] if config.standalone_predictions() else list(m.get("espn_odds") or []), now) for m in recent_matches]

    # Once a match starts, keep the last card made before it
    prior_by_id = {
        c["event_id"]: c
        for c in (state.get("cards") or []) + (state.get("recent") or [])
        if c.get("event_id")
    }
    slate_cards = [pregame.lock(c, prior_by_id.get(c["event_id"]), now) for c in slate_cards]
    recent_cards = [pregame.lock(c, prior_by_id.get(c["event_id"]), now) for c in recent_cards]

    new_state = {
        "updated_at": now.isoformat(timespec="seconds"),
        "date": today.isoformat(),
        "cards": slate_cards,
        "recent": recent_cards,
        "upcoming": [],
    }
    merge(dash, slate_cards, recent_cards, [])
    return dash, new_state


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dashboard", type=Path, required=True)
    ap.add_argument("--data-dir", type=Path, required=True)
    ap.add_argument("--teams", action="store_true", help="write Soccer club list and profile pages")
    args = ap.parse_args(argv)

    dash = json.loads(args.dashboard.read_text())
    state_path = args.data_dir / "soccer.json"
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    now = datetime.now(timezone.utc)
    today = date.fromisoformat(dash["meta"]["date"])

    if args.teams:
        cards = [c for c in (dash.get("slate") or []) + (dash.get("recent") or []) if c.get("sport") == SPORT]
        if not cards:
            cards = list(state.get("cards") or []) + list(state.get("recent") or [])
        standings = fetch_all_standings()
        schedule_events = fetch_club_schedules(today, now, cache_dir=args.data_dir / ".cache")
        summary_list, pages_doc = build_club_pages(cards, standings, now, schedule_events=schedule_events)
        write_json(args.data_dir / "teams" / "soccer.json", pages_doc)
        teams_path = args.data_dir / "teams.json"
        teams_doc = json.loads(teams_path.read_text()) if teams_path.exists() else {"sports": {}}
        teams_doc.setdefault("sports", {})[SPORT] = {"teams": summary_list}
        write_json(teams_path, teams_doc)
        print(f"Soccer club pages written: {len(summary_list)} clubs")
        return

    ratings = None
    try:
        store_path = args.data_dir / "soccer_xg.json"
        store = soccer_xg.load(store_path)
        key = os.environ.get("PITCHAPI_API_KEY", "").strip()
        if key and not _offline():
            added = soccer_xg.refresh(store, key)
            soccer_xg.save(store, store_path)
            print(f"Soccer xG: {added} new matches")
        ratings = soccer_xg.Ratings(store, today)
    except Exception as e:      # the standings model still works
        print(f"WARNING: soccer is using standings only: {type(e).__name__}")
    absent = None
    try:
        if not _offline():
            path = args.data_dir / "soccer_players.json"; men = soccer_players.load(path); get = soccer_players.getter()
            added = soccer_players.refresh(men, today, get); soccer_players.save(men, path)
            print(f"Soccer players: {added} new lineups, {sum(len(c['men']) for l in men['leagues'].values() for c in l['clubs'].values())} players rated")
            absent = lambda m: soccer_players.check(men, m, now, get)
    except Exception as e:
        print(f"WARNING: soccer players not rated: {e!r}")
    dash, new_state = run_update(dash, state, today, now, ratings, absent)
    rated = sum(c.get("model_version") == soccer_xg.VERSION for c in new_state["cards"])
    print(f"Soccer ratings used for {rated} of {len(new_state['cards'])} matches")
    write_json(state_path, new_state)
    write_json(args.dashboard, dash)
    leagues_seen = sorted({(c.get("soccer") or {}).get("league_code", "") for c in new_state["cards"] + new_state["recent"] if (c.get("soccer") or {}).get("league_code")})
    print(
        f"Soccer updated: {len(new_state['cards'])} slate, {len(new_state['recent'])} recent "
        f"across {', '.join(leagues_seen) or 'none'}"
    )


if __name__ == "__main__":
    main()
