"""Plain-language context for observed line moves and an experimental ranking of lines that may move.

Separate from the projection models. Uses published dashboard data, saved free price history, team
player stats, and free Open-Meteo forecasts. Explanations are possible reasons, never proven causes.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import re
import statistics
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

_MODEL_DIR = Path(__file__).resolve().parent
if str(_MODEL_DIR) not in sys.path:
    sys.path.insert(0, str(_MODEL_DIR))

VERSION = "li_v4"
ET = ZoneInfo("America/New_York")
MARKETS = ("spread", "total", "moneyline")
BOOKS = {
    "draftkings": "DraftKings", "dk": "DraftKings", "draftkings (espn)": "DraftKings", "espn_draftkings": "DraftKings",
    "fanduel": "FanDuel", "betmgm": "BetMGM", "caesars": "Caesars", "williamhill_us": "Caesars",
    "betrivers": "BetRivers", "pinnacle": "Pinnacle", "betonline": "BetOnline", "betonlineag": "BetOnline",
}
PENDING = {"questionable", "doubtful", "day-to-day", "day to day", "game time decision", "game-time decision", "gtd", "q", "d"}
OUT = {"out", "ir", "injured reserve", "injured list", "il", "suspended", "suspension", "inactive", "pup", "physically unable to perform"}
SUSPENDED = {"suspended", "suspension"}
LONG_TERM_RESERVE = {"ir", "injured reserve", "injured list", "il", "pup", "physically unable to perform"}
AVAILABLE = {"active", "available", "healthy", "probable"}
OFFENSE = {"QB", "RB", "FB", "WR", "TE", "OT", "T", "G", "OG", "C", "OL"}
DEFENSE = {"DE", "DT", "DL", "NT", "LB", "OLB", "ILB", "MLB", "CB", "S", "SS", "FS", "DB", "EDGE"}
MLB_BATTERS = {"C", "1B", "2B", "3B", "SS", "LF", "CF", "RF", "OF", "DH", "IF", "INF"}
NHL_FORWARDS = {"C", "LW", "RW", "F", "W"}
SOCCER_ATTACK = {"F", "FW", "FWD", "ST", "CF", "LW", "RW", "M", "MF", "MID", "AM", "CM"}
SOCCER_DEFENSE = {"GK", "G", "D", "DF", "DEF", "CB", "LB", "RB", "WB"}
NFL_KEY_NUMBERS = (3.0, 7.0, 10.0, 14.0)

WEIGHTS = {
    "recent_news": 14,
    "unconfirmed_starter": 16,
    "expected_starter": 5,
    "disagreement": 16,
    "lagging_book": 14,
    "momentum": 18,
    "price_pressure": 10,
    "key_number": 8,
    "weather": 12,
    "rest_travel": 8,
    "venue": 12,
    "betting_splits": 12,
    "team_news": 10,
    "time": 8,
}


def num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def when(ts):
    if not ts:
        return None
    try:
        t = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def iso(t):
    return t.astimezone(timezone.utc).isoformat(timespec="seconds")


def hours(a, b):
    return (a - b).total_seconds() / 3600


def clock(t):
    if not isinstance(t, datetime):
        t = when(t)
    if not t:
        return "an unknown time"
    e = t.astimezone(ET)
    return f"{e.strftime('%b')} {e.day}, {e.strftime('%I').lstrip('0')}:{e.strftime('%M %p')} ET"


def fmt(v):
    return f"{v:g}" if num(v) else "—"


def sign(v):
    return 1 if v > 1e-9 else -1 if v < -1e-9 else 0


def key_of(g):
    return f"{g.get('sport')}:{g.get('event_id')}"


def team(g, side):
    t = g.get(side) or {}
    return str(t.get("abbr") or t.get("name") or side) if isinstance(t, dict) else str(t)


def pregame(g, now):
    s = when(g.get("start_utc"))
    status = str(g.get("status") or "").upper()
    return bool(s and s > now and not g.get("result") and not any(
        x in status for x in ("CANCEL", "POSTPON", "FINAL", "SUSPEND", "IN_PROGRESS", "STATUS_HALFTIME")))


def threshold(sport, market):
    """Minimum meaningful line move per sport and market."""
    if market == "moneyline":
        return 3.0
    if sport in ("nhl", "mlb", "soccer"):
        return 0.5
    if sport in ("nba", "ncaab"):
        return 1.0 if market == "spread" else 1.5
    if sport == "ncaaf":
        return 1.5
    return 1.0


def implied(price):
    if not num(price) or abs(price) < 100:
        return None
    return 100 / (price + 100) if price > 0 else -price / (-price + 100)


def fair_b(q):
    """Vig-free probability of side b (home or under), including a draw for soccer."""
    a, b = implied((q.get("a") or {}).get("price")), implied((q.get("b") or {}).get("price"))
    if a is None or b is None:
        return None
    d = implied((q.get("d") or {}).get("price")) if q.get("d") else 0
    if q.get("d") and d is None:
        return None
    total = a + b + (d or 0)
    if not 0.95 <= total <= 1.20:
        return None
    return b / total


def market_obj(g, market):
    return next((m for m in g.get("markets") or [] if isinstance(m, dict) and m.get("market") == market), {})


def quotes(g, market):
    out = {}
    for q in market_obj(g, market).get("books") or []:
        if not isinstance(q, dict) or q.get("stale"):
            continue
        raw = str(q.get("book") or "").strip()
        if not raw or raw.lower() in ("consensus", "market consensus", "fair"):
            continue
        name = BOOKS.get(raw.lower(), raw)
        if market == "moneyline":
            p = fair_b(q)
            v = round(p * 100, 2) if p is not None else None
        else:
            v = (q.get("b") or {}).get("line")
        if not num(v):
            continue
        if name in out and "espn" in raw.lower():
            continue
        p = fair_b(q)
        out[name] = {"v": float(v), "p_a": round(1 - p, 4) if p is not None and market != "moneyline" else None}
    return out


def current_value(g, market, qs=None):
    qs = quotes(g, market) if qs is None else qs
    vals = [q["v"] for q in qs.values()]
    if not vals:
        return None
    if market != "moneyline":
        c = (market_obj(g, market).get("consensus") or {}).get("line")
        if num(c):
            return float(c)
    return round(float(statistics.median(vals)), 2)


def line_text(g, market, v):
    if not num(v):
        return "—"
    if market == "moneyline":
        return f"{team(g, 'home')} {v:.1f}%"
    if market == "total":
        return fmt(v)
    if v == 0:
        return "Even"
    return f"{team(g, 'home')} {v:+g}"


def direction_text(g, market, d):
    if not d:
        return ""
    if market == "total":
        return "Toward a higher total" if d > 0 else "Toward a lower total"
    if market == "moneyline":
        return f"Toward {team(g, 'home') if d > 0 else team(g, 'away')}"
    return f"Toward {team(g, 'away') if d > 0 else team(g, 'home')}"


def team_direction(g, market, favored):
    if favored not in (team(g, "home"), team(g, "away")):
        return 0
    home = favored == team(g, "home")
    if market == "spread":
        return -1 if home else 1
    if market == "moneyline":
        return 1 if home else -1
    return 0


def opponent(g, t):
    if t == team(g, "home"):
        return team(g, "away")
    if t == team(g, "away"):
        return team(g, "home")
    return None


def norm_name(name):
    s = str(name or "").lower()
    s = re.sub(r"[^a-z0-9\s]", "", s)
    parts = [p for p in s.split() if p not in ("jr", "sr", "ii", "iii", "iv", "v")]
    return " ".join(parts)


def status_group(s):
    s = str(s or "").strip().lower()
    if s in OUT:
        return "out"
    if s in PENDING:
        return "pending"
    if s in AVAILABLE:
        return "available"
    return s


def is_suspended(r):
    st = str(r.get("status") or "").strip().lower()
    det = str(r.get("detail") or "").strip().lower()
    return st in SUSPENDED or "suspend" in det


def injury_rows(g):
    rep = g.get("injury_report")
    if not isinstance(rep, list):
        return None
    out = {}
    teams = (team(g, "home"), team(g, "away"))
    for r in rep:
        if not isinstance(r, dict) or not r.get("player") or r.get("team") not in teams:
            continue
        out[f"{r['team']}|{r['player']}"] = {
            "team": r["team"], "player": str(r["player"]), "status": str(r.get("status") or ""),
            "position": str(r.get("position") or ""), "detail": str(r.get("detail") or ""),
            "date": r.get("date"),
        }
    return out


def load_team_stats(data_dir):
    """Load per-player average stats from published teams/{sport}.json files when present."""
    out = {}
    folder = Path(data_dir) / "teams"
    if not folder.exists():
        return out
    for p in sorted(folder.glob("*.json")):
        sport = p.stem.lower()
        try:
            raw = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        teams_map = raw.get("teams") if isinstance(raw, dict) and isinstance(raw.get("teams"), dict) else raw
        if not isinstance(teams_map, dict):
            continue
        by_team = {}
        for abbr, tdata in teams_map.items():
            if not isinstance(tdata, dict):
                continue
            players = {}
            for pl in tdata.get("players") or []:
                if not isinstance(pl, dict) or not pl.get("name"):
                    continue
                stats = {}
                for sk, sv in (pl.get("stats") or {}).items():
                    val = sv[0] if isinstance(sv, list) and sv else sv
                    if num(val):
                        stats[sk] = float(val)
                players[norm_name(pl["name"])] = {
                    "pos": str(pl.get("pos") or "").upper(),
                    "gp": int(pl.get("gp") or 0),
                    "stats": stats,
                }
            if players:
                by_team[str(abbr)] = players
        if by_team:
            out[sport] = by_team
    return out


def lookup_player_stats(g, r, team_stats):
    if not team_stats:
        return None
    sport = str(g.get("sport") or "").lower()
    tm = str(r.get("team") or "")
    return ((team_stats.get(sport) or {}).get(tm) or {}).get(norm_name(r.get("player")))


def _team_has_active_starter_qb(g, tm, exclude_norm, team_stats):
    """Return True if another QB on tm is Active and has clear starter passing stats."""
    rows = injury_rows(g) or {}
    t_players = ((team_stats or {}).get(str(g.get("sport") or "").lower()) or {}).get(tm) or {}
    for r in rows.values():
        if r.get("team") != tm or str(r.get("position") or "").upper() != "QB":
            continue
        nn = norm_name(r.get("player"))
        if nn == exclude_norm or status_group(r.get("status")) != "available":
            continue
        ps = t_players.get(nn)
        if ps and ps["gp"] >= 3 and ps["stats"].get("pass_yds", 0) >= 150:
            return True
    return False


def player_impact(g, r, team_stats=None, props=None):
    """Estimate player importance using drivers, scenarios, team stats, props, and position.

    Returns dict: {score, est_pts, tier, scenario_total_delta}.
    """
    sport = str(g.get("sport") or "").lower()
    pos = str(r.get("position") or "").upper()
    name = str(r.get("player") or "")
    nn = norm_name(name)
    tm = str(r.get("team") or "")

    driver_pts = 0.0
    scenario_margin = 0.0
    scenario_total_delta = 0.0

    for sc in g.get("scenarios") or []:
        if isinstance(sc, dict) and norm_name(sc.get("player")) == nn:
            pl, ot = sc.get("plays") or {}, sc.get("out") or {}
            if num(pl.get("proj_margin_home")) and num(ot.get("proj_margin_home")):
                scenario_margin = max(scenario_margin, abs(ot["proj_margin_home"] - pl["proj_margin_home"]))
            if num(pl.get("proj_total")) and num(ot.get("proj_total")):
                scenario_total_delta = ot["proj_total"] - pl["proj_total"]

    for d in g.get("drivers") or []:
        ds = str(d)
        if name in ds or (nn and nn in norm_name(ds)):
            m = re.search(r"(-?\d+(?:\.\d+)?)\s*pts", ds)
            if m:
                driver_pts = max(driver_pts, abs(float(m.group(1))))

    model_pts = max(driver_pts, scenario_margin)
    pstats = lookup_player_stats(g, r, team_stats)
    st_dict = (pstats or {}).get("stats") or {}
    if not pos and pstats and pstats.get("pos"):
        pos = pstats["pos"]

    has_props = False
    if props and isinstance(props.get("games"), dict):
        gp = props["games"].get(key_of(g)) or {}
        if isinstance(gp, dict):
            for pname, prow in gp.items():
                if isinstance(prow, dict) and prow.get("team") == tm and norm_name(pname) == nn:
                    has_props = True
                    break

    est_pts = 0.0
    tiebreak = 0.0

    if sport in ("nfl", "ncaaf"):
        if pos == "QB":
            pass_yds = st_dict.get("pass_yds", 0.0)
            if pass_yds >= 150 or model_pts >= 2.0 or has_props:
                est_pts = max(5.0, model_pts)
                tiebreak = pass_yds / 100.0
            elif _team_has_active_starter_qb(g, tm, nn, team_stats) and pass_yds < 80:
                est_pts = max(0.3, model_pts)
            else:
                est_pts = max(4.5, model_pts)
        elif pos in ("RB", "WR", "TE"):
            scrim = st_dict.get("rush_yds", 0.0) + st_dict.get("rec_yds", 0.0)
            tgt = st_dict.get("tgt", 0.0)
            if scrim >= 80:
                est_pts = 2.0 + min(1.5, (scrim - 80.0) * 0.025)
            elif scrim >= 45 or tgt >= 5.5:
                est_pts = 1.0 + min(1.0, max(0.0, scrim - 45.0) * 0.028)
            elif scrim >= 20 or tgt >= 2.5:
                est_pts = 0.5 + min(0.5, max(0.0, scrim - 20.0) * 0.02)
            elif has_props:
                est_pts = 1.0
            else:
                est_pts = 0.35
            est_pts = max(est_pts, model_pts)
            tiebreak = scrim / 100.0
        elif pos in ("OT", "T", "DE", "EDGE", "CB"):
            est_pts = max(0.45, model_pts)
        elif pos in ("LB", "OLB", "ILB", "MLB", "S", "SS", "FS", "DB", "DT", "DL", "NT", "G", "OG", "C", "OL"):
            est_pts = max(0.35, model_pts)
        elif pos in ("K", "PK", "P", "LS", "FB"):
            est_pts = max(0.15, model_pts)
        else:
            est_pts = max(0.35, model_pts)
    elif sport in ("nba", "ncaab"):
        min_pg = st_dict.get("min", 0.0)
        pts_pg = st_dict.get("pts", 0.0)
        ast_pg = st_dict.get("ast", 0.0)
        reb_pg = st_dict.get("reb", 0.0)
        prod = pts_pg + 0.7 * ast_pg + 0.4 * reb_pg
        if min_pg >= 32 and pts_pg >= 24 or prod >= 32:
            stats_est = 5.0 + min(3.5, max(0.0, prod - 30.0) * 0.25)
        elif min_pg >= 29 and pts_pg >= 15 or prod >= 22:
            stats_est = 2.6 + min(2.4, max(0.0, prod - 20.0) * 0.16)
        elif min_pg >= 24 or prod >= 15:
            stats_est = 1.4 + min(1.2, max(0.0, min_pg - 22.0) * 0.12)
        elif min_pg >= 16 or prod >= 9:
            stats_est = 0.6 + min(0.8, max(0.0, min_pg - 15.0) * 0.08)
        elif min_pg > 0:
            stats_est = 0.3
        elif has_props:
            stats_est = 1.5
        else:
            stats_est = 0.45
        est_pts = max(model_pts, stats_est)
        tiebreak = prod / 15.0 + min_pg / 60.0
    elif sport == "nhl":
        if pos == "G":
            est_pts = max(0.35, model_pts)
        else:
            toi = st_dict.get("toi", 0.0)
            hpts = st_dict.get("hpts", 0.0)
            if toi >= 21 or hpts >= 0.9:
                stats_est = 0.26
            elif toi >= 17 or hpts >= 0.55:
                stats_est = 0.15
            elif toi > 0:
                stats_est = 0.06
            elif has_props:
                stats_est = 0.15
            else:
                stats_est = 0.07
            est_pts = max(model_pts, stats_est)
            tiebreak = hpts + toi / 40.0
    elif sport == "mlb":
        if pos in ("SP", "P"):
            est_pts = max(0.50, model_pts)
        elif pos == "RP":
            est_pts = max(0.08, model_pts)
        elif has_props:
            est_pts = max(0.20, model_pts)
        else:
            est_pts = max(0.10, model_pts)
    elif sport == "soccer":
        if pos in ("GK", "G"):
            est_pts = max(0.25, model_pts)
        elif model_pts > 0 or has_props:
            est_pts = max(0.20, model_pts)
        else:
            est_pts = 0.08
    else:
        est_pts = max(0.5, model_pts)

    unit = 0.10 if sport in ("nhl", "soccer") else 0.20 if sport == "mlb" else 1.0
    ratio = est_pts / unit
    if ratio >= 2.5:
        tier = "star"
    elif ratio >= 1.0:
        tier = "key"
    elif ratio >= 0.55:
        tier = "rotation"
    else:
        tier = "minor"

    score = ratio + tiebreak * 0.35
    return {"score": round(score, 3), "est_pts": round(est_pts, 3), "tier": tier,
            "scenario_total_delta": scenario_total_delta}


def importance(g, r, team_stats=None, props=None):
    return player_impact(g, r, team_stats, props)["score"]


def starters(g, props=None, now=None):
    """Listed starters by team. Missing data stays missing."""
    sport = g.get("sport")
    out = {}
    teams = (team(g, "home"), team(g, "away"))
    drivers = [str(d) for d in g.get("drivers") or []]
    ctx = g.get("line_context") or {}
    for t, s in (ctx.get("starters") or {}).items():
        if t in teams and isinstance(s, dict):
            out[t] = dict(s)
    if sport == "nhl":
        for d in drivers:
            m = re.match(r"G:\s*(\S+)\s+(.+?)\s*\(([^,)]*)", d)
            if m and m.group(1) in teams and m.group(1) not in out:
                out[m.group(1)] = {"role": "goalie", "name": m.group(2).strip(), "status": m.group(3).strip().lower()}
    elif sport == "mlb":
        for d in drivers:
            m = re.match(r"SP:\s*(\S+)\s+(.+?)\s*\(FIP.*?\)\s+vs\s+(\S+)\s+(.+?)\s*\(FIP", d)
            if m:
                for t, name in ((m.group(1), m.group(2)), (m.group(3), m.group(4))):
                    if t in teams and t not in out:
                        unknown = name.strip().lower() in ("tbd", "unknown", "none", "league average", "")
                        out[t] = {"role": "pitcher", "name": None if unknown else name.strip(),
                                  "status": "unannounced" if unknown else "probable"}
    elif sport == "nfl":
        for d in drivers:
            m = re.match(r"(\S+) QB (.+?) expected to start", d)
            if m and m.group(1) in teams:
                out[m.group(1)] = {"role": "quarterback", "name": m.group(2).strip(), "status": "expected",
                                   "source": "sportsbooks' player lines"}
        board = props or {}
        generated = when(board.get("generated_at"))
        if generated and now and timedelta(0) <= now - generated <= timedelta(hours=12):
            players = (board.get("games") or {}).get(key_of(g)) or {}
            found = {}
            if isinstance(players, dict):
                for name, r in players.items():
                    if not isinstance(r, dict) or r.get("team") not in teams:
                        continue
                    books = (((r.get("stats") or {}).get("pass_yds") or {}).get("books") or [])
                    distinct = {BOOKS.get(str(b.get("book") or "").lower(), b.get("book")) for b in books if isinstance(b, dict)}
                    if len(distinct) >= 3:
                        found.setdefault(r["team"], set()).add(name)
            for t, names in found.items():
                if len(names) == 1:
                    out[t] = {"role": "quarterback", "name": next(iter(names)), "status": "expected",
                              "source": "sportsbooks' player lines"}
    return out


def normalize_venue(g):
    fv = g.get("football_venue") if isinstance(g.get("football_venue"), dict) else {}
    name = fv.get("name")
    neutral = bool(g.get("neutral") or fv.get("neutral"))
    indoor = fv.get("indoor")
    if not name and not neutral and indoor is None:
        return None
    return {"name": str(name) if name else None, "neutral": neutral, "indoor": bool(indoor) if indoor is not None else None}


def normalize_weather(w):
    if not isinstance(w, dict) or not w:
        return None
    if w.get("indoor"):
        return {"indoor": True}

    def pick(*keys):
        for k in keys:
            if num(w.get(k)):
                return float(w[k])
        return None
    out = {
        "indoor": False,
        "wind": pick("wind", "wind_speed_10m", "wind_mph", "wind_speed_mph"),
        "precip": pick("precip", "precipitation_probability"),
        "temp": pick("temp", "temperature_2m", "temperature_f", "temp_f"),
        "roof": w.get("roof"),
    }
    if all(out[k] is None for k in ("wind", "precip", "temp")):
        return None
    return out


def weather_change(old, new):
    if not old or not new or old.get("indoor") or new.get("indoor"):
        return None
    bits = []
    worse = better = False
    for k, step, label, unit in (("wind", 5, "wind", " mph"), ("precip", 25, "precip chance", "%"), ("temp", 10, "temp", "°F")):
        a, b = old.get(k), new.get(k)
        if num(a) and num(b) and abs(b - a) >= step:
            bits.append(f"{label} {fmt(round(a, 1))}{unit} to {fmt(round(b, 1))}{unit}")
            if k in ("wind", "precip"):
                if b > a:
                    worse = True
                else:
                    better = True
            elif b < a and b <= 40:
                worse = True
            elif b > a and a <= 40:
                better = True
    if not bits:
        return None
    d = -1 if worse and not better else 1 if better and not worse else 0
    return {"text": ", ".join(bits), "direction": d}


ACTION_BASE = "https://api.actionnetwork.com/web/v2/scoreboard"
ESPN_BASE = "https://site.api.espn.com/apis/site/v2/sports"
ESPN_LEAGUE_PATHS = {
    "nfl": "football/nfl",
    "nba": "basketball/nba",
    "nhl": "hockey/nhl",
    "mlb": "baseball/mlb",
    "ncaaf": "football/college-football",
    "ncaab": "basketball/mens-college-basketball",
}
HTTP_HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"}

_ABBR_ALIASES = {
    "WSH": ("WAS", "WSH"), "WAS": ("WAS", "WSH"),
    "GS": ("GSW", "GS"), "GSW": ("GSW", "GS"),
    "SA": ("SAS", "SA"), "SAS": ("SAS", "SA"),
    "NO": ("NOP", "NO"), "NOP": ("NOP", "NO"),
    "NY": ("NYK", "NY"), "NYK": ("NYK", "NY"),
    "UTAH": ("UTA", "UTAH"), "UTA": ("UTA", "UTAH"),
    "SJ": ("SJS", "SJ"), "SJS": ("SJS", "SJ"),
    "TB": ("TBL", "TB"), "TBL": ("TBL", "TB"),
    "NJ": ("NJD", "NJ"), "NJD": ("NJD", "NJ"),
    "LA": ("LAR", "LAK", "LA"), "LAR": ("LAR", "LA"), "LAK": ("LAK", "LA"),
    "CLB": ("CBJ", "CLB"), "CBJ": ("CBJ", "CLB"),
    "ARI": ("ARI", "AZ"), "AZ": ("ARI", "AZ"),
    "JAX": ("JAX", "JAC"), "JAC": ("JAX", "JAC"),
    "LV": ("LV", "LVR"), "LVR": ("LV", "LVR"),
}

_NEWS_FLUFF_RE = re.compile(
    r"\b(takes?\s+(?:road\s+)?(?:win|losing)\s+streak|hosts?\s+|visits?\s+|face[sd]?\s+the\s+|"
    r"take[s]?\s+on\s+the\s+|fantasy\s+|betting\s+odds|picks?,\s+predictions|how\s+to\s+watch|"
    r"power\s+rankings|mock\s+draft|grade[sd]?\b|clock\s+management|what\s+to\s+know|preview|recap)\b",
    re.I,
)
_NEWS_CATEGORY_RES = (
    ("trade", re.compile(r"\b(trade[sd]?|trading|acquir\w+)\b", re.I)),
    ("coaching", re.compile(r"\b(fir(?:e[sd]?|ing)|hir(?:e[sd]?|ing)|interim\s+coach|coaching\s+change|dismiss(?:ed|al)|parts?\s+ways\s+with\s+coach)\b", re.I)),
    ("suspension", re.compile(r"\b(suspend\w+|suspension)\b", re.I)),
    ("resting", re.compile(r"\b(rest(?:s|ed|ing)?\s+(?:starters?|key|players?)|load\s+management|sit(?:s|ting)?\s+starters?|bench(?:es|ed|ing)?)\b", re.I)),
    ("return", re.compile(r"\b(activat\w+\s+.*?(?:ir|injured\s+reserve|pup|il|injured\s+list)|return(?:s|ed|ing)?\s+to\s+(?:lineup|action|play)|cleared\s+to\s+play|back\s+in\s+lineup)\b", re.I)),
    ("roster", re.compile(r"\b(sign(?:s|ed|ing)?\s+|waiv\w+|releas\w+|out\s+for\s+(?:the\s+)?season|not\s+expected\s+to\s+play\s+again|shut\s+down|named\s+starting\s+(?:qb|quarterback|goalie|pitcher)|starting\s+(?:qb|quarterback|goalie|pitcher)\s+change)\b", re.I)),
)
_TX_MINOR_RE = re.compile(r"\b(practice\s+squad|ahl|echl|g\s+league|triple-a|minor\s+league|recalled\s+.*\(ahl\)|assigned\s+to)\b", re.I)
_TX_MAJOR_RES = (
    ("trade", re.compile(r"\b(acquired|traded)\b", re.I)),
    ("suspension", re.compile(r"\b(suspended)\b", re.I)),
    ("return", re.compile(r"\b(activated\s+.*?(?:injured\s+reserve|pup|injured\s+list)|activated\s+[A-Z])\b", re.I)),
    ("roster", re.compile(r"\b(signed\s+.*?(?:active\s+roster|contract)|released|waived)\b", re.I)),
)


def _abbr_variants(abbr):
    a = str(abbr or "").upper().strip()
    return _ABBR_ALIASES.get(a, (a,))


def normalize_splits(s):
    """Normalize public betting splits (Action Network bet_info)."""
    if not isinstance(s, dict):
        return None
    nb = s.get("num_bets")
    out = {"num_bets": int(nb) if num(nb) else 0}
    for m in MARKETS:
        sides = s.get(m)
        if not isinstance(sides, dict):
            continue
        clean = {}
        for side, vals in sides.items():
            if not isinstance(vals, dict):
                continue
            tp, mp = vals.get("tickets"), vals.get("money")
            if num(tp) and num(mp) and (tp > 0 or mp > 0):
                clean[str(side).lower()] = {"tickets": int(round(tp)), "money": int(round(mp))}
        if len(clean) >= 2:
            out[m] = clean
    return out if any(m in out for m in MARKETS) else None


def normalize_team_news(items):
    """Normalize recent relevant team news & transactions."""
    if not isinstance(items, list):
        return []
    out, seen = [], set()
    for it in items:
        if not isinstance(it, dict):
            continue
        tm = str(it.get("team") or "").upper().strip()
        txt = str(it.get("text") or "").strip()
        cat = str(it.get("category") or "roster").lower().strip()
        t = it.get("t")
        if not tm or not txt:
            continue
        k = (tm, re.sub(r"[^a-z0-9]+", "", txt.lower())[:48])
        if k in seen:
            continue
        seen.add(k)
        out.append({"team": tm, "category": cat, "text": txt, "t": t, "source": str(it.get("source") or "ESPN")})
    return out[:6]


def _split_side_label(g, market, side):
    if market == "total":
        return "Over" if side == "over" else "Under"
    return team(g, "home") if side == "home" else team(g, "away")


def _split_side_direction(g, market, side):
    if market == "total":
        return 1 if side == "over" else -1
    return team_direction(g, market, team(g, "home" if side == "home" else "away"))


def _split_moved_side(market, overall):
    if not overall:
        return None, None
    if market == "total":
        return ("over", "under") if overall > 0 else ("under", "over")
    if market == "spread":
        return ("home", "away") if overall < 0 else ("away", "home")
    return ("home", "away") if overall > 0 else ("away", "home")

def rest_travel_signals(g):
    """Extract verified back-to-back, rest, travel distance, and time-zone factors."""
    out = []
    tired = {}
    for c in g.get("context_chips") or []:
        if isinstance(c, dict) and c.get("kind") == "rest":
            txt = str(c.get("text") or "")
            m = re.match(r"(\S+)\s+(road\s+)?back-to-back", txt, re.I)
            if m and opponent(g, m.group(1)):
                tired[m.group(1)] = "road back-to-back" if m.group(2) else "back-to-back"
    for d in g.get("drivers") or []:
        m = re.match(r"(\S+)\s+(road\s+)?B2B$", str(d))
        if m and opponent(g, m.group(1)):
            tired.setdefault(m.group(1), "road back-to-back" if m.group(2) else "back-to-back")
    if len(tired) == 1:
        tm, label = next(iter(tired.items()))
        out.append({"kind": "rest", "team": tm, "favored": opponent(g, tm), "road": "road" in label,
                    "text": f"{tm} is on a {label}."})

    travel = ((g.get("nba_inputs") or {}).get("travel") or {})
    for side in ("home", "away"):
        tr = travel.get(side) or {}
        other = travel.get("away" if side == "home" else "home") or {}
        tm = team(g, side)
        opp = opponent(g, tm)
        if not opp:
            continue
        miles = tr.get("miles")
        hrs = tr.get("hours_between_starts")
        tz = tr.get("timezone_shift")
        other_miles = other.get("miles") or 0
        other_tz = abs(other.get("timezone_shift") or 0)
        if num(miles) and miles >= 1000 and num(hrs) and hrs <= 48 and miles - other_miles >= 500:
            tz_bit = f" across {abs(int(tz))} time zones" if num(tz) and abs(tz) >= 2 else ""
            out.append({"kind": "travel", "team": tm, "favored": opp,
                        "text": f"{tm} traveled {int(round(miles)):,} miles{tz_bit} on {fmt(round(hrs, 1))} hours rest."})
        elif num(tz) and abs(tz) >= 2 and num(hrs) and hrs <= 72 and abs(tz) - other_tz >= 2:
            out.append({"kind": "travel", "team": tm, "favored": opp,
                        "text": f"{tm} crossed {abs(int(tz))} time zones on {fmt(round(hrs, 1))} hours rest."})
    return out


def append_change(series, t, v, limit=80):
    if v is None:
        return False
    if series and series[-1][1] == v:
        return False
    if series:
        prev = when(series[-1][0])
        cur = when(t)
        if prev and cur <= prev:
            if cur == prev:
                series[-1] = [t, v]
            return False
    series.append([t, v])
    if len(series) > limit:
        del series[1:len(series) - limit + 1]
    return len(series) > 1


def load_json(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except FileNotFoundError:
        return default


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n")
    tmp.replace(path)


def price_index(data_dir):
    out = {}
    folder = Path(data_dir) / "prices"
    if not folder.exists():
        return out
    for p in sorted(folder.glob("*.json")):
        try:
            data = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            for k, row in data.items():
                if isinstance(row, dict):
                    out.setdefault(k, []).extend(row.get("history") or [])
    return out


def new_record(g):
    return {"sport": g.get("sport"), "event_id": str(g.get("event_id")), "away": team(g, "away"), "home": team(g, "home"),
            "start_utc": g.get("start_utc"), "markets": {}, "injuries": None, "injuries_seen": False,
            "starters": {}, "weather": None, "venue": None, "splits": None, "team_news": [], "events": [], "last_seen": None}


def seed(rec, g, history, now):
    """Initialize consensus history from the price history the pipeline already saves."""
    start = when(g.get("start_utc"))
    for h in sorted(history or [], key=lambda x: str(x.get("t") or "")):
        t = when(h.get("t"))
        if not t or t >= now or (start and t >= start):
            continue
        for m in MARKETS:
            f = (h.get("fair") or {}).get(m)
            if not isinstance(f, dict):
                continue
            if m == "moneyline":
                if g.get("sport") == "soccer" or not num(f.get("p_a")):
                    continue
                v = round((1 - f["p_a"]) * 100, 2)
            else:
                v = f.get("line")
            if num(v):
                slot = rec["markets"].setdefault(m, {"history": [], "books": {}})
                if m == "moneyline" and slot["history"] and abs(slot["history"][-1][1] - v) < 1.0:
                    continue
                append_change(slot["history"], iso(t), float(v))


def add_event(rec, event):
    rec["events"].append(event)
    rec["events"] = rec["events"][-60:]


def _compact_injuries(rows):
    """Keep only non-active injuries in state to keep state files compact."""
    out = {}
    for k, r in rows.items():
        if status_group(r.get("status")) != "available":
            out[k] = {"s": r.get("status", ""), "p": r.get("position", ""), "d": r.get("date")}
    return out


def observe(rec, g, now, props=None):
    """Record only pregame observations. A carried snapshot is not treated as new."""
    if not pregame(g, now) or g.get("carried_snapshot"):
        return False
    rec["start_utc"] = g["start_utc"]
    t = iso(now)
    if rec.get("last_seen") and when(rec["last_seen"]) > now:
        return False

    for m in MARKETS:
        qs = quotes(g, m)
        v = current_value(g, m, qs)
        if v is None:
            continue
        slot = rec["markets"].setdefault(m, {"history": [], "books": {}})
        if not (m == "moneyline" and slot["history"] and abs(slot["history"][-1][1] - v) < 1.0):
            append_change(slot["history"], t, v)
        for b, q in qs.items():
            bs = slot["books"].setdefault(b, [])
            if m == "moneyline" and bs and abs(bs[-1][1] - q["v"]) < 1.5:
                continue
            append_change(bs, t, q["v"], limit=40)
        slot["last"] = {"t": t, "v": v}

    injuries = injury_rows(g)
    if injuries is not None:
        old = rec.get("injuries")
        seen_before = bool(rec.get("injuries_seen") or (isinstance(old, dict) and old))
        if seen_before and isinstance(old, dict):
            for k, r in injuries.items():
                before = old.get(k)
                b_status = (before.get("status") if "status" in before else before.get("s")) if isinstance(before, dict) else None
                bg = status_group(b_status) if b_status else None
                ag = status_group(r.get("status"))
                if before is None:
                    if ag not in ("out", "pending"):
                        continue
                elif bg == ag:
                    continue
                if ag == "out" or (ag == "pending" and bg in (None, "available")):
                    effect = -1
                elif ag == "available" or (ag == "pending" and bg == "out"):
                    effect = 1
                else:
                    continue
                reported = when(r.get("date"))
                add_event(rec, {
                    "t": t, "kind": "suspension" if is_suspended(r) else "injury",
                    "team": r["team"], "player": r["player"], "position": r["position"],
                    "from": b_status, "to": r["status"], "effect": effect,
                    "reported": iso(reported) if reported and reported <= now else None,
                })
            # Merge compactly: retain prior non-active entries if missing from feed, update seen ones.
            merged = {k: (v if "s" in v else {"s": v.get("status", ""), "p": v.get("position", ""), "d": v.get("date")})
                      for k, v in old.items() if isinstance(v, dict)}
            for k, r in injuries.items():
                if status_group(r.get("status")) == "available":
                    merged.pop(k, None)
                else:
                    merged[k] = {"s": r.get("status", ""), "p": r.get("position", ""), "d": r.get("date")}
            rec["injuries"] = merged
        else:
            rec["injuries"] = _compact_injuries(injuries)
            rec["injuries_seen"] = True

    st = starters(g, props, now)
    for tm, s in st.items():
        before = rec["starters"].get(tm)
        source = str(s.get("source") or "")
        confirmed = s.get("status") == "confirmed" and source.startswith(("Daily Faceoff", "ESPN reported confirmation"))
        probable = s.get("status") == "probable" and source == "MLB Stats API probable pitcher"
        # Projected lineup assumptions and sportsbook prop listings are not independent news.
        if before and before.get("name") and s.get("name") and before["name"] != s["name"]:
            if confirmed or probable:
                add_event(rec, {"t": t, "kind": "starter", "team": tm, "role": s.get("role"),
                                "from": before["name"], "to": s["name"], "evidence": "confirmed" if confirmed else "probable", "source": source})
        elif before and before.get("status") != s.get("status") and confirmed:
            add_event(rec, {"t": t, "kind": "starter_confirmed", "team": tm, "role": s.get("role"), "to": s.get("name"), "evidence": "confirmed", "source": source})
        if s.get("name") or not before:
            rec["starters"][tm] = s

    w = normalize_weather((g.get("line_context") or {}).get("weather"))
    if w:
        if rec.get("weather"):
            change = weather_change(rec["weather"], w)
            if change:
                add_event(rec, {"t": t, "kind": "weather", **change})
                rec["weather"] = w
        else:
            rec["weather"] = w

    v = normalize_venue(g)
    if v:
        prev_v = rec.get("venue")
        if prev_v and (prev_v.get("name") != v.get("name") or prev_v.get("neutral") != v.get("neutral") or prev_v.get("indoor") != v.get("indoor")):
            bits = []
            if prev_v.get("name") != v.get("name") and v.get("name"):
                bits.append(f"venue changed to {v['name']}")
            if prev_v.get("neutral") != v.get("neutral"):
                bits.append("moved to a neutral site" if v.get("neutral") else "moved off a neutral site")
            if prev_v.get("indoor") != v.get("indoor") and v.get("indoor") is not None:
                bits.append("moved indoors" if v.get("indoor") else "moved outdoors")
            if bits:
                add_event(rec, {"t": t, "kind": "venue", "text": "; ".join(bits)})
        rec["venue"] = v

    sp_data = normalize_splits((g.get("line_context") or {}).get("splits"))
    if sp_data:
        rec["splits"] = sp_data

    tn_items = normalize_team_news((g.get("line_context") or {}).get("team_news"))
    if tn_items:
        existing_tn = {(e.get("team"), re.sub(r"[^a-z0-9]+", "", str(e.get("text") or "").lower())[:48])
                       for e in rec.get("events") or [] if e.get("kind") == "team_news"}
        for item in tn_items:
            tk = (item["team"], re.sub(r"[^a-z0-9]+", "", item["text"].lower())[:48])
            if tk not in existing_tn:
                existing_tn.add(tk)
                add_event(rec, {"t": item.get("t") or t, "kind": "team_news", **item})
        rec["team_news"] = tn_items

    rec["last_seen"] = t
    return True


def changes(series):
    out = []
    for a, b in zip(series, series[1:]):
        if num(a[1]) and num(b[1]) and a[1] != b[1]:
            out.append({"t": when(b[0]), "prev": when(a[0]), "from": a[1], "to": b[1], "d": sign(b[1] - a[1])})
    return out


def player_label(r):
    return " ".join(x for x in (r.get("team"), r.get("position"), r.get("player")) if x)


def end_period(s):
    s = str(s or "").rstrip()
    return s if s.endswith(".") else s + "."


def join_names(names, cap=3, more=0):
    if not names:
        return ""
    if more > 0:
        shown = names[:cap]
        return f"{', '.join(shown)} and {more} more"
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return f"{names[0]} and {names[1]}"
    if len(names) <= cap:
        return f"{', '.join(names[:-1])} and {names[-1]}"
    return f"{', '.join(names[:cap])} and {len(names) - cap} more"


def injury_direction(g, market, r, effect, team_stats=None, impact=None):
    """Expected market direction if a player becomes less (-1) or more (+1) available."""
    t = r.get("team")
    if market in ("spread", "moneyline"):
        favored = t if effect > 0 else opponent(g, t)
        return team_direction(g, market, favored)
    sport = str(g.get("sport") or "").lower()
    pos = str(r.get("position") or "").upper()
    if sport in ("nfl", "ncaaf"):
        if pos in OFFENSE:
            return effect
        if pos in DEFENSE:
            return -effect
        return 0
    if sport == "nhl":
        if pos == "G":
            return -effect
        if pos in NHL_FORWARDS:
            return effect
        return 0
    if sport == "mlb":
        if pos in ("P", "SP"):
            return -effect
        if pos in MLB_BATTERS:
            return effect
        return 0
    if sport in ("nba", "ncaab"):
        if impact and abs(impact.get("scenario_total_delta") or 0) >= 0.5:
            d = sign(impact["scenario_total_delta"])
            return d if effect < 0 else -d
        pstats = lookup_player_stats(g, r, team_stats)
        if pstats and pstats["stats"].get("pts", 0) < 8.0 and pstats["stats"].get("min", 0) > 0:
            return 0
        return effect
    if sport == "soccer":
        if pos in SOCCER_DEFENSE:
            return -effect
        if pos in SOCCER_ATTACK:
            return effect
        return 0
    return 0


def timing_match(news_t, moves, early, sport, d=0):
    """Return (priority, short_timing, direction, is_early) when news timing lines up with a move."""
    best = None
    before_window = 12 if sport in ("nfl", "ncaaf") else 6
    for mv in moves:
        if d and d != mv["d"]:
            continue
        gap = hours(mv["t"], news_t)
        if 0 <= gap <= before_window:
            mins = round(gap * 60)
            span = f"{mins} min" if mins < 60 else f"{gap:.1f} hr"
            text = f"{span} before the move" if mins else f"at the {clock(mv['t'])} move"
            cand = (3.0 if gap <= 3 else 2.0, text, mv["d"], False)
        elif -1 <= gap < 0:
            cand = (1.5, f"shortly after the {clock(mv['t'])} move", mv["d"], False)
        else:
            continue
        if best is None or cand[0] > best[0]:
            best = cand
    if best:
        return best
    if early and (not d or d == early[1]):
        window = timedelta(days=5 if sport in ("nfl", "ncaaf") else 3)
        if early[0] - window <= news_t <= early[0]:
            return (1.0, "early", early[1], True)
    return None


def _book_dynamics(slot, net):
    """Compute book-order notes and detect multi-book steam moves."""
    book_moves = []
    for b, series in (slot.get("books") or {}).items():
        for c in changes(series):
            book_moves.append({**c, "book": b})
    book_moves.sort(key=lambda c: c["t"])
    direction = sign(net)
    relevant = [c for c in book_moves if not direction or c["d"] == direction]
    steam = None
    first_note = None
    if relevant:
        first_move = relevant[0]
        leaders = list(dict.fromkeys(c["book"] for c in relevant if c["t"] == first_move["t"]))
        followers = list(dict.fromkeys(c["book"] for c in relevant if c["t"] > first_move["t"] and c["book"] not in leaders))
        if len(leaders) == 1:
            first_note = f"{leaders[0]} was the first book seen moving this way, at {clock(first_move['t'])}."
        else:
            first_note = f"{join_names(leaders, cap=4)} were first seen moving this way together, at {clock(first_move['t'])}."
        if followers:
            first_note += f" Later seen moving the same way: {', '.join(followers)}."

        best, best_t = [], None
        for i, c in enumerate(relevant):
            window = [x for x in relevant[i:] if timedelta(0) <= x["t"] - c["t"] <= timedelta(minutes=60) and x["d"] == c["d"]]
            names = list(dict.fromkeys(x["book"] for x in window))
            if len(names) > len(best):
                best, best_t = names, c["t"]
        if len(best) >= 3:
            steam = {"books": best, "t": best_t,
                     "text": f"Possible steam move: {len(best)} books ({', '.join(best)}) moved this way within an hour starting {clock(best_t)}."}
    return first_note, steam


def _crossed_key_number(sport, market, first, current):
    if sport not in ("nfl", "ncaaf") or market != "spread":
        return None
    lo, hi = min(first, current), max(first, current)
    hit = [k for k in NFL_KEY_NUMBERS if lo < k < hi or lo < -k < hi or abs(current) == k and abs(first) != k]
    return hit[0] if hit else None


def explain(rec, g, market, now, team_stats=None, props=None):
    slot = rec["markets"].get(market)
    if not slot or not slot.get("history"):
        return None
    sport = str(g.get("sport") or "").lower()
    hist = slot["history"]
    current = (slot.get("last") or {}).get("v", hist[-1][1])
    mv = g.get("movement") or {}
    opening = mv.get(f"{market}_open") if market in ("spread", "total") else None
    if sport == "nhl":
        opening = None
    if num(opening):
        first, basis = float(opening), "open"
    else:
        first, basis = hist[0][1], "first saved"
    moves = changes(hist)
    first_t = when(hist[0][0])
    early = None
    if basis == "open" and abs(hist[0][1] - first) > 1e-9:
        early = (first_t, sign(hist[0][1] - first))

    min_mv = threshold(sport, market)
    net = current - first
    max_swing = max((abs(h[1] - first) for h in hist), default=0.0)
    moved = abs(net) + 1e-9 >= min_mv or max_swing + 1e-9 >= min_mv
    if not moved:
        return None

    overall = sign(net) if abs(net) + 1e-9 >= min_mv else 0
    move_text = f"{line_text(g, market, first)} → {line_text(g, market, current)}"
    label = {"spread": "Spread", "total": "Total", "moneyline": "Win chance"}[market]
    if overall:
        d_txt = direction_text(g, market, overall)
        base_summary = f"{label} moved from {line_text(g, market, first)} to {line_text(g, market, current)} ({d_txt[0].lower() + d_txt[1:]})."
    else:
        base_summary = f"{label} moved and later returned near {line_text(g, market, current)}."

    result = {
        "market": market, "from": first, "to": current, "move_text": move_text,
        "basis": basis, "moved": True, "early_timing": False, "minor_only": False,
        "summary": base_summary, "reasons": [], "market_notes": [], "context": [],
    }

    # Collect injury/suspension items separately so we can rank by impact and group by team.
    inj_items = []
    non_inj = []
    seen_players = set()

    for e in rec.get("events") or []:
        et = when(e.get("t"))
        if not et or et > now:
            continue
        if e["kind"] in ("injury", "suspension"):
            reported = when(e.get("reported"))
            use_report = bool(reported and reported <= et and hours(et, reported) <= 12)
            nt = reported if use_report else et
            imp = player_impact(g, e, team_stats, props)
            d = injury_direction(g, market, e, e["effect"], team_stats, imp)
            if not d or (overall and d != overall):
                continue
            match = timing_match(nt, moves, early, sport, d)
            if not match:
                continue
            key = f"{e['team']}|{e['player']}"
            seen_players.add(key)
            inj_items.append({
                "team": e["team"], "player": e["player"], "position": e.get("position") or "",
                "status": e.get("to") or "", "from": e.get("from"), "effect": e["effect"],
                "kind": e["kind"], "timed": not match[3], "timing": match[1],
                "match_prio": match[0], "is_early": match[3], **imp,
            })
        elif e["kind"] == "starter" and e.get("evidence") in ("confirmed", "probable"):
            match = timing_match(et, moves, early, sport)
            if match:
                timing_bit = f" ({match[1]})" if not match[3] else ""
                non_inj.append({"priority": 8.0 + match[0], "kind": "starter", "major": e["evidence"] == "confirmed", "is_early": match[3],
                                "text": f"{e['team']} listed {e['evidence']} {e.get('role') or 'starter'} changed from {e['from']} to {e['to']}{timing_bit}."})
        elif e["kind"] == "starter_confirmed" and e.get("evidence") == "confirmed":
            match = timing_match(et, moves, early, sport)
            if match:
                timing_bit = f" ({match[1]})" if not match[3] else ""
                non_inj.append({"priority": 4.5 + match[0], "kind": "starter", "major": True, "is_early": match[3],
                                "text": f"{e['team']} confirmed {e['to']} as starting {e.get('role')}{timing_bit}."})
        elif e["kind"] == "weather" and market == "total" and e.get("direction"):
            if overall and e["direction"] != overall:
                continue
            match = timing_match(et, moves, early, sport, e["direction"])
            if match:
                timing_bit = f" ({match[1]})" if not match[3] else ""
                non_inj.append({"priority": 6.5 + match[0], "kind": "weather", "major": True, "is_early": match[3],
                                "text": f"Forecast changed: {e['text']}{timing_bit}."})
        elif e["kind"] == "venue":
            match = timing_match(et, moves, early, sport)
            if match:
                timing_bit = f" ({match[1]})" if not match[3] else ""
                non_inj.append({"priority": 7.0 + match[0], "kind": "venue", "major": True, "is_early": match[3],
                                "text": f"Venue update: {e['text']}{timing_bit}."})

    # Dated injury reports cover news reported before saved line history began.
    old_news = {(p.get("team"), p.get("player")) for p in (g.get("availability_adjustment") or {}).get("players") or [] if p.get("coverage") in ("not_a_regular", "small_role")}
    tracked = {(p.get("team"), str(p.get("player"))) for p in g.get("injury_report") or [] if isinstance(p, dict) and p.get("source_checks")}
    for k, r in (injury_rows(g) or {}).items():
        if k in seen_players or (r.get("team"), r.get("player")) in old_news:      # he hasn't been playing, so the line didn't move for him
            continue
        rt = when(r.get("date"))
        if not rt or rt > now:
            continue
        group = status_group(r.get("status"))
        if group not in ("out", "pending"):
            continue
        if str(r.get("status") or "").strip().lower() in LONG_TERM_RESERVE:
            continue
        imp = player_impact(g, r, team_stats, props)
        if group == "pending" and imp["tier"] not in ("star", "key"):
            continue
        d = injury_direction(g, market, r, -1, team_stats, imp)
        if not d or (overall and d != overall):
            continue
        # A bowl tracker's date is when we read the page, not when the news broke, so it can't time a move.
        match = (0.0, "", 0.0, False) if (r["team"], r["player"]) in tracked else timing_match(rt, moves, early, sport, d)
        if not match:
            continue
        inj_items.append({
            "team": r["team"], "player": r["player"], "position": r.get("position") or "",
            "status": r.get("status") or "", "from": None, "effect": -1,
            "kind": "suspension" if is_suspended(r) else "injury",
            "timed": not match[3] and (r["team"], r["player"]) not in tracked, "timing": match[1], "match_prio": match[0], "is_early": match[3],
            **imp,
        })

    # Current severe outdoor weather for downward total moves.
    w = rec.get("weather")
    if market == "total" and w and not w.get("indoor") and net <= -min_mv and not any(c["kind"] == "weather" for c in non_inj):
        bad = []
        if num(w.get("wind")) and w["wind"] >= 15:
            bad.append(f"{fmt(round(w['wind'], 1))} mph wind")
        if num(w.get("precip")) and w["precip"] >= 60:
            bad.append(f"{fmt(round(w['precip']))}% precip chance")
        if num(w.get("temp")) and w["temp"] <= 25:
            bad.append(f"{fmt(round(w['temp']))}°F temp")
        if bad:
            roof = " (retractable roof/canopy)" if w.get("roof") in ("retractable", "canopy") else ""
            non_inj.append({"priority": 4.2, "kind": "weather", "major": True, "is_early": False,
                            "text": f"Outdoor forecast shows {' and '.join(bad)}{roof}."})

    # Rest / back-to-back / travel are known before open; keep as light schedule context.
    if market in ("spread", "moneyline") and overall:
        for rt_sig in rest_travel_signals(g):
            if team_direction(g, market, rt_sig["favored"]) == overall:
                result["context"].append(f"Schedule context (known before open): {rt_sig['text']}")

    # Book dynamics: promote multi-book steam into reasons alongside injuries.
    first_note, steam = _book_dynamics(slot, net)
    if steam:
        non_inj.append({"priority": 5.2, "kind": "steam", "major": True, "is_early": False,
                        "text": steam["text"]})

    # Public betting splits (Action Network): RLM, sharp money > tickets, or heavy one-sided action.
    splits = rec.get("splits") or normalize_splits((g.get("line_context") or {}).get("splits"))
    if splits and splits.get("num_bets", 0) >= 500 and overall and isinstance(splits.get(market), dict):
        mside, oside = _split_moved_side(market, overall)
        ms = splits[market].get(mside) if mside else None
        os_ = splits[market].get(oside) if oside else None
        if ms and os_:
            mlbl = _split_side_label(g, market, mside)
            olbl = _split_side_label(g, market, oside)
            diff = ms["money"] - ms["tickets"]
            if os_["tickets"] >= 60:
                money_bit = f" ({ms['money']}% of money is on {mlbl})" if ms["money"] >= 45 else ""
                non_inj.append({
                    "priority": 6.8, "kind": "betting_splits", "major": True, "is_early": False,
                    "text": f"Reverse line movement: the line moved toward {mlbl} despite {os_['tickets']}% of tickets on {olbl}{money_bit} (Action Network).",
                })
            elif diff >= 12 and ms["money"] >= 50:
                non_inj.append({
                    "priority": 6.2, "kind": "betting_splits", "major": True, "is_early": False,
                    "text": f"Money outpaces tickets on {mlbl}: {ms['money']}% of money on {ms['tickets']}% of tickets (Action Network).",
                })
            elif ms["money"] >= 68 or (ms["tickets"] >= 70 and ms["money"] >= 65):
                nb_bit = f" across {splits['num_bets']:,} tracked bets" if splits["num_bets"] >= 2000 else ""
                non_inj.append({
                    "priority": 5.6, "kind": "betting_splits", "major": True, "is_early": False,
                    "text": f"Heavy {mlbl} action: {ms['money']}% of money and {ms['tickets']}% of tickets are on {mlbl}{nb_bit} (Action Network).",
                })

    # Recent team news & transactions (trades, coaching changes, activations, signings/releases, resting starters).
    tn_list = rec.get("team_news") or normalize_team_news((g.get("line_context") or {}).get("team_news"))
    inj_names_lower = {norm_name(x["player"]) for x in inj_items}
    cat_labels = {
        "trade": "Trade", "coaching": "Coaching news", "suspension": "Suspension",
        "resting": "Lineup/rest news", "return": "Player return", "roster": "Roster move",
    }
    for item in tn_list[:3]:
        it_t = when(item.get("t"))
        if it_t and (it_t > now or hours(now, it_t) > 72):
            continue
        txt_norm = norm_name(item["text"])
        if item["category"] == "roster" and any(pn and len(pn) >= 6 and pn in txt_norm for pn in inj_names_lower):
            continue
        if market in ("spread", "moneyline") and overall:
            td = team_direction(g, market, item["team"])
            if item["category"] == "return" and td and td != overall:
                continue
            if item["category"] in ("suspension", "resting") and td and td == overall:
                continue
        is_early = bool(it_t and first_t and it_t < first_t)
        lbl = cat_labels.get(item["category"], "Team news")
        prio = 6.6 if item["category"] in ("trade", "coaching", "resting", "suspension") else 5.4
        non_inj.append({
            "priority": prio, "kind": "team_news", "major": True, "is_early": is_early,
            "text": end_period(f"{lbl} ({item['team']}): {item['text']} ({item.get('source') or 'ESPN'})"),
        })

    # Group injuries by team + status bucket + timing mode, sorted by player impact.
    grouped_inj = []
    if inj_items:
        buckets = {}
        for item in inj_items:
            sg = status_group(item["status"])
            bkey = (item["team"], item["kind"], sg, item["timed"], item["effect"])
            buckets.setdefault(bkey, []).append(item)
        for (tm, kind, sg, timed, effect), items in buckets.items():
            items.sort(key=lambda x: (-x["score"], -x["est_pts"], x["player"]))
            top = items[0]
            group_est = sum(x["est_pts"] for x in items[:5])
            group_score = top["score"] + sum(x["score"] * 0.35 for x in items[1:4])
            has_major = any(x["tier"] in ("star", "key") for x in items)
            is_early = any(x["is_early"] for x in items)

            if timed and len(items) == 1:
                if kind == "suspension":
                    txt = end_period(f"{player_label(top)} was suspended ({top['timing']})")
                elif top.get("from"):
                    txt = end_period(f"{player_label(top)} went from {top['from']} to {top['status']} ({top['timing']})")
                else:
                    txt = end_period(f"{player_label(top)} was listed {top['status']} ({top['timing']})")
            elif timed:
                names = join_names([x["player"] for x in items])
                verb = "was suspended" if kind == "suspension" else ("returned" if effect > 0 else f"listed {top['status']}")
                txt = end_period(f"{tm} {verb}: {names} ({top['timing']})")
            else:
                if kind == "suspension":
                    if len(items) == 1:
                        txt = end_period(f"{player_label(top)} is suspended")
                    else:
                        txt = end_period(f"{tm} has {join_names([x['player'] for x in items])} suspended")
                elif sg == "out":
                    if len(items) == 1:
                        lbl = f"{top['position']} {top['player']}".strip()
                        txt = end_period(f"{tm} is missing {lbl}")
                    else:
                        txt = end_period(f"{tm} is missing {join_names([x['player'] for x in items])}")
                else:
                    if len(items) == 1:
                        lbl = f"{top['position']} {top['player']}".strip()
                        txt = end_period(f"{tm} {lbl} is {top['status']}")
                    else:
                        txt = end_period(f"{tm} has {join_names([x['player'] for x in items])} listed {top['status']}")

            if sg == "pending":
                prio = group_score * 0.45 + (1.0 if timed else 0.0)
            else:
                prio = group_score + 2.0 + (2.0 if timed else 0.0)
            grouped_inj.append({
                "priority": prio, "kind": kind, "text": txt, "major": has_major,
                "est_pts": group_est, "is_early": is_early,
            })

    # Proportionality check: don't present minor players as the likely cause of a large move.
    total_inj_est = sum(x["est_pts"] for x in grouped_inj)
    any_major_inj = any(x["major"] for x in grouped_inj)
    any_major_non = any(x["major"] for x in non_inj)
    large_move = abs(net) + 1e-9 >= 2.5 * min_mv
    insufficient_minor = (
        bool(grouped_inj) and not any_major_inj and large_move and total_inj_est < 0.30 * abs(net)
    )

    candidates = list(non_inj)
    if not insufficient_minor:
        candidates.extend(grouped_inj)
    elif not any_major_non:
        result["minor_only"] = True


    candidates.sort(key=lambda c: -c["priority"])
    kept = candidates[:3]
    result["reasons"] = [{"kind": c["kind"], "text": c["text"]} for c in kept]
    result["early_timing"] = any(c.get("is_early") for c in kept)

    if not result["reasons"]:
        if result["minor_only"]:
            result["summary"] += " No clear cause was found for a move this size (only minor injuries matched)."
        else:
            result["summary"] += " No clear reason was found in the available data."

    # Market notes (book order, key numbers, current book consensus/outliers).
    notes = result["market_notes"]
    if first_note:
        if early:
            first_note += " Part of the move happened before we started tracking it."
        notes.append(first_note)
    if steam and not any(r["kind"] == "steam" for r in result["reasons"]):
        notes.append(steam["text"])
    kn = _crossed_key_number(sport, market, first, current)
    if kn is not None:
        notes.append(f"This move crossed or landed on the key number {fmt(kn)}.")

    qs = quotes(g, market)
    if len(qs) >= 2 and market != "moneyline":
        same = [b for b, q in qs.items() if abs(q["v"] - current) < 1e-9]
        diff = [b for b in qs if b not in same]
        if not diff:
            notes.append(f"All {len(qs)} books show {line_text(g, market, current)}.")
        else:
            if same:
                if len(diff) == 1:
                    b0 = diff[0]
                    notes.append(f"{len(same)} of {len(qs)} books have {line_text(g, market, current)}. {b0} is at {line_text(g, market, qs[b0]['v'])}.")
                else:
                    outliers = ", ".join(f"{b} {line_text(g, market, qs[b]['v'])}" for b in diff[:3])
                    notes.append(f"{len(same)} of {len(qs)} books have {line_text(g, market, current)}. The others: {outliers}.")
            else:
                outliers = ", ".join(f"{b} {line_text(g, market, qs[b]['v'])}" for b in diff[:4])
                notes.append(f"The books don't agree yet: {outliers}.")
    return result


def recent_momentum(slot, sport, market, now):
    hist = (slot or {}).get("history") or []
    if len(hist) < 2:
        return None
    last_t = when(hist[-1][0])
    if not last_t or hours(now, last_t) > 6 or last_t > now:
        return None
    cutoff = now - timedelta(hours=6)
    base = hist[0][1]
    for t, v in hist:
        if when(t) <= cutoff:
            base = v
    delta = hist[-1][1] - base
    if abs(delta) + 1e-9 >= threshold(sport, market):
        return {"delta": delta, "from": base, "to": hist[-1][1], "t": hist[-1][0]}
    return None


def book_signals(g, market, rec, now):
    sport = str(g.get("sport") or "").lower()
    qs = quotes(g, market)
    cur = current_value(g, market, qs)
    out = {"current": cur, "quotes": qs, "disagreement": None, "lagging": []}
    if cur is None or len(qs) < 2:
        return out
    th = threshold(sport, market)
    vals = [q["v"] for q in qs.values()]
    spread = max(vals) - min(vals)
    limit = th * (2 if market == "moneyline" else 1)
    if spread + 1e-9 >= limit:
        lo = min(qs, key=lambda b: qs[b]["v"])
        hi = max(qs, key=lambda b: qs[b]["v"])
        lo_n = sum(1 for v in vals if abs(v - qs[lo]["v"]) < 1e-9)
        hi_n = sum(1 for v in vals if abs(v - qs[hi]["v"]) < 1e-9)
        lean = 0
        if len(vals) >= 3:
            if hi_n >= math.ceil(len(vals) * 0.65) and hi_n > lo_n:
                lean = 1
            elif lo_n >= math.ceil(len(vals) * 0.65) and lo_n > hi_n:
                lean = -1
        out["disagreement"] = {
            "range": spread, "lean": lean,
            "text": f"Books disagree: {lo} has {line_text(g, market, qs[lo]['v'])}, while {hi} has {line_text(g, market, qs[hi]['v'])} ({len(qs)} books).",
        }

    slot = (rec.get("markets") or {}).get(market) or {}
    if len(qs) >= 3:
        for b, q in qs.items():
            others = [x["v"] for name, x in qs.items() if name != b]
            med = float(statistics.median(others))
            agree = [x for x in others if abs(x - med) < (th if market == "moneyline" else 1e-9)]
            if len(agree) < 2 or len(agree) < math.ceil(len(others) * 0.6):
                continue
            gap = med - q["v"]
            if abs(gap) + 1e-9 < (th if market != "moneyline" else th * 1.5):
                continue
            moved_others = []
            for name in qs:
                if name == b:
                    continue
                for c in changes((slot.get("books") or {}).get(name) or []):
                    if hours(now, c["t"]) <= 12 and abs(c["from"] - q["v"]) < (1.5 if market == "moneyline" else 1e-9) and c["d"] == sign(gap):
                        moved_others.append(name)
                        break
            if len(moved_others) >= 2:
                out["lagging"].append({
                    "book": b, "from": q["v"], "to": med, "direction": sign(gap),
                    "text": f"{b} is still at {line_text(g, market, q['v'])} after {', '.join(moved_others)} moved to {line_text(g, market, med)}.",
                })
    return out


TIER_LABELS = {1: "Smaller", 2: "Modest", 3: "Medium", 4: "Large", 5: "Largest"}


def pts_to_market(sport, market, spread_pts):
    """Convert a spread-point impact estimate into the target market's native units."""
    if not num(spread_pts) or spread_pts <= 0:
        return 0.0
    if market == "spread":
        return float(spread_pts)
    if market == "total":
        return float(spread_pts) * (0.75 if sport not in ("nhl", "mlb", "soccer") else 0.8)
    # moneyline: win-chance percentage points per spread point / goal
    slope = 12.0 if sport in ("nhl", "mlb", "soccer") else (2.8 if sport in ("nfl", "ncaaf") else 3.0)
    return min(18.0, float(spread_pts) * slope)


