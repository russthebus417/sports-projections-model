"""The Odds API (https://the-odds-api.com) multi-book odds provider.

Reads ODDS_API_KEY from the environment (optional; never raises if missing).

Credit cost (verified against The Odds API v4 docs, Dec 2026):
  cost = [number of markets] x [number of regions]
  The optional `bookmakers` parameter overrides `regions`, and every group of 10
  bookmakers counts as 1 region. Requesting
  bookmakers=draftkings,fanduel,betmgm,williamhill_us,betonlineag,pinnacle (6 books)
  with markets=h2h,spreads,totals therefore costs 3 credits per sport call,
  versus 6 credits for regions=us,eu.

A local TTL cache (default 10 minutes) avoids spending credits on repeated scans,
and every live call's x-requests-remaining / x-requests-used / x-requests-last
headers are logged to SQLite (odds_api_usage) and stdout.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

import config
from data.books import canonical_book
from data.types import MarketLine

BASE = "https://api.the-odds-api.com/v4"
SPORT_KEYS = {
    "nfl": "americanfootball_nfl",
    "nba": "basketball_nba",
    "nhl": "icehockey_nhl",
    "mlb": "baseball_mlb",
}
BOOKMAKERS = ("draftkings", "fanduel", "betmgm", "williamhill_us", "betonlineag", "pinnacle")
MARKETS = ("h2h", "spreads", "totals")
DEFAULT_TTL = 600
CACHE_DIR = config.CACHE_DIR / "odds_api"


def api_key() -> str | None:
    return os.environ.get("ODDS_API_KEY") or None


def estimate_cost(markets=MARKETS, bookmakers=BOOKMAKERS, regions: str | None = None) -> int:
    if bookmakers:
        region_units = -(-len(bookmakers) // 10)  # ceil(n/10)
    else:
        region_units = len([r for r in (regions or "us").split(",") if r])
    return len(markets) * region_units


def _cache_file(sport: str, params: dict) -> Path:
    key = json.dumps({"sport": sport, **{k: v for k, v in params.items() if k != "apiKey"}}, sort_keys=True)
    return CACHE_DIR / (hashlib.sha1(key.encode()).hexdigest() + ".json")


def _log_usage(sport: str, status: int | None, headers: dict, cost_est: int, cached: bool, note: str = "") -> None:
    rem = headers.get("x-requests-remaining")
    used = headers.get("x-requests-used")
    last = headers.get("x-requests-last")
    if not cached:
        print(f"[odds-api] {sport}: HTTP {status} cost={last or cost_est} used={used} remaining={rem} {note}".rstrip(),
              file=sys.stderr)
    try:
        from storage import db
        con = db.connect()
        db.log_odds_api_usage(con, sport=sport, status=status, remaining=rem, used=used, last_cost=last,
                              cached=cached, note=note)
        con.commit()
        con.close()
    except Exception as e:  # logging must never break a scan
        print(f"[odds-api] usage log failed: {e!r}", file=sys.stderr)


def fetch_sport_odds(sport: str, *, fresh: bool = False, ttl: int = DEFAULT_TTL,
                     bookmakers=BOOKMAKERS, regions: str | None = None,
                     markets=MARKETS) -> tuple[list[dict] | None, dict]:
    """Return (events, meta). events is None when unavailable (no key, error)."""
    key = api_key()
    sport_key = SPORT_KEYS.get(sport)
    meta = {"provider": "the-odds-api", "sport": sport, "cached": False, "cost_estimate": estimate_cost(markets, bookmakers, regions)}
    if not sport_key:
        meta["error"] = f"unsupported sport {sport}"
        return None, meta
    if not key:
        meta["error"] = "ODDS_API_KEY not set"
        return None, meta
    params = {"markets": ",".join(markets), "oddsFormat": "american", "dateFormat": "iso"}
    if bookmakers:
        params["bookmakers"] = ",".join(bookmakers)
    else:
        params["regions"] = regions or "us,eu"
    cf = _cache_file(sport, params)
    if not fresh and cf.exists() and time.time() - cf.stat().st_mtime < ttl:
        try:
            payload = json.loads(cf.read_text())
            meta.update(cached=True, fetched_at=payload.get("fetched_at"), usage=payload.get("usage"))
            return payload["events"], meta
        except (ValueError, KeyError):
            pass
    try:
        r = requests.get(f"{BASE}/sports/{sport_key}/odds/", params={**params, "apiKey": key},
                         headers={"User-Agent": config.USER_AGENT, "Accept-Encoding": "gzip"}, timeout=config.HTTP_TIMEOUT)
    except requests.RequestException as e:
        meta["error"] = f"request failed: {type(e).__name__}"
        _log_usage(sport, None, {}, meta["cost_estimate"], False, meta["error"])
        return None, meta
    hdrs = {k.lower(): v for k, v in r.headers.items()}
    usage = {k: hdrs.get(k) for k in ("x-requests-remaining", "x-requests-used", "x-requests-last")}
    meta.update(status=r.status_code, usage=usage)
    if r.status_code != 200:
        try:
            msg = r.json().get("message")
        except ValueError:
            msg = r.text[:200]
        meta["error"] = f"HTTP {r.status_code}: {msg}"
        _log_usage(sport, r.status_code, hdrs, meta["cost_estimate"], False, meta["error"])
        return None, meta
    try:
        events = r.json()
    except ValueError:
        meta["error"] = "invalid JSON"
        return None, meta
    _log_usage(sport, r.status_code, hdrs, meta["cost_estimate"], False)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cf.write_text(json.dumps({"fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                              "usage": usage, "events": events}))
    meta["fetched_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return events, meta


def _price(x):
    try:
        return int(round(float(x)))
    except (TypeError, ValueError):
        return None


def parse_event(ev: dict) -> dict:
    """Normalize one Odds API event into {home_team, away_team, commence_time, lines:[MarketLine]}."""
    home, away = ev.get("home_team"), ev.get("away_team")
    lines: list[MarketLine] = []
    for bm in ev.get("bookmakers") or []:
        book = canonical_book(bm.get("key") or bm.get("title"))
        lu = bm.get("last_update")
        ln = MarketLine(book=book, source="the-odds-api", last_update=lu,
                        timestamp_source="source_timestamp" if lu else "retrieval_fallback")
        for mk in bm.get("markets") or []:
            outs = mk.get("outcomes") or []
            if mk.get("key") == "h2h":
                for o in outs:
                    if o.get("name") == home:
                        ln.ml_home = _price(o.get("price"))
                    elif o.get("name") == away:
                        ln.ml_away = _price(o.get("price"))
            elif mk.get("key") == "spreads":
                for o in outs:
                    if o.get("name") == home:
                        ln.spread_home = float(o["point"]) if o.get("point") is not None else None
                        ln.spread_home_price = _price(o.get("price"))
                    elif o.get("name") == away:
                        ln.spread_away_price = _price(o.get("price"))
            elif mk.get("key") == "totals":
                for o in outs:
                    if (o.get("name") or "").lower() == "over":
                        ln.total = float(o["point"]) if o.get("point") is not None else None
                        ln.over_price = _price(o.get("price"))
                    elif (o.get("name") or "").lower() == "under":
                        ln.under_price = _price(o.get("price"))
        lines.append(ln)
    commence = None
    if ev.get("commence_time"):
        commence = datetime.fromisoformat(ev["commence_time"].replace("Z", "+00:00")).astimezone(timezone.utc)
    return {"id": ev.get("id"), "home_team": home, "away_team": away, "commence_time": commence, "lines": lines}


def sport_lines(sport: str, *, fresh: bool = False, ttl: int = DEFAULT_TTL) -> tuple[list[dict] | None, dict]:
    events, meta = fetch_sport_odds(sport, fresh=fresh, ttl=ttl)
    if events is None:
        return None, meta
    return [parse_event(e) for e in events], meta
