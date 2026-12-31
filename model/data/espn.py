"""ESPN public (no-key) endpoints: scoreboard odds, summaries, injuries, team stats.

Observed Dec 25, 2026:
  * scoreboard competitions[].odds[] carries DraftKings (provider id 100) spread, total and
    moneyline, each with open and close/current prices.
  * summary?event=ID adds pickcenter (same book, numeric prices), injuries for both teams,
    predictor, againstTheSpread and lastFiveGames.
  * /injuries returns the league-wide injury report.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

import config
from data import http
from data.types import Game, MarketLine, TeamSide

SITE = "https://site.api.espn.com/apis/site/v2/sports"
CORE = "https://sports.core.api.espn.com/v2/sports"


def _num(x) -> float | None:
    if x is None:
        return None
    if isinstance(x, (int, float)):
        return float(x)
    s = str(x).strip().lower().replace("o", "").replace("u", "")
    if s in ("", "even", "pk", "even "):
        return 100.0 if str(x).strip().lower() == "even" else (0.0 if s in ("pk", "") else None)
    try:
        return float(s.replace("+", ""))
    except ValueError:
        return None


def _int(x) -> int | None:
    v = _num(x)
    return int(round(v)) if v is not None else None


def _side(d: dict | None, when: str, key: str):
    try:
        return (d or {}).get(when, {}).get(key)
    except AttributeError:
        return None


def parse_odds(o: dict) -> MarketLine:
    """Parse one ESPN odds object (scoreboard or pickcenter shape)."""
    ml, ps, tot = o.get("moneyline") or {}, o.get("pointSpread") or {}, o.get("total") or {}
    home_odds, away_odds = o.get("homeTeamOdds") or {}, o.get("awayTeamOdds") or {}

    spread_home = _num(_side(ps.get("home"), "close", "line"))
    if spread_home is None:
        spread_home = _num(o.get("spread"))
    open_spread = _num(_side(ps.get("home"), "open", "line"))

    total = _num(_side(tot.get("over"), "close", "line"))
    if total is None:
        total = _num(o.get("overUnder"))

    ml_home = _int(_side(ml.get("home"), "close", "odds"))
    ml_away = _int(_side(ml.get("away"), "close", "odds"))
    if ml_home is None:
        ml_home = _int(home_odds.get("moneyLine"))
    if ml_away is None:
        ml_away = _int(away_odds.get("moneyLine"))

    sh_price = _int(_side(ps.get("home"), "close", "odds"))
    sa_price = _int(_side(ps.get("away"), "close", "odds"))
    if sh_price is None:
        sh_price = _int(home_odds.get("spreadOdds"))
    if sa_price is None:
        sa_price = _int(away_odds.get("spreadOdds"))

    over_price = _int(_side(tot.get("over"), "close", "odds"))
    under_price = _int(_side(tot.get("under"), "close", "odds"))
    if over_price is None:
        over_price = _int(o.get("overOdds"))
    if under_price is None:
        under_price = _int(o.get("underOdds"))

    return MarketLine(
        book=(o.get("provider") or {}).get("name", "unknown"),
        spread_home=spread_home, spread_home_price=sh_price, spread_away_price=sa_price,
        total=total, over_price=over_price, under_price=under_price,
        ml_home=ml_home, ml_away=ml_away,
        open_spread_home=open_spread,
        open_total=_num(_side(tot.get("over"), "open", "line")),
        open_ml_home=_int(_side(ml.get("home"), "open", "odds")),
        open_ml_away=_int(_side(ml.get("away"), "open", "odds")),
    )


def _team(comp_team: dict) -> TeamSide:
    t = comp_team.get("team", {})
    recs = comp_team.get("records") or []
    overall = next((r.get("summary") for r in recs if r.get("name") in ("overall", "Total", None)), None)
    if overall is None and recs:
        overall = recs[0].get("summary")
    score = comp_team.get("score")
    try:
        score = int(score) if score not in (None, "") else None
    except (TypeError, ValueError):
        score = None
    return TeamSide(str(t.get("id")), t.get("abbreviation", "?"), t.get("displayName", "?"), overall, score)


def scoreboard(sport: str, date: str | None = None) -> list[Game]:
    """Games for a date (YYYYMMDD or YYYY-MM-DD). None = ESPN's current slate."""
    path = config.SPORTS[sport].espn_path
    params = {"dates": date.replace("-", "")} if date else None
    j = http.get(f"{SITE}/{path}/scoreboard", params=params)
    week = (j.get("week") or {}).get("number")
    games: list[Game] = []
    seen_ids: set[str] = set()
    for e in j.get("events", []):
        eid = str(e["id"])
        if eid in seen_ids:
            continue
        seen_ids.add(eid)
        c = e["competitions"][0]
        sides = {t["homeAway"]: t for t in c["competitors"]}
        start = datetime.fromisoformat(e["date"].replace("Z", "+00:00")).astimezone(timezone.utc)
        venue = c.get("venue") or {}
        g = Game(
            sport=sport, event_id=str(e["id"]), start_utc=start,
            home=_team(sides["home"]), away=_team(sides["away"]),
            status=(c.get("status") or e.get("status") or {}).get("type", {}).get("name", ""),
            venue_name=venue.get("fullName"), venue_indoor=venue.get("indoor"),
            neutral_site=bool(c.get("neutralSite")),
            week=(e.get("week") or {}).get("number", week),
            lines=[] if config.standalone_predictions() else [parse_odds(o) for o in (c.get("odds") or []) if o],
            espn_weather=e.get("weather"),
        )
        games.append(g)
    return games