def snap_move(sport, market, v):
    if market == "moneyline":
        return max(1.0, round(v))
    if sport in ("nhl", "mlb", "soccer"):
        return max(0.25, round(v * 4) / 4)
    return max(0.5, round(v * 2) / 2)


def snap_line(sport, market, v):
    if market == "moneyline":
        return max(1.0, min(99.0, round(v * 2) / 2))
    if sport in ("nhl", "mlb", "soccer"):
        return round(v * 4) / 4
    return round(v * 2) / 2


def format_move_size(sport, market, v):
    if not num(v) or v <= 0:
        return "—"
    if market == "moneyline":
        return f"~{fmt(round(v))}%"
    if sport == "mlb":
        unit = "run" if abs(v - 1.0) < 1e-9 else "runs"
        return f"~{fmt(v)} {unit}"
    if sport in ("nhl", "soccer"):
        unit = "goal" if abs(v - 1.0) < 1e-9 else "goals"
        return f"~{fmt(v)} {unit}"
    unit = "pt" if abs(v - 1.0) < 1e-9 else "pts"
    return f"~{fmt(v)} {unit}"


def displayed_move_text(sport, market, cur, target):
    """Difference between the current line and endpoint exactly as the card displays them."""
    if not num(cur) or not num(target):
        return "0"
    if market == "moneyline":
        diff = abs(float(f"{target:.1f}") - float(f"{cur:.1f}"))
    else:
        diff = abs(float(target) - float(cur))
    diff = round(diff, 2)
    if diff <= 1e-9:
        return "0"
    if market == "moneyline":
        return f"~{fmt(diff)}%"
    return format_move_size(sport, market, diff)


