"""Plain-language context for observed line moves and an experimental ranking of lines that may move.

Separate from the projection models. Uses published dashboard data, saved free price history and free
Open-Meteo forecasts. Explanations are possible reasons, never proven causes.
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

VERSION = "li_v1"
ET = ZoneInfo("America/New_York")
MARKETS = ("spread", "total", "moneyline")
BOOKS = {
    "draftkings": "DraftKings", "dk": "DraftKings", "draftkings (espn)": "DraftKings", "espn_draftkings": "DraftKings",
    "fanduel": "FanDuel", "betmgm": "BetMGM", "caesars": "Caesars", "williamhill_us": "Caesars",
    "betrivers": "BetRivers", "pinnacle": "Pinnacle", "betonline": "BetOnline", "betonlineag": "BetOnline",
}
PENDING = {"questionable", "doubtful", "day-to-day", "day to day", "game time decision", "game-time decision", "gtd", "q", "d"}
OUT = {"out", "ir", "injured reserve", "injured list", "il", "suspended", "suspension", "inactive", "pup", "physically unable to perform"}
AVAILABLE = {"active", "available", "healthy", "probable"}
OFFENSE = {"QB", "RB", "FB", "WR", "TE", "OT", "T", "G", "OG", "C", "OL"}
DEFENSE = {"DE", "DT", "DL", "NT", "LB", "OLB", "ILB", "MLB", "CB", "S", "SS", "FS", "DB", "EDGE"}

WEIGHTS = {
    "recent_news": 14,
    "unconfirmed_starter": 16,
    "expected_starter": 5,
    "disagreement": 20,
    "lagging_book": 12,
    "momentum": 20,
    "price_pressure": 10,
    "weather": 10,
    "time": 10,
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
        return "Direction unclear"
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


def status_group(s):
    s = str(s or "").strip().lower()
    if s in OUT:
        return "out"
    if s in PENDING:
        return "pending"
    if s in AVAILABLE:
        return "available"
    return s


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
            "position": str(r.get("position") or ""), "date": r.get("date"),
        }
    return out


def importance(g, r):
    sport, pos = g.get("sport"), str(r.get("position") or "").upper()
    if (sport in ("nfl", "ncaaf") and pos == "QB") or (sport == "nhl" and pos == "G") or (sport == "mlb" and pos in ("SP", "P")):
        base = 3.0
    elif sport in ("nfl", "ncaaf") and pos in ("WR", "RB", "TE", "OT", "T", "DE", "CB"):
        base = 1.5
    else:
        base = 1.0
    for d in g.get("drivers") or []:
        d = str(d)
        m = re.search(r"(-?\d+(?:\.\d+)?)\s*pts", d)
        if m and r["player"] in d:
            v = abs(float(m.group(1)))
            scale = 0.15 if sport == "nhl" else 0.5 if sport == "mlb" else 1.0
            base = max(base, 1.0 + min(3.0, v / scale / 1.5))
    for sc in g.get("scenarios") or []:
        if isinstance(sc, dict) and sc.get("player") == r["player"]:
            base = max(base, 1.8)
    return base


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
            if m and m.group(1) in teams:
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
    for k, step, label, unit in (("wind", 5, "wind", " mph"), ("precip", 25, "chance of precipitation", "%"), ("temp", 10, "temperature", "°F")):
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
            "start_utc": g.get("start_utc"), "markets": {}, "injuries": None, "starters": {}, "weather": None,
            "events": [], "last_seen": None}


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
        # Moneyline probabilities wiggle constantly; keep changes of at least one percentage point.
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
        if isinstance(old, dict) and old:
            for k, r in injuries.items():
                before = old.get(k)
                bg = status_group(before.get("status")) if before else None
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
                add_event(rec, {"t": t, "kind": "injury", "team": r["team"], "player": r["player"],
                                "position": r["position"], "from": before.get("status") if before else None,
                                "to": r["status"], "effect": effect,
                                "reported": iso(reported) if reported and reported <= now else None})
            # A player disappearing from a feed is not treated as a confirmed return.
            merged = dict(old)
            merged.update(injuries)
            rec["injuries"] = merged
        else:
            rec["injuries"] = injuries

    st = starters(g, props, now)
    for tm, s in st.items():
        before = rec["starters"].get(tm)
        if before and before.get("name") and s.get("name") and before["name"] != s["name"]:
            add_event(rec, {"t": t, "kind": "starter", "team": tm, "role": s.get("role"),
                            "from": before["name"], "to": s["name"]})
        elif before and before.get("status") != s.get("status") and s.get("status") == "confirmed":
            add_event(rec, {"t": t, "kind": "starter_confirmed", "team": tm, "role": s.get("role"), "to": s.get("name")})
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


def injury_direction(g, market, r, effect):
    """Expected market direction if a player becomes less (-1) or more (+1) available."""
    t = r.get("team")
    if market in ("spread", "moneyline"):
        favored = t if effect > 0 else opponent(g, t)
        return team_direction(g, market, favored)
    sport, pos = g.get("sport"), str(r.get("position") or "").upper()
    if sport in ("nfl", "ncaaf"):
        if pos in OFFENSE:
            return effect
        if pos in DEFENSE:
            return -effect
        return 0
    if (sport == "nhl" and pos == "G") or (sport == "mlb" and pos in ("P", "SP", "RP")):
        return -effect
    if sport in ("nba", "ncaab", "nhl", "mlb", "soccer"):
        return effect
    return 0


def timing_match(news_t, moves, early, sport, d=0):
    """Return (priority, text, direction) when news timing lines up with an observed move."""
    best = None
    before_window = 12 if sport in ("nfl", "ncaaf") else 6
    for mv in moves:
        if d and d != mv["d"]:
            continue
        gap = hours(mv["t"], news_t)  # positive: news before the observed move
        if 0 <= gap <= before_window:
            mins = round(gap * 60)
            span = f"{mins} min" if mins < 60 else f"{gap:.1f} hr"
            text = (f"reported {clock(news_t)}, {span} before the move was seen at {clock(mv['t'])}" if mins
                    else f"reported at the same update as the move, {clock(mv['t'])}")
            cand = (3 if gap <= 3 else 2, text, mv["d"])
        elif -1 <= gap < 0:
            cand = (1.5, f"reported {clock(news_t)}, shortly after the move was seen at {clock(mv['t'])}", mv["d"])
        else:
            continue
        if best is None or cand[0] > best[0]:
            best = cand
    if best:
        return best
    if early and (not d or d == early[1]):
        window = timedelta(days=5 if sport in ("nfl", "ncaaf") else 3)
        if early[0] - window <= news_t <= early[0]:
            return (1, f"reported {clock(news_t)}, before saved line history began (opening time unknown)", early[1])
    return None


def seen(text):
    return text.replace("reported", "first seen by Russdex", 1)


def explain(rec, g, market, now):
    slot = rec["markets"].get(market)
    if not slot or not slot.get("history"):
        return None
    sport = g.get("sport")
    hist = slot["history"]
    current = (slot.get("last") or {}).get("v", hist[-1][1])
    mv = g.get("movement") or {}
    opening = mv.get(f"{market}_open") if market in ("spread", "total") else None
    # The site notes that NHL opening numbers in this feed are unreliable.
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
    net = current - first
    moved = abs(net) > 1e-9 or bool(moves)
    if market == "moneyline":
        moved = abs(net) >= 1.0 or any(abs(h[1] - first) >= 1.0 for h in hist)
    result = {"market": market, "from": first, "to": current, "basis": basis, "moved": moved,
              "reasons": [], "market_notes": [], "context": []}
    label = {"spread": "Spread", "total": "Total", "moneyline": "Win chance"}[market]
    if not moved:
        result["summary"] = f"{label} has not moved from {'the opening line' if basis == 'open' else 'the first saved line'}."
        return result
    if abs(net) > 1e-9:
        direction = direction_text(g, market, sign(net))
        direction = direction[0].lower() + direction[1:]
        result["summary"] = f"{label} moved from {line_text(g, market, first)} to {line_text(g, market, current)} ({direction})."
    else:
        result["summary"] = f"{label} moved and later returned to {line_text(g, market, current)}."

    candidates = []

    def consider(priority, text, kind, d, match):
        if not match:
            return
        overall = sign(net)
        if d and overall and d != overall:
            return
        candidates.append({"priority": priority + match[0], "text": text, "kind": kind})

    seen_players = set()
    for e in rec.get("events") or []:
        et = when(e.get("t"))
        if not et or et > now:
            continue
        if e["kind"] == "injury":
            reported = when(e.get("reported"))
            use_report = bool(reported and reported <= et and hours(et, reported) <= 12)
            nt = reported if use_report else et
            d = injury_direction(g, market, e, e["effect"])
            if not d:
                continue
            match = timing_match(nt, moves, early, sport, d)
            change = f"changed from {e['from']} to {e['to']}" if e.get("from") else f"was newly listed as {e['to']}"
            if match:
                timing = match[1] if use_report else seen(match[1])
                consider(3 + importance(g, e) / 2, f"{player_label(e)} {change}; {timing}. This may have contributed.", "injury", d, match)
                seen_players.add(f"{e['team']}|{e['player']}")
        elif e["kind"] == "starter":
            match = timing_match(et, moves, early, sport)
            if match:
                consider(6, f"{e['team']} starting {e.get('role') or 'player'} changed from {e['from']} to {e['to']}; "
                            + seen(match[1]) + ". This may have contributed.", "starter", 0, match)
        elif e["kind"] == "starter_confirmed":
            match = timing_match(et, moves, early, sport)
            if match:
                consider(3, f"{e['team']} confirmed {e['to']} as starting {e.get('role')}; " + seen(match[1]) + ".", "starter", 0, match)
        elif e["kind"] == "weather" and market == "total" and e.get("direction"):
            match = timing_match(et, moves, early, sport, e["direction"])
            if match:
                consider(5, f"The forecast changed: {e['text']}; " + seen(match[1]) + ". This may have affected the total.",
                         "weather", e["direction"], match)

    # Dated reports cover news from before this feature began tracking changes.
    for k, r in (injury_rows(g) or {}).items():
        if k in seen_players:
            continue
        rt = when(r.get("date"))
        if not rt or rt > now:
            continue
        group = status_group(r.get("status"))
        if group not in ("out", "pending"):
            continue
        # Long-term reserve listings are usually already reflected in the line.
        if str(r.get("status") or "").lower() in ("ir", "injured reserve", "injured list", "il", "pup", "physically unable to perform"):
            continue
        imp = importance(g, r)
        if group == "pending" and imp < 1.8:
            continue
        d = injury_direction(g, market, r, -1)
        if not d:
            continue
        match = timing_match(rt, moves, early, sport, d)
        if match:
            consider(1 + imp / 2 - (1 if group == "pending" else 0),
                     f"{player_label(r)} is listed as {r['status']}; {match[1]}. This may have contributed.", "injury", d, match)

    w = rec.get("weather")
    if market == "total" and w and not w.get("indoor") and net < 0 and not any(c["kind"] == "weather" for c in candidates):
        bad = []
        if num(w.get("wind")) and w["wind"] >= 15:
            bad.append(f"wind {fmt(round(w['wind'], 1))} mph")
        if num(w.get("precip")) and w["precip"] >= 60:
            bad.append(f"{fmt(round(w['precip']))}% chance of precipitation")
        if bad:
            roof = " The venue has a retractable roof or canopy." if w.get("roof") in ("retractable", "canopy") else ""
            candidates.append({"priority": 1.5, "kind": "weather",
                               "text": f"The current outdoor forecast shows {' and '.join(bad)}, which could be consistent with a lower total. The forecast's timing relative to this move is unknown.{roof}"})

    candidates.sort(key=lambda c: -c["priority"])
    result["reasons"] = [{"kind": c["kind"], "text": c["text"]} for c in candidates[:3]]
    if not result["reasons"]:
        result["summary"] += " No clear reason was found in the available data."

    # Background schedule context is not presented as the cause of a timed move.
    context = result["context"]
    if market in ("spread", "moneyline") and net:
        tired = []
        for c in g.get("context_chips") or []:
            if isinstance(c, dict) and c.get("kind") == "rest":
                m = re.match(r"(\S+) back-to-back", str(c.get("text") or ""))
                if m:
                    tired.append(m.group(1))
        for d in g.get("drivers") or []:
            m = re.match(r"(\S+) (?:road )?B2B$", str(d))
            if m:
                tired.append(m.group(1))
        tired = list(dict.fromkeys(t for t in tired if opponent(g, t)))
        if len(tired) == 1 and team_direction(g, market, opponent(g, tired[0])) == sign(net):
            context.append(f"Schedule context: {tired[0]} is on a back-to-back, and the line moved toward {opponent(g, tired[0])}. This schedule was likely known beforehand.")
        travel = ((g.get("nba_inputs") or {}).get("travel") or {})
        for side in ("home", "away"):
            tr = travel.get(side) or {}
            other = travel.get("away" if side == "home" else "home") or {}
            if num(tr.get("miles")) and tr["miles"] >= 1000 and num(tr.get("hours_between_starts")) and tr["hours_between_starts"] <= 48:
                if not num(other.get("miles")) or tr["miles"] - other["miles"] >= 500:
                    tm = team(g, side)
                    if team_direction(g, market, opponent(g, tm)) == sign(net):
                        context.append(f"Travel context: {tm} traveled about {int(round(tr['miles'])):,} miles with {fmt(round(tr['hours_between_starts'], 1))} hours between starts. This was likely known beforehand.")

    book_moves = []
    for b, series in (slot.get("books") or {}).items():
        for c in changes(series):
            book_moves.append({**c, "book": b})
    book_moves.sort(key=lambda c: c["t"])
    direction = sign(net)
    relevant = [c for c in book_moves if not direction or c["d"] == direction]
    notes = result["market_notes"]
    if relevant:
        first_move = relevant[0]
        leaders = list(dict.fromkeys(c["book"] for c in relevant if c["t"] == first_move["t"]))
        followers = list(dict.fromkeys(c["book"] for c in relevant if c["t"] > first_move["t"] and c["book"] not in leaders))
        if len(leaders) == 1:
            text = f"{leaders[0]} was the first book seen moving this way, at {clock(first_move['t'])}."
        else:
            text = f"{' and '.join(leaders) if len(leaders) == 2 else ', '.join(leaders[:-1]) + ', and ' + ', '.join(leaders[-1:])} were first seen moving this way together, at {clock(first_move['t'])}."
        if followers:
            text += f" Later seen moving the same way: {', '.join(followers)}."
        if early:
            text += " Part of the overall move happened before these snapshots began."
        notes.append(text)

        best, best_t = [], None
        for i, c in enumerate(relevant):
            window = [x for x in relevant[i:] if timedelta(0) <= x["t"] - c["t"] <= timedelta(minutes=60) and x["d"] == c["d"]]
            names = list(dict.fromkeys(x["book"] for x in window))
            if len(names) > len(best):
                best, best_t = names, c["t"]
        if len(best) >= 3:
            notes.append(f"Possible steam move: {len(best)} books ({', '.join(best)}) moved the same way within an hour starting {clock(best_t)}.")

    qs = quotes(g, market)
    if len(qs) >= 2 and market != "moneyline":
        same = [b for b, q in qs.items() if abs(q["v"] - current) < 1e-9]
        diff = [b for b in qs if b not in same]
        if not diff:
            notes.append(f"All {len(qs)} books with current quotes show {line_text(g, market, current)}.")
        else:
            outliers = ", ".join(f"{b} ({line_text(g, market, qs[b]['v'])})" for b in diff[:4])
            if same:
                notes.append(f"{len(same)} of {len(qs)} books show the consensus {line_text(g, market, current)}; different: {outliers}.")
            else:
                notes.append(f"The consensus {line_text(g, market, current)} is between the books' lines: {outliers}.")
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
    sport = g.get("sport")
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
        out["disagreement"] = {"range": spread, "text": f"Books disagree: {lo} has {line_text(g, market, qs[lo]['v'])}, while {hi} has {line_text(g, market, qs[hi]['v'])} ({len(qs)} books)."}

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
                out["lagging"].append({"book": b, "from": q["v"], "to": med, "direction": sign(gap),
                                       "text": f"{b} still shows {line_text(g, market, q['v'])} after {', '.join(moved_others)} moved to {line_text(g, market, med)}. {b} may follow."})
    return out


def forecast(rec, g, market, now):
    if not pregame(g, now) or g.get("carried_snapshot"):
        return None
    sport = g.get("sport")
    bs = book_signals(g, market, rec, now)
    cur = bs["current"]
    if cur is None:
        return None
    slot = rec["markets"].get(market) or {}
    left = hours(when(g["start_utc"]), now)
    signals, votes = [], []

    def add(kind, points, text, direction=0, vote=0):
        points = int(round(points))
        if points <= 0:
            return
        signals.append({"kind": kind, "points": points, "text": text})
        if direction:
            votes.append((direction, vote or points))

    pending = [r for r in (injury_rows(g) or {}).values() if status_group(r.get("status")) == "pending"]
    pending.sort(key=lambda r: -importance(g, r))
    if pending:
        pts = min(32, sum(min(16, 5 * importance(g, r)) for r in pending[:4]))
        names = ", ".join(f"{player_label(r)} ({r['status']})" for r in pending[:3])
        more = f" and {len(pending) - 3} more" if len(pending) > 3 else ""
        add("pending_injury", pts, f"Unresolved availability: {names}{more}. A final decision could move this line.")

    st = starters(g, None, now)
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
        add("unconfirmed_starter", WEIGHTS["unconfirmed_starter"], f"Starting {role} not confirmed: {', '.join(uncertain)}.")
    elif expected and left <= 24:
        role = next((s.get("role") for s in st.values()), "starter")
        add("expected_starter", WEIGHTS["expected_starter"], f"Listed starting {role}: {', '.join(expected)}. Listed as expected or probable, not confirmed.")

    recent = []
    for e in rec.get("events") or []:
        et = when(e.get("t"))
        if et and 0 <= hours(now, et) <= 3 and e.get("kind") in ("injury", "starter", "weather"):
            if e["kind"] == "weather" and market != "total":
                continue
            recent.append(e)
    if recent:
        e = recent[-1]
        if e["kind"] == "injury":
            desc = f"{player_label(e)} listed as {e['to']}"
            d = injury_direction(g, market, e, e["effect"])
        elif e["kind"] == "starter":
            desc = f"{e['team']} starting {e.get('role')} changed to {e['to']}"
            d = 0
        else:
            desc = f"forecast changed ({e['text']})"
            d = e.get("direction", 0)
        after = [c for c in changes(slot.get("history") or []) if c["t"] >= when(e["t"])]
        add("recent_news", WEIGHTS["recent_news"], f"Recent news at {clock(e['t'])}: {desc}. Some books may still be adjusting.",
            d if not after else 0, 6)

    if bs["disagreement"]:
        rng = bs["disagreement"]["range"]
        th = threshold(sport, market)
        # Soccer books often post different handicaps; give that difference a smaller weight.
        base = 12 if sport == "soccer" else WEIGHTS["disagreement"]
        add("disagreement", base + (8 if rng >= 2 * th and market != "moneyline" and sport != "soccer" else 0), bs["disagreement"]["text"])

    if bs["lagging"]:
        add("lagging_book", WEIGHTS["lagging_book"], " ".join(x["text"] for x in bs["lagging"][:2]))

    mom = recent_momentum(slot, sport, market, now)
    if mom:
        add("momentum", WEIGHTS["momentum"],
            f"Recent momentum: {line_text(g, market, mom['from'])} to {line_text(g, market, mom['to'])} within the last 6 hours; last change seen {clock(mom['t'])}.",
            sign(mom["delta"]))

    if market != "moneyline":
        same = [q["p_a"] for q in bs["quotes"].values() if abs(q["v"] - cur) < 1e-9 and num(q.get("p_a"))]
        if len(same) >= 2:
            p = statistics.median(same)
            if p >= 0.535 or p <= 0.465:
                d = 1 if p > 0.5 else -1
                if market == "spread":
                    favored = team(g, "away") if p > 0.5 else team(g, "home")
                else:
                    favored = "Over" if p > 0.5 else "Under"
                add("price_pressure", WEIGHTS["price_pressure"],
                    f"At the current line, prices lean toward {favored} ({max(p, 1-p)*100:.1f}% after removing the books' margin). The line itself could adjust.", d)

    w = rec.get("weather")
    if market == "total" and w and not w.get("indoor"):
        wind, precip = w.get("wind"), w.get("precip")
        bits = []
        if num(wind) and wind >= 12:
            bits.append(f"wind {fmt(round(wind, 1))} mph")
        if num(precip) and precip >= 30:
            bits.append(f"{fmt(round(precip))}% chance of precipitation")
        wc = [e for e in rec.get("events") or [] if e.get("kind") == "weather" and when(e.get("t")) and hours(now, when(e["t"])) <= 12]
        if bits or wc:
            text = "Outdoor forecast: " + ", ".join(bits) if bits else "The outdoor forecast changed recently"
            if wc and bits:
                text += "; it changed in the last 12 hours"
            text += ". Further forecast changes could affect the total."
            if w.get("roof") in ("retractable", "canopy"):
                text += " The venue has a retractable roof or canopy."
            add("weather", WEIGHTS["weather"] + (4 if left > 24 else 0), text)

    substantive = bool(signals)
    if left >= 48:
        add("time", WEIGHTS["time"], f"Starts in about {round(left / 24, 1):g} days, leaving more time for news and line changes.")
    elif left >= 24:
        add("time", 6, f"Starts in about {round(left)} hours, leaving time for more news.")
    elif left <= 3 and (pending or uncertain):
        n = max(1, round(left))
        add("time", 6, f"Starts in about {n} hour{'s' if n != 1 else ''}, when late lineup and injury decisions are often settled.")

    score = min(100, sum(s["points"] for s in signals))
    pos = sum(v for d, v in votes if d > 0)
    neg = sum(v for d, v in votes if d < 0)
    direction = 1 if pos > neg and pos >= 10 else -1 if neg > pos and neg >= 10 else 0
    signals.sort(key=lambda s: -s["points"])
    level = "Higher" if score >= 45 else "Moderate" if score >= 25 else "Lower"
    return {"market": market, "line": cur, "line_text": line_text(g, market, cur), "score": score, "level": level,
            "direction": direction, "direction_text": direction_text(g, market, direction),
            "signals": signals, "substantive": substantive}


def record_prediction(state, g, f, now):
    """Keep the first forecast for each game and market unchanged for later evaluation."""
    k = f"{key_of(g)}|{f['market']}"
    preds = state.setdefault("predictions", {})
    if k in preds:
        return
    preds[k] = {"game": key_of(g), "sport": g.get("sport"), "market": f["market"], "t": iso(now),
                "start_utc": g["start_utc"], "line": f["line"], "score": f["score"], "level": f["level"],
                "direction": f["direction"], "signals": [s["kind"] for s in f["signals"]],
                "last_line": f["line"], "last_t": iso(now), "any_move": False, "status": "pending"}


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
                bucket = totals.setdefault(p["level"], {"n": 0, "moved": 0, "directional": 0, "correct": 0})
                bucket["n"] += 1
                bucket["moved"] += int(p["moved"])
                if p["direction"] and abs(delta) + 1e-9 >= threshold(p["sport"], p["market"]):
                    bucket["directional"] += 1
                    bucket["correct"] += int(sign(delta) == p["direction"])
            else:
                p["status"] = "ungraded"
        if start and now - start > timedelta(days=14):
            del preds[k]


def update(state, dash, now, props=None, prices=None):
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
                published[k] = {"start_utc": g.get("start_utc"), "explanations": rec["published"].get("explanations") or {}, "forecasts": {}}
                continue
            explanations, forecasts = {}, {}
            for m in MARKETS:
                e = explain(rec, g, m, now)
                if e:
                    explanations[m] = e
                f = forecast(rec, g, m, now)
                if f:
                    forecasts[m] = f
                    record_prediction(state, g, f, now)
            published[k] = {"start_utc": g.get("start_utc"), "explanations": explanations, "forecasts": forecasts}
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            print(f"Line insights skipped {k}: {type(exc).__name__}: {exc}", file=sys.stderr)

    grade_predictions(state, now)

    # Keep the last pregame explanation for games that have started.
    for k in list(state["games"]):
        rec = state["games"][k]
        start = when(rec.get("start_utc"))
        if start and now - start > timedelta(days=3):
            del state["games"][k]
            continue
        if k in published:
            rec["published"] = {"explanations": published[k]["explanations"]}
        elif start and start <= now and rec.get("published"):
            published[k] = {"start_utc": rec["start_utc"], "explanations": rec["published"].get("explanations") or {}, "forecasts": {}}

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
    # A damaged state file stops this optional step rather than erasing the saved record.
    state = load_json(state_path, {}) or {}
    props = None
    try:
        props = load_json(args.props or args.data_dir / "props.json", {})
    except (OSError, ValueError):
        props = {}
    if not args.no_weather:
        add_weather(dash, now)
    out = update(state, dash, now, props=props, prices=price_index(args.data_dir))
    write_json(state_path, state)
    write_json(args.data_dir / "line_insights.json", out)
    print(f"Line insights: {len(out['games'])} games, {len(state.get('predictions') or {})} recorded forecasts")


if __name__ == "__main__":
    main()
