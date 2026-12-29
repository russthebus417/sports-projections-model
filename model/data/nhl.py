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
        raw = http.get(url, as_json=False, cache_seconds=900, timeout=20)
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