def move_tier(norm_move):
    if norm_move >= 2.5:
        return 5
    if norm_move >= 1.75:
        return 4
    if norm_move >= 1.2:
        return 3
    if norm_move >= 0.75:
        return 2
    return 1

def short_player(name):
    parts = str(name or "").split()
    while len(parts) > 1 and parts[-1].lower().rstrip(".") in ("jr", "sr", "ii", "iii", "iv", "v"):
        parts.pop()
    return parts[-1] if parts else ""


def card_line(g, market, v):
    if market == "moneyline" and num(v):
        return f"{team(g, 'home')} {int(math.floor(v + 0.5))}%"
    return line_text(g, market, v)


def short_reason(kind, text, pending=None):
    """A few words for the card; the full reason and its source stay in the details."""
    t = str(text or "").strip()
    if kind == "pending_injury" and pending:
        first = pending[0][0]
        name = short_player(first["player"])
        status = str(first.get("status") or "").lower()
        status = {"day-to-day": "day-to-day", "day to day": "day-to-day", "gtd": "a game-time decision",
                  "game time decision": "a game-time decision", "game-time decision": "a game-time decision",
                  "q": "questionable", "d": "doubtful"}.get(status, status)
        if len(pending) == 1:
            return f"{name} is {status}"
        if len(pending) == 2:
            second = pending[1][0]
            other = short_player(second["player"])
            if str(second.get("status") or "").lower() == str(first.get("status") or "").lower():
                if status == "day-to-day":
                    return f"{name} and {other} are day-to-day"
                if status in ("questionable", "doubtful"):
                    return f"{name} and {other} are {status}"
            return f"{name} and {other} may miss out"
        return f"{name} and {len(pending) - 1} others uncertain"
    if kind in ("unconfirmed_starter", "expected_starter"):
        m = re.search(r"starting (\w+)", t, re.I)
        role = m.group(1) if m else "starter"
        return f"Starting {role} not confirmed"
    if kind == "recent_news":
        m = re.match(r"Recent update \([^)]*\):\s*(.*)", t)
        t = m.group(1) if m else t
        if t.startswith("forecast changed"):
            return "Weather forecast changed"
    if kind == "disagreement":
        return "Sportsbooks have different lines"
    if kind == "lagging_book":
        return "One sportsbook hasn't caught up"
    if kind == "momentum":
        m = re.match(r"Recent move:\s*(.*?)\s*→\s*(.*?)\s+in the last", t)
        if m:
            a, b = m.group(1), m.group(2)
            pa, pb = a.rsplit(" ", 1), b.rsplit(" ", 1)
            if len(pa) == 2 and len(pb) == 2 and pa[0] == pb[0]:
                b = pb[1]
            return f"Moved from {a} to {b}"
    if kind == "price_pressure":
        m = re.match(r"Prices lean toward (.+?) \(", t)
        if m:
            return f"Odds favor {m.group(1)}"
    if kind == "key_number":
        m = re.search(r"key number ([-\d.]+)", t)
        return f"Close to key number {m.group(1)}" if m else "Close to a key number"
    if kind == "weather":
        t = re.sub(r"^Outdoor forecast:\s*", "", t)
        t = re.sub(r"\s*\(changed in last 12 hr\)", "", t)
        t = t.replace(" Retractable roof/canopy.", "").replace("precip chance", "chance of rain")
        return t.rstrip(".")
    if kind == "rest":
        m = re.match(r"(.+?) is on a back-to-back", t)
        return f"{m.group(1)} playing back-to-back" if m else "Back-to-back games"
    if kind == "betting_splits":
        m = re.match(r"Heavy (.+?) action:\s*(\d+)% of money", t)
        if m:
            return f"{m.group(2)}% of money on {m.group(1)}"
        m = re.match(r"Money well above tickets on (.+?):\s*(\d+)% of money", t)
        if m:
            return f"{m.group(2)}% of money on {m.group(1)}"
    if kind == "team_news":
        m = re.match(r"Recent (.+?) news:\s*(.*)", t)
        if m:
            tm, news = m.group(1), m.group(2)
            news = re.sub(r"\s*\([^()]*\)\.?$", "", news).strip()
            if len(news.split()) <= 8:
                return news.rstrip(".")
            return f"Recent {tm} team news"
    if kind == "time":
        if "late lineup" in t:
            return "Late lineup decisions due"
        m = re.match(r"Starts in about ([\d.]+) (day|days|hours)", t)
        if m:
            n = max(1, int(math.floor(float(m.group(1)) + 0.5)))
            unit = "day" if m.group(2).startswith("day") else "hour"
            return f"Starts in {n} {unit}{'' if n == 1 else 's'}"
    t = re.sub(r"\s*\([^()]*\)", "", t).strip().rstrip(".")
    words = t.split()
    return " ".join(words[:8]) + ("…" if len(words) > 8 else "")


