"""Choose and attach multi-book odds to ESPN games.

Priority:
  1. The Odds API, when ODDS_API_KEY is set (adds Pinnacle + BetOnline).
  2. Action Network public JSON (free; DraftKings, FanDuel, BetMGM, Caesars).
  3. ESPN DraftKings (already on the Game from the scoreboard).
"""
from __future__ import annotations

import re
from datetime import datetime

from data import multibook_free, odds_api
from data.books import canonical_book
from data.types import Game, MarketLine


def _norm_name(s: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _match(game: Game, events: list[dict]) -> dict | None:
    h, a = _norm_name(game.home.name), _norm_name(game.away.name)
    cands = [e for e in events if _norm_name(e.get("home_team")) == h and _norm_name(e.get("away_team")) == a]
    if not cands:
        # tolerate naming differences (e.g. "LA Clippers" vs "Los Angeles Clippers") by nickname
        hn, an = _norm_name(game.home.name.split()[-1]), _norm_name(game.away.name.split()[-1])
        cands = [e for e in events
                 if _norm_name(e.get("home_team")).endswith(hn) and _norm_name(e.get("away_team")).endswith(an)]
    if not cands:
        return None
    def gap(e):
        ct = e.get("commence_time")
        return abs((ct - game.start_utc).total_seconds()) if isinstance(ct, datetime) else 1e12
    best = min(cands, key=gap)
    return best if gap(best) <= 6 * 3600 else None


def _espn_lines(game: Game) -> list[MarketLine]:
    out = []
    for ln in game.lines:
        key = canonical_book(ln.book)
        if key == "draftkings":
            key = "espn_draftkings"
        ln.book = key
        ln.source = ln.source or "espn"
        out.append(ln)
    return out


def attach_multibook(sport: str, day: str, games: list[Game], *, fresh: bool = False,
                     provider: str = "auto") -> dict:
    """Replace each game's lines with multi-book quotes when available.

    Returns a status dict describing the provider used and books seen.
    """
    status = {"provider": "espn", "books": [], "matched": 0, "games": len(games), "notes": []}
    events = checked = None
    if provider in ("auto", "oddsapi") and odds_api.api_key():
        events, meta = odds_api.sport_lines(sport, fresh=fresh)
        if events is not None:
            status["provider"] = "the-odds-api"
            status["usage"] = meta.get("usage")
            status["cached"] = meta.get("cached")
        else:
            status["notes"].append(f"The Odds API unavailable: {meta.get('error')}")
    elif provider in ("auto", "oddsapi"):
        status["notes"].append("ODDS_API_KEY not set")
    if events is None and provider in ("auto", "free", "oddsapi"):
        events, meta = multibook_free.sport_lines(sport, day, fresh=fresh)
        checked = events
        if events is not None and any(e["lines"] for e in events):
            status["provider"] = "actionnetwork"
        else:
            if events is not None:
                status["notes"].append("Action Network returned no book lines")
            else:
                status["notes"].append(f"Action Network unavailable: {meta.get('error')}")
            events = None

    books_seen: set[str] = set()
    for g in games:
        espn = _espn_lines(g)
        ev = _match(g, events) if events else None
        observed = ev or (_match(g, checked) if checked else None)
        g.odds_check = (observed or {}).get("odds_check")
        if ev and ev.get("lines"):
            lines = list(ev["lines"])
            have = {ln.book for ln in lines}
            # keep ESPN DraftKings only if neither DraftKings nor any other book came through
            if not lines:
                lines = espn
            elif "draftkings" not in have and not have:
                lines += espn
            # carry ESPN opening lines onto the DraftKings quote when the provider lacks them
            espn_dk = next((l for l in espn if l.book == "espn_draftkings"), None)
            if espn_dk is not None:
                for ln in lines:
                    if ln.book == "draftkings" and ln.open_spread_home is None:
                        ln.open_spread_home = espn_dk.open_spread_home
                        ln.open_total = espn_dk.open_total
                        ln.open_ml_home = espn_dk.open_ml_home
                        ln.open_ml_away = espn_dk.open_ml_away
            g.lines = lines
            status["matched"] += 1
        else:
            g.lines = espn
        books_seen.update(ln.book for ln in g.lines)
    status["books"] = sorted(books_seen)
    return status