def summary(sport: str, event_id: str) -> dict:
    path = config.SPORTS[sport].espn_path
    return http.get(f"{SITE}/{path}/summary", params={"event": event_id})


def summary_lines(sport: str, event_id: str) -> list[MarketLine]:
    if config.standalone_predictions():
        return []
    s = summary(sport, event_id)
    return [parse_odds(o) for o in (s.get("pickcenter") or []) if o]



def _espn_athlete_id(ath: dict | None) -> str | None:
    """Extract persistent ESPN athlete ID from athlete dict or profile links."""
    if not isinstance(ath, dict):
        return None
    if ath.get("id"):
        return f"espn:{ath['id']}"
    for lk in ath.get("links") or []:
        href = str(lk.get("href") or "")
        m = re.search(r"/id/(\d+)", href)
        if m:
            return f"espn:{m.group(1)}"
        m2 = re.search(r"~a:(\d+)", href)
        if m2:
            return f"espn:{m2.group(1)}"
    return None


def summary_injuries(sport: str, event_id: str, s: dict | None = None) -> dict[str, list[dict]]:
    """Injuries for the two teams in a game, keyed by team abbreviation."""
    s = s or summary(sport, event_id)
    out: dict[str, list[dict]] = {}
    for t in s.get("injuries") or []:
        abbr = (t.get("team") or {}).get("abbreviation", "?")
        out[abbr] = [{
            "player_id": _espn_athlete_id(i.get("athlete")),
            "player": (i.get("athlete") or {}).get("displayName"),
            "position": ((i.get("athlete") or {}).get("position") or {}).get("abbreviation"),
            "status": i.get("status"),
            "detail": (i.get("details") or {}).get("type") if isinstance(i.get("details"), dict) else None,
            "date": i.get("date"),
        } for i in t.get("injuries") or []]
    return out


def league_injuries(sport: str) -> dict[str, list[dict]]:
    """Full league-wide injury report keyed by team abbreviation.

    More complete than the game summary, which lists only ~5 players per team.
    NFL entries include 'Active' players (practice notes); callers may filter by status.
    """
    path = config.SPORTS[sport].espn_path
    j = http.get(f"{SITE}/{path}/injuries", timeout=60)
    out: dict[str, list[dict]] = {}
    for t in j.get("injuries") or []:
        for i in t.get("injuries") or []:
            ath = i.get("athlete") or {}
            abbr = (ath.get("team") or {}).get("abbreviation") or t.get("displayName", "?")
            det = i.get("details") if isinstance(i.get("details"), dict) else {}
            out.setdefault(abbr, []).append({
                "player_id": _espn_athlete_id(ath),
                "player": ath.get("displayName"),
                "source": "espn",
                "position": (ath.get("position") or {}).get("abbreviation"),
                "status": i.get("status"),
                "detail": det.get("type"),
                "return_date": det.get("returnDate"),
                "comment": i.get("shortComment"),
                "date": i.get("date"),
            })
    return out


def team_stats(sport: str) -> dict:
    """ESPN by-team season statistics (raw)."""
    path = config.SPORTS[sport].espn_path
    return http.get(f"https://site.web.api.espn.com/apis/common/v3/sports/{path}/statistics/byteam")


def standings(sport: str) -> dict:
    path = config.SPORTS[sport].espn_path
    return http.get(f"https://site.api.espn.com/apis/v2/sports/{path}/standings")