def forecast(rec, g, market, now, team_stats=None, props=None):
    if not pregame(g, now) or g.get("carried_snapshot"):
        return None
    sport = str(g.get("sport") or "").lower()
    if market == "spread" and sport in ("nhl", "mlb"):
        return None
    bs = book_signals(g, market, rec, now)
    cur = bs["current"]
    if cur is None:
        return None
    slot = rec["markets"].get(market) or {}
    left = hours(when(g["start_utc"]), now)
    th = threshold(sport, market)
    signals, votes, move_parts, dir_moves = [], [], [], []
    vote_reasons = []

    def add(kind, points, text, direction=0, vote=0, move_est=0.0):
        points = int(round(points))
        if points <= 0:
            return
        signals.append({"kind": kind, "points": points, "text": text})
        if move_est and move_est > 0:
            move_parts.append((kind, float(move_est)))
        if direction:
            votes.append((direction, vote or points))
            vote_reasons.append((direction, vote or points, kind))
            if move_est and move_est > 0:
                dir_moves.append((direction, float(move_est)))

    # 1. Unresolved injuries weighted by player importance (cap minor-only sum low).
    pending_raw = [r for r in (injury_rows(g) or {}).values() if status_group(r.get("status")) == "pending"]
    pending = [(r, player_impact(g, r, team_stats, props)) for r in pending_raw]
    pending.sort(key=lambda x: (-x[1]["score"], -x[1]["est_pts"], x[0]["player"]))
    if pending:
        tier_pts = {"star": 18, "key": 10, "rotation": 5, "minor": 2}
        major_pts = sum(tier_pts[imp["tier"]] for _, imp in pending[:4] if imp["tier"] in ("star", "key"))
        minor_pts = min(6, sum(tier_pts[imp["tier"]] for _, imp in pending[:4] if imp["tier"] in ("rotation", "minor")))
        pts = min(28, major_pts + minor_pts)
        shown = [r for r, imp in pending if imp["tier"] in ("star", "key")][:3] or [r for r, _ in pending[:3]]
        extra = len(pending) - len(shown)
        by_team = {}
        for r in shown:
            by_team.setdefault(r["team"], []).append(f"{r['player']} ({r['status']})")
        if len(by_team) == 1:
            tm, plist = next(iter(by_team.items()))
            summary_txt = f"{tm} {join_names(plist, cap=3, more=extra)}"
        else:
            parts = [f"{tm} {', '.join(plist)}" for tm, plist in by_team.items()]
            summary_txt = "; ".join(parts) + (f", plus {extra} more" if extra > 0 else "")
        if pts >= 4:
            team_swings = {}
            for r, imp in pending[:6]:
                # Questionable/GTD status is partially priced in; scale to remaining sit-vs-play swing (~55%).
                sw = pts_to_market(sport, market, (imp.get("est_pts") or 0.0) * 0.55)
                if sw > 0:
                    team_swings.setdefault(r["team"], []).append(sw)
            per_team = []
            for tm_sw in team_swings.values():
                tm_sw.sort(reverse=True)
                comb = tm_sw[0] + 0.5 * sum(tm_sw[1:2]) + 0.3 * sum(tm_sw[2:4])
                per_team.append(comb)
            if per_team:
                per_team.sort(reverse=True)
                inj_move = per_team[0] + (0.35 * per_team[1] if len(per_team) > 1 else 0.0)
            else:
                inj_move = 0.5 * th
            cap = 16.0 if market == "moneyline" else (1.5 if sport in ("nhl", "mlb", "soccer") else 7.5)
            inj_move = min(cap, max(0.35 * th, inj_move))
            add("pending_injury", pts, end_period(f"Unresolved status: {summary_txt}"), move_est=inj_move)

    # 2. Unconfirmed / expected starters (QB, goalie, pitcher).
    st = starters(g, props, now)
    for tm, s in (rec.get("starters") or {}).items():
        st.setdefault(tm, s)
    uncertain, expected = [], []
    for tm, s in st.items():
        status = str(s.get("status") or "").lower()
        if status in ("unconfirmed", "unannounced", "tbd", "unknown") or not s.get("name"):
            uncertain.append(f"{tm} ({s.get('name') or 'not announced'})")
        elif status in ("expected", "probable") and s.get("role") in ("goalie", "pitcher"):
            expected.append(f"{tm} {s.get('name')}")
    if uncertain:
        role = next((s.get("role") for s in st.values()), "starter")
        st_base = 3.5 if role == "quarterback" else (0.45 if market != "moneyline" else 5.0)
        st_move = pts_to_market(sport, market, st_base) if role == "quarterback" else st_base
        add("unconfirmed_starter", WEIGHTS["unconfirmed_starter"], f"Starting {role} not confirmed: {', '.join(uncertain)}.", move_est=st_move)
    elif expected and left <= 24:
        role = next((s.get("role") for s in st.values()), "starter")
        st_move = 0.25 if market != "moneyline" else 2.5
        add("expected_starter", WEIGHTS["expected_starter"], f"Listed starting {role} not yet confirmed: {', '.join(expected)}.", move_est=st_move)

    # 3. Recent news (injuries, suspensions, starter changes, weather, venue).
    recent = []
    for e in rec.get("events") or []:
        et = when(e.get("t"))
        if et and 0 <= hours(now, et) <= 3 and e.get("kind") in ("injury", "suspension", "starter", "weather", "venue"):
            if e["kind"] == "weather" and market != "total":
                continue
            if e["kind"] == "starter" and e.get("evidence") not in ("confirmed", "probable"):
                continue
            recent.append(e)
    if recent:
        e = recent[-1]
        d = 0
        pts = WEIGHTS["recent_news"]
        if e["kind"] in ("injury", "suspension"):
            imp = player_impact(g, e, team_stats, props)
            pts = {"star": 16, "key": 12, "rotation": 7, "minor": 3}[imp["tier"]]
            desc = f"{player_label(e)} {'suspended' if e['kind'] == 'suspension' else 'listed ' + str(e.get('to') or '')}"
            d = injury_direction(g, market, e, e["effect"], team_stats, imp)
        elif e["kind"] == "starter":
            desc = f"{e['team']} listed {e['evidence']} {e.get('role')} changed to {e['to']}"
            pts = 16 if e["evidence"] == "confirmed" else 7
        elif e["kind"] == "venue":
            desc = e["text"]
            pts = WEIGHTS["venue"]
        else:
            desc = f"forecast changed ({e['text']})"
            d = e.get("direction", 0)
        after = [c for c in changes(slot.get("history") or []) if c["t"] >= when(e["t"])]
        rn_move = th * (1.2 if pts >= 14 else 0.75 if pts >= 10 else 0.45)
        add("recent_news", pts, end_period(f"Recent update ({clock(e['t'])}): {desc}"), d if not after else 0, 8, move_est=rn_move)

    # 4. Book disagreement (0.5-point disagreements no longer rank near the top).
    if bs["disagreement"]:
        rng = bs["disagreement"]["range"]
        lean = bs["disagreement"]["lean"]
        if market == "moneyline":
            pts = 18 if rng >= 10.0 else 12
        elif sport in ("nhl", "mlb", "soccer"):
            if rng + 1e-9 < 1.0:
                pts = 4 if sport == "soccer" else 6
            else:
                pts = 10 if sport == "soccer" else 16
        else:
            if rng + 1e-9 >= 2.0:
                pts = 18
            elif rng + 1e-9 >= 1.5:
                pts = 14
            else:
                pts = 10
        dis_move = max(0.4 * th, 0.5 * rng)
        add("disagreement", pts, bs["disagreement"]["text"], lean if not bs["lagging"] else 0, 6 if lean else 0, move_est=dis_move)

    # 5. Lagging book (provides a clear directional vote).
    if bs["lagging"]:
        lag_d = bs["lagging"][0]["direction"]
        lag_gap = max(abs(x["to"] - x["from"]) for x in bs["lagging"][:2])
        add("lagging_book", WEIGHTS["lagging_book"], " ".join(x["text"] for x in bs["lagging"][:2]), lag_d, 12, move_est=max(0.5 * th, lag_gap))

    # 6. Recent momentum.
    mom = recent_momentum(slot, sport, market, now)
    if mom:
        mom_move = min(th, 0.4 * abs(mom["delta"]))
        add("momentum", WEIGHTS["momentum"],
            f"Recent move: {line_text(g, market, mom['from'])} → {line_text(g, market, mom['to'])} in the last 6 hours.",
            sign(mom["delta"]), 16, move_est=mom_move)

    # 7. Price pressure & NFL/NCAAF key-number hook pressure (skip fixed-line NHL puck / MLB run lines).
    price_dir = 0
    fixed_line = market == "spread" and sport in ("nhl", "mlb")
    if market != "moneyline" and not fixed_line:
        same = [q["p_a"] for q in bs["quotes"].values() if abs(q["v"] - cur) < 1e-9 and num(q.get("p_a"))]
        if len(same) >= 2:
            p = statistics.median(same)
            if p >= 0.535 or p <= 0.465:
                price_dir = 1 if p > 0.5 else -1
                if market == "spread":
                    favored = team(g, "away") if p > 0.5 else team(g, "home")
                else:
                    favored = "Over" if p > 0.5 else "Under"
                add("price_pressure", WEIGHTS["price_pressure"],
                    f"Prices lean toward {favored} ({max(p, 1 - p) * 100:.1f}% fair) at {line_text(g, market, cur)}.",
                    price_dir, 10, move_est=0.5 * th)

        if sport in ("nfl", "ncaaf") and market == "spread":
            for kn in (3.0, 7.0):
                if abs(abs(cur) - (kn - 0.5)) < 1e-9 or abs(abs(cur) - (kn + 0.5)) < 1e-9:
                    target = math.copysign(kn, cur)
                    toward_kn = sign(target - cur)
                    if price_dir == toward_kn or (bs["disagreement"] and bs["disagreement"]["lean"] == toward_kn):
                        add("key_number", WEIGHTS["key_number"],
                            f"Sitting a half-point off the key number {fmt(kn)} with market pressure toward {fmt(target)}.",
                            toward_kn, 8, move_est=0.5)
                        break

    # 8. Outdoor weather (total, plus severe wind >= 20 mph on spreads).
    w = rec.get("weather")
    if w and not w.get("indoor"):
        wind, precip, temp = w.get("wind"), w.get("precip"), w.get("temp")
        bits = []
        if num(wind) and wind >= (12 if market == "total" else 20):
            bits.append(f"{fmt(round(wind, 1))} mph wind")
        if market == "total" and num(precip) and precip >= 30:
            bits.append(f"{fmt(round(precip))}% precip chance")
        if market == "total" and num(temp) and temp <= 25:
            bits.append(f"{fmt(round(temp))}°F temp")
        wc = [e for e in rec.get("events") or [] if e.get("kind") == "weather" and when(e.get("t")) and hours(now, when(e["t"])) <= 12]
        if (market == "total" and (bits or wc)) or (market == "spread" and bits):
            text = "Outdoor forecast: " + ", ".join(bits) if bits else "Outdoor forecast changed recently"
            if wc and bits:
                text += " (changed in last 12 hr)"
            text += "."
            if w.get("roof") in ("retractable", "canopy"):
                text += " Retractable roof/canopy."
            wd = wc[-1].get("direction", 0) if wc and market == "total" else (-1 if market == "total" and ((num(wind) and wind >= 18) or (num(precip) and precip >= 65)) else 0)
            w_move = (0.5 if sport == "mlb" else (1.5 if market == "total" else 0.75)) * (1.2 if wc else 1.0)
            add("weather", WEIGHTS["weather"] + (4 if left > 24 else 0), text, wd, 8 if wd else 0, move_est=w_move)

    # 9. Rest / back-to-back uncertainty (only when linked to unresolved lineup or starter status on that team).
    if market in ("spread", "moneyline"):
        pending_teams = {r["team"] for r, _ in pending}
        uncertain_teams = {tm for tm, s in st.items()
                           if str(s.get("status") or "").lower() in ("unconfirmed", "unannounced", "tbd", "unknown") or not s.get("name")}
        for rt_sig in rest_travel_signals(g):
            if rt_sig["kind"] == "rest" and (rt_sig["team"] in pending_teams or rt_sig["team"] in uncertain_teams):
                detail = "unconfirmed starter" if rt_sig["team"] in uncertain_teams else "unresolved player availability"
                add("rest", WEIGHTS["rest_travel"], f"{rt_sig['team']} is on a back-to-back with {detail}.", move_est=0.5 * th)
                break

    # 10. Public betting splits (Action Network): sharp money > tickets or heavy lopsided money.
    splits = rec.get("splits") or normalize_splits((g.get("line_context") or {}).get("splits"))
    if splits and splits.get("num_bets", 0) >= 500 and isinstance(splits.get(market), dict):
        best_sharp = None
        best_heavy = None
        for side, vals in splits[market].items():
            diff = vals["money"] - vals["tickets"]
            if diff >= 15 and vals["money"] >= 55:
                if not best_sharp or diff > best_sharp[0]:
                    best_sharp = (diff, side, vals)
            elif vals["money"] >= 75 and splits["num_bets"] >= 1000:
                if not best_heavy or vals["money"] > best_heavy[0]:
                    best_heavy = (vals["money"], side, vals)
        if best_sharp:
            _, side, vals = best_sharp
            lbl = _split_side_label(g, market, side)
            sd = _split_side_direction(g, market, side)
            add("betting_splits", WEIGHTS["betting_splits"],
                f"Money well above tickets on {lbl}: {vals['money']}% of money on {vals['tickets']}% of tickets (Action Network).",
                sd, 10, move_est=0.8 * th)
        elif best_heavy:
            _, side, vals = best_heavy
            lbl = _split_side_label(g, market, side)
            sd = _split_side_direction(g, market, side)
            add("betting_splits", 8,
                f"Heavy {lbl} action: {vals['money']}% of money and {vals['tickets']}% of tickets (Action Network).",
                sd, 8 if market == "total" else 6, move_est=0.5 * th)

    # 11. Recent team news & transactions (trades, coaching, resting starters, returns, roster moves).
    tn_list = rec.get("team_news") or normalize_team_news((g.get("line_context") or {}).get("team_news"))
    for item in tn_list[:2]:
        it_t = when(item.get("t"))
        max_age = 48 if item["category"] in ("trade", "coaching", "resting", "suspension", "return") else 24
        if it_t and (it_t > now or hours(now, it_t) > max_age):
            continue
        pts = WEIGHTS["team_news"] if item["category"] in ("trade", "coaching", "resting", "suspension") else 7
        tn_move = th * (1.0 if pts >= WEIGHTS["team_news"] else 0.5)
        add("team_news", pts, end_period(f"Recent {item['team']} news: {item['text']} ({item.get('source') or 'ESPN'})"), move_est=tn_move)

    substantive = bool(signals)
    if left >= 48:
        add("time", WEIGHTS["time"], f"Starts in about {round(left / 24, 1):g} days, leaving time for news.")
    elif left >= 24:
        add("time", 5, f"Starts in about {round(left)} hours.")
    elif left <= 3 and (pending or uncertain):
        n = max(1, round(left))
        add("time", 6, f"Starts in about {n} hour{'s' if n != 1 else ''}; late lineup decisions are due.")

    score = min(100, sum(s["points"] for s in signals))
    pos = sum(v for d, v in votes if d > 0)
    neg = sum(v for d, v in votes if d < 0)
    direction = 1 if pos > neg and pos >= 8 else -1 if neg > pos and neg >= 8 else 0
    market_conflict = bool(market == "total" and pos and neg and not direction)
    signals.sort(key=lambda s: -s["points"])

    # Combine per-factor native move estimates with diminishing returns to avoid double-counting.
    mags = sorted((m for _, m in move_parts), reverse=True)
    if mags:
        est_raw = mags[0] + (0.45 * mags[1] if len(mags) > 1 else 0.0) + (0.25 * mags[2] if len(mags) > 2 else 0.0) + 0.15 * sum(mags[3:])
    else:
        est_raw = 0.0
    est_cap = 20.0 if market == "moneyline" else (2.0 if sport in ("nhl", "mlb", "soccer") else 9.0)
    est_raw = min(est_cap, est_raw)
    est_move = snap_move(sport, market, est_raw) if est_raw > 0 else 0.0
    norm_move = round(est_raw / th, 2) if th > 0 and est_raw > 0 else 0.0
    tier = move_tier(norm_move)
    tier_label = TIER_LABELS[tier]
    level = "Higher" if tier >= 4 else "Moderate" if tier == 3 else "Lower"

    # Possible closing scenarios / ranges (never a single-point forecast, since point estimates lost to stay-put).
    # Range width stays consistent with est_move.
    projected_close = None
    cond_who, cond_single, cond_dir = None, False, 0
    if substantive and est_move > 0:
        pend_major = [(r, imp) for r, imp in pending if imp["tier"] in ("star", "key")]
        pend_teams = {r["team"] for r, _ in pend_major}
        if len(pend_teams) == 1 and market in ("spread", "moneyline"):
            ptm = next(iter(pend_teams))
            sit_dir = -team_direction(g, market, ptm)
            if sit_dir:
                sit_step = snap_move(sport, market, 0.75 * est_move)
                play_step = snap_move(sport, market, max(0.25 * est_move, est_move - sit_step))
                sit_val = snap_line(sport, market, cur + sit_dir * sit_step)
                play_val = snap_line(sport, market, cur - sit_dir * play_step)
                lo, hi = min(sit_val, play_val), max(sit_val, play_val)
                top_names = [r["player"] for r, _ in pend_major if r["team"] == ptm]
                if len(top_names) == 1:
                    cond_who, cond_single, cond_dir = top_names[0], True, sit_dir
                    txt = f"If {cond_who} sits: ~{line_text(g, market, sit_val)}; plays: ~{line_text(g, market, play_val)}"
                else:
                    cond_who, cond_single, cond_dir = f"{ptm} players", False, sit_dir
                    txt = f"If {ptm} questionable players sit: ~{line_text(g, market, sit_val)}; play: ~{line_text(g, market, play_val)}"
                projected_close = {"kind": "conditional", "value": None, "low": lo, "high": hi, "text": txt}
        if market == "total" and not market_conflict:
            total_pending = pend_major or [(r, imp) for r, imp in pending[:6] if imp["tier"] == "rotation"]
            groups = {-1: [], 1: []}
            for r, imp in total_pending:
                rr = dict(r)
                if not rr.get("position"):
                    ps = lookup_player_stats(g, r, team_stats)
                    if ps and ps.get("pos"):
                        rr["position"] = ps["pos"]
                d = injury_direction(g, "total", rr, -1, team_stats, imp)
                if d:
                    groups[d].append((r, imp))
            weights = {d: sum(max(0.01, imp.get("est_pts") or 0) for _, imp in rows) for d, rows in groups.items()}
            total_weight = weights[-1] + weights[1]
            sit_dir = -1 if weights[-1] >= weights[1] else 1
            dominant = total_weight > 0 and weights[sit_dir] / total_weight >= 0.7
            if dominant and (not direction or direction == sit_dir):
                chosen = groups[sit_dir]
                sit_step = snap_move(sport, market, 0.75 * est_move)
                play_step = snap_move(sport, market, max(0.25 * est_move, est_move - sit_step))
                sit_val = snap_line(sport, market, cur + sit_dir * sit_step)
                play_val = snap_line(sport, market, cur - sit_dir * play_step)
                teams = list(dict.fromkeys(r["team"] for r, _ in chosen))
                if len(chosen) == 1:
                    cond_who, cond_single = chosen[0][0]["player"], True
                    txt = f"If {cond_who} sits: ~{line_text(g, market, sit_val)}; plays: ~{line_text(g, market, play_val)}"
                else:
                    who_team = " and ".join(teams)
                    cond_who, cond_single = f"{who_team} players", False
                    txt = f"If {who_team} questionable players sit: ~{line_text(g, market, sit_val)}; play: ~{line_text(g, market, play_val)}"
                cond_dir = sit_dir
                projected_close = {"kind": "conditional", "value": None, "low": min(sit_val, play_val),
                                   "high": max(sit_val, play_val), "text": txt}
            elif dominant and direction and direction != sit_dir:
                # Current market lean and a possible injury outcome point opposite ways.
                chosen = groups[sit_dir]
                teams = list(dict.fromkeys(r["team"] for r, _ in chosen))
                cond_who = chosen[0][0]["player"] if len(chosen) == 1 else f"{' and '.join(teams)} players"
                cond_single = len(chosen) == 1
                cond_dir = sit_dir
        if projected_close is None:
            if direction:
                fwd = snap_move(sport, market, 0.75 * est_move)
                back = snap_move(sport, market, max(0.0, est_move - fwd)) if est_move > fwd else 0.0
                a = snap_line(sport, market, cur - direction * back)
                b = snap_line(sport, market, cur + direction * fwd)
                lo, hi = min(a, b), max(a, b)
            else:
                half = snap_move(sport, market, 0.5 * est_move)
                lo, hi = snap_line(sport, market, cur - half), snap_line(sport, market, cur + half)
            if abs(hi - lo) < 1e-9:
                step = snap_move(sport, market, 0.5 * th)
                lo, hi = snap_line(sport, market, cur - step), snap_line(sport, market, cur + step)
            projected_close = {"kind": "range", "value": None, "low": lo, "high": hi, "text": f"{line_text(g, market, lo)} to {line_text(g, market, hi)}"}
        span = round(abs(projected_close["high"] - projected_close["low"]), 2)
        if span > 0:
            est_move = snap_move(sport, market, span)

    # Use natural estimated closing lines, keeping the actual current spread or total.
    if projected_close:
        def natural(v):
            if market == "moneyline":
                return float(max(1, min(99, math.floor(v + 0.5))))
            if sport in ("nhl", "mlb", "soccer"):
                return math.floor(v * 2 + 0.5) / 2
            return math.floor(v * 2 + 0.5) / 2

        old_lo, old_hi = projected_close["low"], projected_close["high"]
        new_lo, new_hi = natural(old_lo), natural(old_hi)
        # Don't collapse a small range or erase movement on either side of the current line.
        old_asym = sign(max(0, cur - old_lo) - max(0, old_hi - cur))
        new_asym = sign(max(0, cur - new_lo) - max(0, new_hi - cur))
        lo_n, hi_n = old_lo, old_hi
        if new_lo < new_hi and old_asym == new_asym and all(
            sign(old - cur) == sign(new - cur) or abs(old - cur) < 1e-9
            for old, new in ((old_lo, new_lo), (old_hi, new_hi))
        ):
            lo_n, hi_n = new_lo, new_hi
        if projected_close["kind"] == "conditional" and cond_who:
            sit_n = hi_n if cond_dir > 0 else lo_n
            play_n = lo_n if cond_dir > 0 else hi_n
            who = short_player(cond_who) if cond_single else cond_who
            rows = [
                {"label": f"If {who} {'sits' if cond_single else 'sit'}", "value": card_line(g, market, sit_n), "direction": cond_dir},
                {"label": "If he plays" if cond_single else "If they play", "value": card_line(g, market, play_n), "direction": -cond_dir},
            ]
        else:
            a_n, b_n = card_line(g, market, lo_n), card_line(g, market, hi_n)
            if market == "moneyline":
                b_n = f"{int(math.floor(hi_n + 0.5))}%"
            elif market == "spread" and hi_n != 0:
                b_n = f"{hi_n:+g}"
            rows = [{"label": "Possible close", "value": f"{a_n} to {b_n}", "direction": 0}]
        projected_close["rows"] = rows
        projected_close["now"] = card_line(g, market, cur)

    if projected_close and projected_close["kind"] == "range" and cond_who and direction and cond_dir != direction:
        who = short_player(cond_who) if cond_single else cond_who
        verb = "sits" if cond_single else "sit"
        if market == "total":
            projected_close["note"] = f"{'Could rise' if cond_dir > 0 else 'Could drop'} if {who} {verb}"
    for sg in signals:
        sg["short"] = short_reason(sg["kind"], sg["text"], pending).replace("day-to-day", "day‑to‑day")

    # Structured lean & two-sided swing summary for prominent UI display.
    lean = None
    if projected_close:
        lo_p, hi_p = projected_close["low"], projected_close["high"]
        if market == "total":
            side_a, label_a, sw_a = "under", "Under", max(0.0, round(cur - lo_p, 2))
            side_b, label_b, sw_b = "over", "Over", max(0.0, round(hi_p - cur, 2))
        elif market == "spread":
            side_a, label_a, sw_a = "away", team(g, "away"), max(0.0, round(hi_p - cur, 2))
            side_b, label_b, sw_b = "home", team(g, "home"), max(0.0, round(cur - lo_p, 2))
        else:
            side_a, label_a, sw_a = "away", team(g, "away"), max(0.0, round(cur - lo_p, 2))
            side_b, label_b, sw_b = "home", team(g, "home"), max(0.0, round(hi_p - cur, 2))
        def endpoint(side):
            if market == "total":
                return hi_p if side == "over" else lo_p
            if market == "spread":
                return hi_p if side == "away" else lo_p
            return lo_p if side == "away" else hi_p

        a_text = displayed_move_text(sport, market, cur, endpoint(side_a)) if sw_a > 1e-9 else "0"
        b_text = displayed_move_text(sport, market, cur, endpoint(side_b)) if sw_b > 1e-9 else "0"
        swings = {
            "a_side": side_a, "a_label": label_a, "a_val": sw_a, "a_text": a_text,
            "b_side": side_b, "b_label": label_b, "b_val": sw_b, "b_text": b_text,
        }
        condition = f"If {cond_who} {'sits' if cond_single else 'sit'}" if cond_who else ""
        if direction:
            if market == "total":
                l_side = "over" if direction > 0 else "under"
            elif market == "spread":
                l_side = "away" if direction > 0 else "home"
            else:
                l_side = "home" if direction > 0 else "away"
            l_lbl = label_a if l_side == side_a else label_b
            l_sw = sw_a if l_side == side_a else sw_b
            l_text = a_text if l_side == side_a else b_text
            l_norm = round(l_sw / th, 2) if th > 0 else 0.0
            detail = condition if (cond_who and cond_dir == direction) else ""
            if market == "total" and not detail:
                reasons = {
                    "betting_splits": "Betting action", "price_pressure": "Betting prices",
                    "momentum": "Recent line move", "lagging_book": "Other sportsbooks",
                    "disagreement": "Other sportsbooks", "weather": "Weather forecast",
                    "recent_news": "Recent news", "key_number": "Key number",
                }
                supporting = [reasons[k] for d, _, k in sorted(vote_reasons, key=lambda x: -x[1])
                              if d == direction and k in reasons]
                supporting = list(dict.fromkeys(supporting))
                if supporting:
                    detail = " and ".join(supporting[:1] + [x[0].lower() + x[1:] for x in supporting[1:2]])
            if cond_who and cond_dir != direction:
                other_side = side_b if l_side == side_a else side_a
                other_sw = sw_b if l_side == side_a else sw_a
                if other_sw > 1e-9:
                    if market == "total":
                        opposite = "Could rise" if cond_dir > 0 else "Could drop"
                    else:
                        opposite = "Could move toward " + (label_a if other_side == side_a else label_b)
                    detail = f"{opposite} if {cond_who} {'sits' if cond_single else 'sit'}"
            lean = {
                "kind": "market", "side": l_side, "team": l_lbl, "direction": direction,
                "label": f"Leans {l_lbl}" if market == "total" else f"Leans toward {l_lbl}",
                "detail": detail,
                "move_text": f"up to {l_text}" if l_sw > 1e-9 else "",
                "norm_lean": l_norm, "strong": bool(l_norm >= 1.5), "swings": swings,
            }
        elif projected_close["kind"] == "conditional" and (
            abs(sw_a - sw_b) + 1e-9 >= 0.4 * th
            or (market == "total" and cond_dir and (sw_b if cond_dir > 0 else sw_a) > (sw_a if cond_dir > 0 else sw_b))
        ):
            l_side = side_a if sw_a > sw_b else side_b
            l_lbl = label_a if l_side == side_a else label_b
            l_sw = max(sw_a, sw_b)
            l_text = a_text if l_side == side_a else b_text
            l_norm = round(l_sw / th, 2) if th > 0 else 0.0
            l_dir = cond_dir
            if market == "total":
                l_dir = 1 if l_side == "over" else -1
            elif market == "spread":
                l_dir = 1 if l_side == "away" else -1
            else:
                l_dir = 1 if l_side == "home" else -1
            if cond_who and l_dir != cond_dir:
                condition = f"If {cond_who} {'plays' if cond_single else 'play'}"
            lean = {
                "kind": "conditional", "side": l_side, "team": l_lbl, "direction": l_dir,
                "label": f"Bigger {l_lbl} swing" if market == "total" else f"Bigger swing toward {l_lbl}",
                "detail": condition,
                "move_text": f"up to {l_text}",
                "norm_lean": l_norm, "strong": bool(l_norm >= 1.5), "swings": swings,
            }
        else:
            lean = {
                "kind": "neutral", "side": None, "team": None, "direction": 0,
                "label": "Could go either way", "detail": "", "move_text": "",
                "norm_lean": 0.0, "strong": False, "swings": swings,
            }

    return {
        "market": market, "line": cur, "line_text": line_text(g, market, cur), "score": score, "level": level,
        "tier": tier, "tier_label": tier_label, "est_move": est_move, "est_move_text": format_move_size(sport, market, est_move),
        "norm_move": norm_move, "projected_close": projected_close, "lean": lean,
        "direction": direction, "direction_text": direction_text(g, market, direction),
        "signals": signals, "substantive": substantive,
    }


