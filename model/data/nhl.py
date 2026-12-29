"""Official NHL API (api-web.nhle.com), no key."""
from __future__ import annotations

from data import http

BASE = "https://api-web.nhle.com/v1"


def schedule(date: str | None = None) -> dict:
    """Week schedule starting at date (YYYY-MM-DD) or 'now'."""
    return http.get(f"{BASE}/schedule/{date or 'now'}")


def games_on(date: str) -> list[dict]:
    j = schedule(date)
    for day in j.get("gameWeek", []):
        if day.get("date") == date:
            return day.get("games", [])
    return []


def standings(date: str | None = None) -> dict:
    return http.get(f"{BASE}/standings/{date or 'now'}")


def club_stats(team_abbrev: str) -> dict:
    return http.get(f"{BASE}/club-stats/{team_abbrev}/now")


def dailyfaceoff_starting_goalies(date_str: str) -> dict[str, dict]:
    """Fetch Daily Faceoff starting goalies for YYYY-MM-DD with explicit confirmation status.

    Returns {team_abbr: {"name": str, "status": "confirmed"|"expected"|"unconfirmed", "details": str}}.
    Never raises on network/parse failures (returns {} so callers fall back cleanly).
    """
    import json
    import re
    import config

    url = f"https://www.dailyfaceoff.com/starting-goalies/{date_str}"
    try:
        raw = http.get(url, as_json=False, cache_seconds=240, timeout=20)
        html = raw.decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw)
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
        if not m:
            return {}
        data = json.loads(m.group(1))
        games = data.get("props", {}).get("pageProps", {}).get("data", []) or []
    except Exception:
        return {}

    out: dict[str, dict] = {}
    seen = set()
    duplicates = set()
    for g in games:
        if not isinstance(g, dict):
            continue
        for side in ("home", "away"):
            ab_raw = g.get(f"{side}TeamAbbreviation") or ""
            name = (g.get(f"{side}GoalieName") or "").strip()
            other = "away" if side == "home" else "home"
            opponent = g.get(f"{other}TeamAbbreviation")
            if not ab_raw or not opponent:
                continue
            ab = config.norm_nhl(ab_raw)
            if ab in seen:
                duplicates.add(ab)
            seen.add(ab)
            if not name or ab == config.norm_nhl(opponent):
                continue
            strength = (g.get(f"{side}NewsStrengthName") or "").strip().lower()
            if strength in ("confirmed", "confirmed starter"):
                status = "confirmed"
            elif "likely" in strength or "expect" in strength or "project" in strength:
                status = "expected"
            else:
                status = "expected" if name else "unconfirmed"
            out[ab] = {
                "name": name,
                "opponent": config.norm_nhl(opponent),
                "side": side,
                "game_date": date_str,
                "source": "Daily Faceoff",
                "source_url": url,
                "reported_at": g.get(f"{side}NewsCreatedAt"),
                "status": status,
                "strength_raw": strength or None,
                "details": (g.get(f"{side}NewsDetails") or "")[:200],
            }
    return {k: v for k, v in out.items() if k not in duplicates}


def espn_starting_goalies(date_str: str) -> dict[str, dict]:
    """The same shape from ESPN's scoreboard, which also marks each goalie expected or confirmed. {} when it can't be read."""
    import config
    from data import espn
    try: j = http.get(f"{espn.SITE}/{config.SPORTS['nhl'].espn_path}/scoreboard", params={"dates": date_str.replace("-", "")}, cache_seconds=120, timeout=15)
    except Exception: return {}
    out, seen, twice = {}, set(), set()
    for e in j.get("events") or []:
        sides = {c.get("homeAway"): c for c in ((e.get("competitions") or [{}])[0].get("competitors") or [])}
        if set(sides) != {"home", "away"}: continue
        ab = {s: config.norm_nhl((c.get("team") or {}).get("abbreviation") or "") for s, c in sides.items()}
        for s, c in sides.items():
            if ab[s] in seen: twice.add(ab[s])
            seen.add(ab[s]); p = next((x for x in c.get("probables") or [] if x.get("name") == "probableStartingGoalie"), None) or {}; name = (p.get("athlete") or {}).get("displayName")
            kind = str((p.get("status") or {}).get("type") or "").lower()
            if name and kind in ("confirmed", "expected"):
                out[ab[s]] = {"name": name, "opponent": ab["away" if s == "home" else "home"], "side": s, "game_date": date_str, "source": "ESPN", "source_url": f"https://www.espn.com/nhl/game/_/gameId/{e.get('id')}", "reported_at": None, "status": kind}
    return {k: v for k, v in out.items() if k not in twice}


def starting_goalies(date_str: str) -> dict[str, dict]:
    """Daily Faceoff and ESPN together: the first of them to confirm a goalie counts. agreed: both expect the same man."""
    import unicodedata
    key = lambda s: "".join(c for c in unicodedata.normalize("NFKD", s or "").casefold() if c.isalnum())
    a, b = dailyfaceoff_starting_goalies(date_str), espn_starting_goalies(date_str); out = {}
    for t in set(a) | set(b):
        x, y = a.get(t), b.get(t)
        out[t] = x if x and x["status"] == "confirmed" else y if y and y["status"] == "confirmed" else {**x, "agreed": True} if x and y and key(x["name"]) == key(y["name"]) else x or y
    return out