def record_prediction(state, g, f, now):
    """Keep the first substantive forecast at each signal tier for later evaluation."""
    if not f.get("substantive"):
        return
    k = f"{key_of(g)}|{f['market']}|{f['level']}"
    preds = state.setdefault("predictions", {})
    if k in preds:
        return
    start = when(g.get("start_utc"))
    hrs = round(hours(start, now), 2) if start else None
    preds[k] = {"game": key_of(g), "sport": g.get("sport"), "market": f["market"], "t": iso(now),
                "start_utc": g["start_utc"], "hours_to_start": hrs, "line": f["line"], "score": f["score"],
                "level": f["level"], "tier": f.get("tier"), "est_move": f.get("est_move"), "norm_move": f.get("norm_move"),
                "projected_close": f.get("projected_close"), "direction": f["direction"],
                "signals": [s["kind"] for s in f["signals"]], "last_line": f["line"], "last_t": iso(now),
                "any_move": False, "status": "pending"}


def grade_predictions(state, now):
    preds = state.setdefault("predictions", {})
    totals = state.setdefault("evaluation", {})
    for k in list(preds):
        p = preds[k]
        start = when(p.get("start_utc"))
        rec = state["games"].get(p["game"])
        if rec and rec.get("start_utc"):
            start = when(rec["start_utc"]) or start
        if p.get("status") == "pending" and rec and start:
            slot = rec["markets"].get(p["market"]) or {}
            last = slot.get("last") or {}
            lt = when(last.get("t"))
            if lt and when(p["t"]) < lt < start:
                p["last_line"], p["last_t"] = last["v"], last["t"]
                for h in slot.get("history") or []:
                    ht = when(h[0])
                    if ht and when(p["t"]) < ht < start and abs(h[1] - p["line"]) + 1e-9 >= threshold(p["sport"], p["market"]):
                        p["any_move"] = True
        if p.get("status") == "pending" and start and now >= start:
            if when(p["last_t"]) > when(p["t"]):
                delta = p["last_line"] - p["line"]
                p["status"] = "graded"
                p["moved"] = bool(p.get("any_move"))
                p["close_delta"] = round(delta, 2)
                th_p = threshold(p["sport"], p["market"])
                realized_norm = round(abs(delta) / th_p, 2) if th_p > 0 else 0.0
                p["realized_norm_move"] = realized_norm
                bucket = totals.setdefault(p["level"], {"n": 0, "moved": 0, "directional": 0, "correct": 0})
                bucket["n"] += 1
                bucket["moved"] += int(p["moved"])
                if p["direction"] and abs(delta) + 1e-9 >= th_p:
                    bucket["directional"] += 1
                    bucket["correct"] += int(sign(delta) == p["direction"])
                pc = p.get("projected_close") or {}
                proj_stats = totals.setdefault("projected_close", {"range_n": 0, "range_hit": 0, "centered_hit": 0})
                if pc.get("kind") in ("range", "conditional") and num(pc.get("low")) and num(pc.get("high")):
                    w = abs(pc["high"] - pc["low"])
                    half_w = w / 2.0
                    proj_stats["range_n"] += 1
                    proj_stats["range_hit"] += int(pc["low"] - 1e-9 <= p["last_line"] <= pc["high"] + 1e-9)
                    proj_stats["centered_hit"] += int(p["line"] - half_w - 1e-9 <= p["last_line"] <= p["line"] + half_w + 1e-9)
            else:
                p["status"] = "ungraded"
        if start and now - start > timedelta(days=14):
            del preds[k]


def update(state, dash, now, props=None, prices=None, team_stats=None):
    state.setdefault("version", VERSION)
    state.setdefault("games", {})
    state.setdefault("predictions", {})
    published = {}
    prices = prices or {}
    for g in dash.get("slate") or []:
        if not isinstance(g, dict) or not g.get("away") or not g.get("home") or g.get("event_id") is None:
            continue
        k = key_of(g)
        rec = state["games"].get(k)
        if rec is None:
            if not pregame(g, now):
                continue
            rec = new_record(g)
            seed(rec, g, prices.get(k), now)
            state["games"][k] = rec
        try:
            observe(rec, g, now, props)
            if not pregame(g, now) and rec.get("published"):
                exps = rec["published"].get("explanations") or {}
                if exps:
                    published[k] = {"start_utc": g.get("start_utc"), "explanations": exps, "forecasts": {}}
                continue
            explanations, forecasts = {}, {}
            for m in MARKETS:
                e = explain(rec, g, m, now, team_stats=team_stats, props=props)
                if e and e.get("moved"):
                    explanations[m] = e
                f = forecast(rec, g, m, now, team_stats=team_stats, props=props)
                if f:
                    record_prediction(state, g, f, now)
                    if f.get("substantive"):
                        forecasts[m] = f
            if explanations or forecasts:
                published[k] = {"start_utc": g.get("start_utc"), "explanations": explanations, "forecasts": forecasts}
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            print(f"Line insights skipped {k}: {type(exc).__name__}: {exc}", file=sys.stderr)

    grade_predictions(state, now)

    for k in list(state["games"]):
        rec = state["games"][k]
        start = when(rec.get("start_utc"))
        if start and now - start > timedelta(days=3):
            del state["games"][k]
            continue
        if k in published:
            rec["published"] = {"explanations": published[k]["explanations"]}
        elif start and start <= now and rec.get("published"):
            exps = rec["published"].get("explanations") or {}
            if exps:
                published[k] = {"start_utc": rec["start_utc"], "explanations": exps, "forecasts": {}}

    state["updated_at"] = iso(now)
    return {"version": VERSION, "updated_at": iso(now), "experimental": True, "games": published,
            "evaluation": copy.deepcopy(state.get("evaluation") or {})}


def add_weather(dash, now):
    """Fill missing outdoor forecasts from the free Open-Meteo service, using the pipeline's cache."""
    try:
        import config
        from data import weather
    except Exception:
        return
    failures = 0
    for g in dash.get("slate") or []:
        sport = g.get("sport")
        if sport not in ("nfl", "mlb") or not pregame(g, now) or g.get("carried_snapshot"):
            continue
        ctx = g.get("line_context") or {}
        if ctx.get("weather"):
            continue
        venue = g.get("football_venue") or {}
        if venue.get("indoor") or venue.get("neutral") or g.get("neutral"):
            continue
        start = when(g.get("start_utc"))
        if not start or hours(start, now) > 24 * 7:
            continue
        v = (config.STADIUMS.get(sport) or {}).get(team(g, "home"))
        if not v or v.roof == "dome":
            continue
        if failures >= 2:
            break
        try:
            w = weather.game_weather(sport, team(g, "home"), start, False)
            if w:
                g["line_context"] = {**ctx, "weather": normalize_weather(w)}
        except Exception as exc:
            failures += 1
            print(f"Line insights weather unavailable: {type(exc).__name__}", file=sys.stderr)


def add_betting_splits(dash, now):
    """Fetch free public betting splits (tickets % and money %) from Action Network v2 scoreboard."""
    try:
        import requests
    except ImportError:
        return
    pregames = [g for g in dash.get("slate") or [] if isinstance(g, dict) and pregame(g, now) and not g.get("carried_snapshot")]
    if not pregames:
        return
    by_sport_date = {}
    for g in pregames:
        sp = str(g.get("sport") or "").lower()
        if sp not in ("nfl", "nba", "nhl", "mlb", "ncaaf", "ncaab", "soccer"):
            continue
        st = when(g.get("start_utc"))
        if not st or hours(st, now) > 48:
            continue
        d_et = st.astimezone(ET).strftime("%Y%m%d")
        by_sport_date.setdefault((sp, d_et), []).append(g)

    an_map = {}
    failures = 0
    for (sp, d_et) in sorted(by_sport_date):
        if failures >= 3:
            break
        params = {"date": d_et, "period": "game"}
        if sp == "ncaab":
            params["division"] = "D1"
        try:
            r = requests.get(f"{ACTION_BASE}/{sp}", params=params, headers=HTTP_HEADERS, timeout=10)
            if r.status_code != 200:
                continue
            data = r.json()
        except Exception as exc:
            failures += 1
            print(f"Line insights splits unavailable ({sp}): {type(exc).__name__}", file=sys.stderr)
            continue
        for ag in data.get("games") or []:
            tmap = {t.get("id"): str(t.get("abbr") or "").upper() for t in (ag.get("teams") or []) if isinstance(t, dict)}
            hm = tmap.get(ag.get("home_team_id"))
            aw = tmap.get(ag.get("away_team_id"))
            if not hm or not aw:
                continue
            mkts = ag.get("markets") or {}
            book = mkts.get("15") or next((v for k, v in mkts.items() if k != "30" and isinstance(v, dict) and v.get("event")), None)
            if not isinstance(book, dict):
                continue
            ev = book.get("event") or {}
            raw = {"num_bets": ag.get("num_bets") or 0}
            for mt in MARKETS:
                sides = {}
                for item in ev.get(mt) or []:
                    if not isinstance(item, dict) or item.get("line_status") == "alt":
                        continue
                    bi = item.get("bet_info")
                    if not isinstance(bi, dict):
                        continue
                    tp = (bi.get("tickets") or {}).get("percent")
                    mp = (bi.get("money") or {}).get("percent")
                    side = str(item.get("side") or "").lower()
                    if side and num(tp) and num(mp) and (tp > 0 or mp > 0):
                        sides[side] = {"tickets": tp, "money": mp}
                if len(sides) >= 2:
                    raw[mt] = sides
            norm = normalize_splits(raw)
            if norm:
                for av in _abbr_variants(aw):
                    for hv in _abbr_variants(hm):
                        an_map[(sp, av, hv)] = norm

    for g in pregames:
        ctx = g.get("line_context") or {}
        if ctx.get("splits"):
            continue
        sp = str(g.get("sport") or "").lower()
        aw, hm = team(g, "away").upper(), team(g, "home").upper()
        found = an_map.get((sp, aw, hm))
        if not found:
            for av in _abbr_variants(aw):
                for hv in _abbr_variants(hm):
                    if (sp, av, hv) in an_map:
                        found = an_map[(sp, av, hv)]
                        break
                if found:
                    break
        if found:
            g["line_context"] = {**ctx, "splits": found}


def _classify_news(headline):
    if not headline or _NEWS_FLUFF_RE.search(headline):
        return None
    for cat, rx in _NEWS_CATEGORY_RES:
        if rx.search(headline):
            return cat
    return None


def _classify_tx(desc):
    if not desc or _TX_MINOR_RE.search(desc):
        return None
    for cat, rx in _TX_MAJOR_RES:
        if rx.search(desc):
            return cat
    return None


def add_team_news(dash, now):
    """Fetch recent relevant team news and roster transactions from free public ESPN endpoints."""
    try:
        import requests
    except ImportError:
        return
    pregames = [g for g in dash.get("slate") or [] if isinstance(g, dict) and pregame(g, now) and not g.get("carried_snapshot")]
    if not pregames:
        return
    slate_teams = {}
    sports = set()
    for g in pregames:
        sp = str(g.get("sport") or "").lower()
        if sp not in ESPN_LEAGUE_PATHS:
            continue
        sports.add(sp)
        for side in ("home", "away"):
            canon = team(g, side).upper()
            for v in _abbr_variants(canon):
                slate_teams[(sp, v)] = canon

    by_team = {}
    failures = 0
    for sp in sorted(sports):
        if failures >= 3:
            break
        path = ESPN_LEAGUE_PATHS[sp]
        try:
            r = requests.get(f"{ESPN_BASE}/{path}/news", params={"limit": 40}, headers=HTTP_HEADERS, timeout=10)
            if r.status_code == 200:
                for a in r.json().get("articles") or []:
                    pub = when(a.get("published"))
                    if not pub or pub > now or hours(now, pub) > 48:
                        continue
                    hl = str(a.get("headline") or "").strip()
                    cat = _classify_news(hl)
                    if not cat:
                        continue
                    for c in a.get("categories") or []:
                        if c.get("type") != "team":
                            continue
                        abbr = str((c.get("team") or {}).get("abbreviation") or "").upper()
                        canon = slate_teams.get((sp, abbr))
                        if canon:
                            by_team.setdefault((sp, canon), []).append({
                                "team": canon, "category": cat, "text": hl, "t": iso(pub), "source": "ESPN",
                            })
        except Exception as exc:
            failures += 1
            print(f"Line insights news unavailable ({sp}): {type(exc).__name__}", file=sys.stderr)

        if sp in ("nfl", "nba", "nhl", "mlb"):
            try:
                r2 = requests.get(f"{ESPN_BASE}/{path}/transactions", params={"limit": 50}, headers=HTTP_HEADERS, timeout=10)
                if r2.status_code == 200:
                    for tx in r2.json().get("transactions") or []:
                        dt = when(tx.get("date"))
                        if not dt or dt > now or hours(now, dt) > 72:
                            continue
                        abbr = str((tx.get("team") or {}).get("abbreviation") or "").upper()
                        canon = slate_teams.get((sp, abbr))
                        if not canon:
                            continue
                        desc = str(tx.get("description") or "").strip()
                        for sent in [s.strip() for s in re.split(r"(?<=[.])\s+", desc) if s.strip()]:
                            cat = _classify_tx(sent)
                            if cat:
                                by_team.setdefault((sp, canon), []).append({
                                    "team": canon, "category": cat, "text": sent.rstrip("."), "t": iso(dt), "source": "ESPN",
                                })
            except Exception as exc:
                failures += 1
                print(f"Line insights transactions unavailable ({sp}): {type(exc).__name__}", file=sys.stderr)

    for g in pregames:
        ctx = g.get("line_context") or {}
        if ctx.get("team_news"):
            continue
        sp = str(g.get("sport") or "").lower()
        items = []
        for side in ("away", "home"):
            canon = team(g, side).upper()
            items.extend(by_team.get((sp, canon), [])[:2])
        norm = normalize_team_news(items)
        if norm:
            g["line_context"] = {**ctx, "team_news": norm}

def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dashboard", type=Path, required=True)
    ap.add_argument("--data-dir", type=Path, required=True)
    ap.add_argument("--props", type=Path)
    ap.add_argument("--no-weather", action="store_true")
    args = ap.parse_args(argv)
    now = datetime.now(timezone.utc)
    dash = json.loads(args.dashboard.read_text())
    state_path = args.data_dir / "line_insights_state.json"
    state = load_json(state_path, {}) or {}
    props = None
    try:
        props = load_json(args.props or args.data_dir / "props.json", {})
    except (OSError, ValueError):
        props = {}
    team_stats = load_team_stats(args.data_dir)
    if not args.no_weather:
        add_weather(dash, now)
        add_betting_splits(dash, now)
        add_team_news(dash, now)
    out = update(state, dash, now, props=props, prices=price_index(args.data_dir), team_stats=team_stats)
    write_json(state_path, state)
    write_json(args.data_dir / "line_insights.json", out)
    print(f"Line insights: {len(out['games'])} games, {len(state.get('predictions') or {})} recorded forecasts")


if __name__ == "__main__":
    main()
