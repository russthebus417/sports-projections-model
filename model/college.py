"""College football and men's college basketball: today's games, prices, our projection, results and team pages.

Runs as its own step after the main projections, so a problem here never touches the other sports. It adds college cards to
the dashboard in the same shape as the others and keeps its own small file (college.json) of today's cards and recent results.
Basketball is limited to games the sportsbooks have lines for. No plays are made from these sports: see README.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import statistics
from dataclasses import replace
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

import config
import college_football_start as football_start
import college_coaches as coaches
import college_outs as absences
import college_rosters as rosters
import college_starters as starters
import conference_reports as official
import dashboard
import how
import matchup
import past_lines
from data import espn, http, multibook_free
from data.types import MarketLine
from models import college_rating as ratings
from models import college_hoops as hoops
from models import college_availability as availability
from price_watch import logit_mean, rows as two_sided, when, write

ET = ZoneInfo(config.LOCAL_TZ)
# "win" turns our margin into a win chance. Football: 15 fits best in 2016-21 and again in 2022-26 (4,377 and 3,966 games); 16 was from before the rating got better.
SPORTS = {"ncaaf": {"path": "football/college-football", "groups": 80, "sd": (16.0, 16.0), "win": 15.0, "days": 10},
          "ncaab": {"path": "basketball/mens-college-basketball", "groups": 50, "sd": (11.7, 17.0), "days": 5}}
VERSIONS = {"ncaaf": "college_rating_v6", "ncaab": "college_hoops_v2"}      # model/models/college_hoops.py since Dec 27, 2026
SKY = {"from": 6., "wind": -.14, "rain": -7.9, "rain_cap": .5, "calm": .38, "most": -7.}      # college football totals: mph, points a mph, points an inch
DEAD = ("CANCEL", "POSTPON", "SUSPEND", "FORFEIT")
MAX_AGE = 30.0          # minutes before a quote counts as old
MIN_GAMES = 4
key = lambda g: f"{g['sport']}:{g['event_id']}"
squash = lambda s: re.sub(r"[^a-z0-9]", "", str(s or "").lower())
phi = lambda z: 0.5 * (1 + math.erf(z / math.sqrt(2)))


# ---------- Feeds ----------
def scoreboard(sport: str, day: date) -> list[dict]:
    s = SPORTS[sport]
    j = http.get(f"{espn.SITE}/{s['path']}/scoreboard", params={"dates": f"{day:%Y%m%d}", "groups": s["groups"], "limit": 500})
    return parse_scoreboard(j)


def parse_scoreboard(j: dict) -> list[dict]:
    out = []
    for e in j.get("events") or []:
        try:
            c = e["competitions"][0]; sides = {t["homeAway"]: t for t in c["competitors"]}; st = (c.get("status") or e.get("status") or {}).get("type") or {}
            g = {"id": str(e["id"]), "start": datetime.fromisoformat(e["date"].replace("Z", "+00:00")).astimezone(timezone.utc), "status": st.get("name", ""),
                 "neutral": bool(c.get("neutralSite")), "note": next((n.get("headline") for n in c.get("notes") or [] if n.get("headline")), None),
                 "final": bool(st.get("completed")) and "FINAL" in str(st.get("name")), "detail": st.get("shortDetail") or ""}
            venue = c.get("venue") or {}
            g["football_venue"] = {"name": venue.get("fullName"), "indoor": venue.get("indoor"), "address": venue.get("address") or {},
                                   "latitude": venue.get("latitude"), "longitude": venue.get("longitude"), "neutral": g["neutral"]}
            for side in ("away", "home"):
                t, x = sides[side]["team"], sides[side]; r = (x.get("curatedRank") or {}).get("current")
                g[side] = {"id": str(t["id"]), "abbr": t.get("abbreviation") or "?", "name": t.get("displayName") or "?", "short": t.get("shortDisplayName") or t.get("location"),
                           "record": next((q.get("summary") for q in x.get("records") or [] if q.get("summary")), None), "rank": r if isinstance(r, int) and 1 <= r <= 25 else None,
                           "colors": [str(t.get(k) or "").upper() for k in ("color", "alternateColor") if re.fullmatch(r"[0-9a-fA-F]{6}", str(t.get(k) or ""))]}
                g[side]["score"] = int(x["score"]) if str(x.get("score") or "").isdigit() else None
        except (KeyError, IndexError, ValueError, TypeError):
            continue
        if int(g["home"]["id"]) > 0 and int(g["away"]["id"]) > 0:       # skip bracket placeholders
            out.append(g)
    return out


def flip(ln: MarketLine) -> MarketLine:
    """The same quote with home and away swapped, for neutral-site games the two feeds list the other way round."""
    neg = lambda x: None if x is None else -x
    return replace(ln, spread_home=neg(ln.spread_home), spread_home_price=ln.spread_away_price, spread_away_price=ln.spread_home_price, ml_home=ln.ml_away, ml_away=ln.ml_home,
                   open_spread_home=neg(ln.open_spread_home), open_ml_home=ln.open_ml_away, open_ml_away=ln.open_ml_home)


def match(g: dict, events: list[dict]) -> tuple[list[MarketLine], int | None]:
    """Match both teams, never accept an event solely because one school matches."""
    names = lambda t: {squash(t.get(k)) for k in ("name","short","abbr") if t.get(k)}
    h,a=names(g["home"]),names(g["away"])
    matched=[]
    for e in events:
        if abs((e["commence_time"] - g["start"]).total_seconds()) > 12*3600: continue
        eh,ea=squash(e["home_team"]),squash(e["away_team"])
        if eh in h and ea in a: matched.append((abs((e["commence_time"]-g["start"]).total_seconds()),e["lines"],e["id"]))
        elif eh in a and ea in h: matched.append((abs((e["commence_time"]-g["start"]).total_seconds()),[flip(x) for x in e["lines"]],None))
    if not matched:      # the feeds spell some schools differently (UConn, Miami FL): accept one exact school if the other side has the same nickname
        last=lambda name: squash(str(name).split()[-1]) if name else ""
        for e in events:
            gap=abs((e["commence_time"] - g["start"]).total_seconds())
            if gap > 12*3600: continue
            eh,ea=squash(e["home_team"]),squash(e["away_team"]); lh,la=last(e["home_team"]),last(e["away_team"]); gh,ga=last(g["home"]["name"]),last(g["away"]["name"])
            if (eh in h and la==ga) or (ea in a and lh==gh): matched.append((gap,e["lines"],e["id"]))
            elif (eh in a and la==gh) or (ea in h and lh==ga): matched.append((gap,[flip(x) for x in e["lines"]],None))
    if matched:
        _,lines,oid=min(matched,key=lambda x:x[0]); return lines,oid
    return [], None


def check_for(events, oid):
    if oid is not None:
        return next((e.get("odds_check") for e in events if e["id"] == oid), None)


def empty_card(sport, game, check):
    """Keep evidence even for unranked games omitted from the public preview."""
    return {"sport": sport, "event_id": game["id"], "start_utc": game["start"].isoformat(),
            "home": {"abbr": game["home"]["abbr"]}, "away": {"abbr": game["away"]["abbr"]},
            "odds_check": check}


def odds(sport: str, day: date) -> list[dict]:
    """Football lists the whole week, and all the bowls, on one page."""
    if config.standalone_predictions(): return []
    url = f"{multibook_free.BASE}/{sport}?bookIds={multibook_free.REQUEST_IDS}&period=game" + ("" if sport == "ncaaf" else f"&division=D1&date={day:%Y%m%d}")
    data = multibook_free._get(url, fresh=True, ttl=0)
    return multibook_free.parse_games(data, sport=sport) if data else []


def league_reports(sport, games, now):
    """Optional live ESPN injury rows. Never interpret a missing feed as healthy."""
    by_id = {str(g[s]["id"]): g[s]["abbr"] for g in games for s in ("home","away")}
    by_abbr = set(by_id.values())
    out = defaultdict(list)
    try:
        payload = http.get(f"{espn.SITE}/{SPORTS[sport]['path']}/injuries", timeout=3)
        for group in payload.get("injuries") or []:
            for it in group.get("injuries") or []:
                a = it.get("athlete") or {}; t = a.get("team") or group.get("team") or {}
                ab = by_id.get(str(t.get("id") or group.get("id"))) or t.get("abbreviation")
                if ab not in by_abbr: continue
                row = {"team":ab,"player":a.get("displayName"),"position":(a.get("position") or {}).get("abbreviation") or "",
                       "status":it.get("status") or "", "detail":(it.get("details") or {}).get("type") if isinstance(it.get("details"),dict) else "",
                       "date":it.get("date"),"source":"espn"}
                if row["player"] and availability.probability(row) and availability.fresh(row,now):
                    out[ab].append(row)
    except Exception as e:
        print(f"WARNING: {sport} availability feed unavailable: {e!r}")
    return out


def combine_reports(games, curated, league, now):
    out = {}
    for g in games:
        checked = curated.get(g["id"])
        rows = list(checked or [])
        seen = {(x["team"],availability.key(x["player"])):i for i,x in enumerate(rows)}
        for side in ("home","away"):
            for x in league.get(g[side]["abbr"],[]):
                k = (x["team"],availability.key(x["player"]))
                if k not in seen:
                    seen[k]=len(rows); rows.append(x)
                elif not availability.fresh(rows[seen[k]],now):
                    old=rows[seen[k]]
                    rows[seen[k]]={**x,**({"starting_qb":True} if old.get("starting_qb") else {})}
        if rows or checked is not None: out[g["id"]] = rows
    return out


def historical_boxes(sport, games, reports, r, now):
    """Fetch a bounded batch of already-final prior-game summaries, only for affected teams."""
    if r is None: return {}
    targets = {}
    for g in games:
        if g["start"] <= now: continue
        for side in ("home","away"):
            t = g[side]
            rows = [x for x in reports.get(g["id"],[]) if x["team"]==t["abbr"] and availability.probability(x) and availability.fresh(x, now)]
            if rows:
                targets[t["id"]] = max(targets.get(t["id"],0), 2 if any(x.get("starting_qb") for x in rows) else 1)
    ids = sorted(targets,key=lambda t:(-targets[t],t))
    candidates = {t:list(r.prior_games.loc[(r.prior_games.h==t)|(r.prior_games.a==t),"gid"].head(5)) for t in ids}
    # Prioritize starting QBs; at most 24 distinct summaries in one refresh.
    queue = list(dict.fromkeys(gid for i in range(5) for t in ids for gid in candidates[t][i:i+1]))[:24]
    def fetch(gid):
        try: return gid,http.get(f"{espn.SITE}/{SPORTS[sport]['path']}/summary",params={"event":gid},timeout=3,cache_seconds=7*86400)
        except Exception: return gid,{}
    with ThreadPoolExecutor(max_workers=8) as pool:
        fetched = dict(pool.map(fetch,queue))
    def parse(gid,tid):
        try: return availability.parse_box(sport,fetched.get(gid) or {},tid)
        except (ValueError,TypeError,AttributeError,KeyError): return None
    return {t:[parse(gid,t) for gid in candidates[t]] for t in ids}


# ---------- Cards ----------
def quantiles(mean: float, sd: float) -> dict:
    return {k: round(mean + z * sd, 1) for k, z in (("q05", -1.645), ("q25", -.674), ("q50", 0), ("q75", .674), ("q95", 1.645))}


def markets(lines: list[MarketLine], abbr: tuple[str, str], pm: float, pt: float, sd: tuple[float, float], now: datetime, win: float | None = None) -> list[dict]:
    away, home = abbr; out = []
    for m in ("moneyline", "spread", "total"):
        labels = {"a": "over", "b": "under"} if m == "total" else {"a": away, "b": home}
        books = dashboard._book_quotes(lines, m, home, now, MAX_AGE); rs = two_sided({"market": m, "books": books}); line = fair = None
        if rs:
            at = [r[1] for r in rs]; mid = statistics.median(at); line = min(set(at), key=lambda x: (-at.count(x), abs(x - mid), x))
            fair = logit_mean([r[2] for r in rs if r[1] == line])
        if m == "moneyline":
            pa, value, ours = 1 - phi(pm / (win or sd[0])), phi(pm / (win or sd[0])), None
        else:
            mean, s = (-pm, sd[0]) if m == "spread" else (pt, sd[1]); value, ours = (pm, -pm) if m == "spread" else (pt, pt); pa = None
            if line is not None:       # chance the a side wins, leaving pushes out
                hi, lo = 1 - phi((line + (.5 if line == int(line) else 0) - mean) / s), phi((line - (.5 if line == int(line) else 0) - mean) / s)
                pa = hi / (hi + lo)
        out.append({"market": m, "side_labels": labels, "model": {"line": None if ours is None else round(ours, 2), "prob_a": None if pa is None else round(pa, 4), "prob_b": None if pa is None else round(1 - pa, 4), "proj_value": round(value, 4)},
                    "market_informed": None, "consensus": {"line": None if m == "moneyline" else line, "fair_prob_a": None if fair is None else round(fair, 4), "fair_prob_b": None if fair is None else round(1 - fair, 4),
                                                           "n_books": len(rs), "books": [r[0] for r in rs]},
                    "best": dashboard._best_quotes(lines, m, labels["a"], labels["b"], home, away, now, MAX_AGE), "books": books})
    return out


def drivers(sport: str, g: dict, r: ratings.CollegeRating, missing: list[dict] | None, audit: dict) -> list[str]:
    a, h = (r.m.get(g[x]["id"], r.m[ratings.OTHER]) for x in ("away", "home")); d = h - a; best, other = (g["home"], g["away"]) if d >= 0 else (g["away"], g["home"])
    out = [f"{best['short']} rates {abs(d):.1f} points better than {other['short']} {'this season, after schedule strength' if r.games.get(best['id'], 0) and r.games.get(other['id'], 0) else 'to start the season'}.",
           "Neutral site, so neither team gets a home edge." if g["neutral"] else f"{g['home']['short']} gets {r.set['home']:.1f} points for playing at home."]
    applied = [x for x in audit["players"] if x["status"] == "estimated"]; d, t = audit["margin_delta"], audit["total_delta"]
    if applied:
        gain = g["home"] if d >= 0 else g["away"]; qb = [x["player"] for x in missing or [] if x.get("starting_qb")]
        bits = ([f"{abs(d):.1f} points toward {gain['short']}"] if abs(d) >= .05 else []) + ([f"{abs(t):.1f} points {'lower' if t < 0 else 'higher'} on the total"] if abs(t) >= .05 else [])
        out.insert(0, f"Missing players move our number {' and '.join(bits) or 'very little'}." + (f" The biggest is quarterback {' and '.join(qb)}." if qb else "") + ("" if audit.get("tested") else " These sizes are estimates we haven't tested yet."))
    elif missing is None:
        out.append("We couldn't check who is sitting out, so our number doesn't allow for anyone missing." if sport == "ncaaf" and g["note"] else "Injuries aren't in this number: we have no report for this game.")
    else:
        out.append("Some reported absences aren't fully counted, because we have no tested size for them." if missing else "We found no reported absences. That doesn't mean everyone is playing.")
    for s in ("away", "home"):
        names = sat(r, g[s], known_out(sport, g, r, missing))
        if names: out.append(f"{' and '.join(names[:2])} sat out {g[s]['short']}'s last game, so we take a little off for {g[s]['short']}.")
        if g[s]["id"] in getattr(r, "tired", ()): out.append(f"{g[s]['short']} played yesterday.")
    sites = sorted({n for x in missing or [] for n in str(x.get("source") or "").split(", ") if n in absences.SITES})
    for s in ("away", "home"):      # early on, most of the number is who came back and who came in
        f = getattr(r, "brings", {}).get(g[s]["id"])
        if f and r.games.get(g[s]["id"], 0) < 4: out.append(football_start.said(g[s]["short"], f))
    for q in audit.get("replacement_qbs") or []:
        out.append(f"{q['name']} {'starts' if q.get('confirmed') else 'should start'} for {q['team']} in place of {q['replaces']}. " + ("Neither has thrown much this season." if q.get("others") else f"We have {q.get('career_attempts', 0)} college passes on record for him, and our number counts how good they were."))
    if sites: out.append(f"Player news: {', '.join(sites)}. At least two of them named each player.")
    return out


def known_out(sport: str, g: dict, r, missing: list[dict] | None, histories=None, now=None) -> set[str]:
    """Players who sat the last game but are on today's injury report: the report's own adjustment covers them, so they aren't counted twice."""
    listed = set()
    for x in missing or []:
        if x.get("already_in_rating"):continue
        if now is not None:
            team=next((g[s] for s in ("home","away") if g[s]["abbr"]==x.get("team")),None)
            if not team or not availability.fresh(x,now) or x.get("report_kind")=="secondary":continue
            off,df,_,unc=availability.player_impact("ncaab",x,(histories or {}).get(str(team["id"]),[]),set())
            if not off+df or unc:continue
        listed.add((x.get("team"),availability.key(x.get("player"))))
    return {p for s in ("home", "away") for p, n, _ in getattr(r, "out", {}).get(g[s]["id"], []) if (g[s]["abbr"], availability.key(n)) in listed}


def drop_reported(r, g: dict, missing: list[dict] | None) -> None:
    """The injury report already prices these men, so the minutes piece leaves them out."""
    for s in ("home", "away"):
        gone = {availability.key(x.get("player")) for x in missing or [] if x.get("team") == g[s]["abbr"] and availability.probability(x) >= .5}; rows = getattr(r, "moves", {}).get(g[s]["id"])
        if gone and rows: r.moves[g[s]["id"]] = {p: v for p, v in rows.items() if availability.key(v[0]) not in gone}


def sat(r, side: dict, skip: set[str] = frozenset()) -> list[str]:
    return [n for p, n, v in getattr(r, "out", {}).get(side["id"], []) if n and p not in skip and v >= 1]


def hoops_rating(season: int, g: pd.DataFrame, today: str, begin: dict | None):
    """The fuller basketball rating. Raises if last season's ratings or this season's box scores can't be used."""
    prior = hoops.load_state()
    if prior["season"] != season - 1: raise RuntimeError("last season's basketball ratings aren't stored")
    box = hoops.read_team_box(season); full = hoops.enrich(g, box); share = full.loc[full["day"] < today, "pos"].notna().mean()
    if share < .8: raise RuntimeError(f"box scores for only {share:.0%} of games")
    out = {}
    try: out = rosters.sat_out(season, g, today)
    except Exception as e: print(f"WARNING: basketball lineups not read: {e!r}")
    worth = {}
    try: worth = rosters.player_values(season, g, today); out = hoops.absent(out, worth)
    except Exception as e: print(f"WARNING: basketball player values not read: {e!r}")
    r = hoops.HoopsRating(full, today, prior, begin, out); r.values = worth
    try: r.moves = rosters.player_shifts(season, g, today)
    except Exception as e: print(f"WARNING: basketball minutes not read: {e!r}")
    try: r.stats = hoops.season_stats(g, box, today)
    except Exception as e: print(f"WARNING: no basketball season stats: {e!r}")
    f = config.CACHE_DIR / f"hoops_level_{today}.json"
    try: r.level = json.loads(f.read_text())["level"]
    except (OSError, ValueError, KeyError):
        r.level = hoops.scoring_level(full, today, lambda day: hoops.HoopsRating(full, day, prior, begin)); f.parent.mkdir(parents=True, exist_ok=True); f.write_text(json.dumps({"level": r.level}))
    print(f"Basketball rating: box scores for {share:.0%} of games, {sum(map(len, out.values()))} rotation players sat their last game, totals running {r.level:+.1f}")
    return r


def versus(sport: str, g: dict, r) -> dict | None:
    """Strength against weakness for the Matchup tab."""
    h, a = g["home"]["id"], g["away"]["id"]; few = ratings.SET[sport]["few"] / 2; teams = [t for t in r.m if t != ratings.OTHER and (r.games.get(t, 0) >= few or t in (h, a))]
    try:
        if hasattr(r, "O"):
            s = {t: v for t, v in getattr(r, "stats", {}).items() if t in r.O}; c = lambda k: matchup.column(s, k); pct = lambda v: f"{v:.1%}"
            return matchup.build(h, a, [("Scoring, adjusted for schedule", {t: r.O[t] for t in teams}, {t: r.D[t] for t in teams}, True, True), ("Shooting", c("shoot"), c("o_shoot")), ("Turnovers", c("tov"), c("o_tov"), False, True), ("Offensive rebounds", c("orb"), c("o_orb")), ("Getting to the line", c("line"), c("o_line"))],
                                 [("Points per 100 possessions", {t: r.me + r.O[t] for t in teams}, True, lambda v: f"{v:.0f}"), ("Allowed per 100 possessions", {t: r.me - r.D[t] for t in teams}, False, lambda v: f"{v:.0f}"), ("Three-point shooting", c("three"), True, pct), ("Shots that are threes", c("three_share"), None, pct), ("Pace (possessions a game)", {t: r.mp + 2 * r.P[t] for t in teams}, None, lambda v: f"{v:.0f}")], "Only the scoring rows are adjusted for schedule.", 50)
        return matchup.build(h, a, [("Scoring, adjusted for schedule", {t: r.t[t] + r.m[t] for t in teams}, {t: r.t[t] - r.m[t] for t in teams})], [("Overall rating", {t: r.m[t] for t in teams}, True, lambda v: f"{v:+.1f}")], "", 50)
    except Exception as e:      # an extra, never a reason to lose the card
        print(f"WARNING: no {sport} matchup: {e!r}"); return None


def sky_delta(w: dict | None) -> tuple[float, str] | None:
    """What wind and rain do to a college football total: (points, plain words), or None when we don't know the weather.

    Fitted on 2018-22, and half of that is used (model/research/weather_fit.py): the wind effect held up on 2023-26, the rain effect was weaker,
    and half-size did best there. Totals in rough weather had run about 2 points high. It hardly changes the average game, and it never touches the margin.
    """
    num = lambda v: isinstance(v, (int, float)) and math.isfinite(v)
    if not w: return None
    if w.get("status") == "indoor": return SKY["calm"], "Indoors, so no wind or rain."
    if w.get("status") != "outdoor" or not num(w.get("wind_speed_10m")): return None
    cover = w.get("roof") == "canopy"; wind = w["wind_speed_10m"] * (.5 if cover else 1); rain = w.get("precipitation_4h"); rain = 0. if cover else rain if num(rain) else w.get("precipitation") or 0.
    d = SKY["calm"] + SKY["wind"] * max(0., wind - SKY["from"]) + SKY["rain"] * min(rain, SKY["rain_cap"])
    return round(max(SKY["most"], d), 2), f"{w['wind_speed_10m']:.0f} mph wind" + (f" and {rain:.2f} inches of rain" if rain >= .01 else ", dry") + " in the forecast."


def skies(cards: list[dict], now: datetime) -> dict[str, dict]:
    """Game id -> kickoff forecast at the stadium. An extra: no forecast means no weather piece."""
    if not cards: return {}
    try:
        import football_challenger
        got = football_challenger.fetch_weather({"slate": cards}, now); return {c["event_id"]: got.get(f"ncaaf:{c['event_id']}") or {} for c in cards}
    except Exception as e: print(f"WARNING: no weather for college games: {e!r}"); return {}


def to_check(games: list[dict], now: datetime) -> list[dict]:
    return [{"sport": "ncaaf", "event_id": g["id"], "start_utc": g["start"].isoformat(), "snapshot_captured_at": now.isoformat(), "football_venue": g.get("football_venue")} for g in games if now < g["start"] <= now + timedelta(days=6.5)]


# Where our number kept missing in the same direction (model/research/deficiencies.py, fixes.py): sized on the older half of games, better on the newer half against both
# the closing line and the result. "big": extra points for each point a favorite is past "from".
FIX = {"ncaaf": {"from": 14., "big": .048, "early_home": .6, "bye": .7}, "ncaab": {"from": 18., "big": .09, "late_home": -.5, "neutral": -1.6, "tired": -1.25}}


def situations(sport: str, g: dict, r, pm: float) -> tuple[list, list, dict]:
    """Margin pieces towards the home team, total pieces, and notes for the breakdown."""
    f = FIX[sport]; h, a = str(g["home"]["id"]), str(g["away"]["id"]); at = not g["neutral"]; day = g["start"].astimezone(ET).date(); margin, total, notes = [], [], {}
    if abs(pm) > f["from"]: margin.append(("mismatch", math.copysign(f["big"] * (abs(pm) - f["from"]), pm)))
    if sport == "ncaaf":
        if at and min(r.games.get(h, 0), r.games.get(a, 0)) < 3: margin.append(("home", f["early_home"]))
        p = r.prior_games; last = {t: p.loc[(p["h"] == t) | (p["a"] == t), "start"].max() for t in (h, a)}; off = {t: pd.notna(x) and 12 < (day - x.tz_convert(ET).date()).days < 60 for t, x in last.items()}
        if off[h] != off[a]: margin.append(("rest", f["bye"] if off[h] else -f["bye"])); notes["rest"] = {"text": f"{g['home' if off[h] else 'away']['short']} had a week off before this game."}
    else:
        if at and day.month < 9: margin.append(("home", f["late_home"]))
        if not at: total.append(("neutral", f["neutral"]))
        tired = [s for s, t in (("home", h), ("away", a)) if t in getattr(r, "tired", ())]; total += [(f"tired_{s}", f["tired"] / len(tired)) for s in tired]
    return margin, total, notes


def quarterbacks(g: dict, missing: list[dict] | None, known: dict) -> tuple[list, dict]:
    """Margin pieces for who starts at quarterback. A team whose regular man is on the injury report is left to that rule, so nothing counts twice."""
    pieces, notes = [], {}
    for s, sign in (("home", 1), ("away", -1)):
        x = known.get(str(g[s]["id"]))
        if not x or abs(x["move"]) < .05 or any(m.get("team") == g[s]["abbr"] and str(m.get("position")).upper() == "QB" and absences.weight(m.get("status")) and (m.get("starting_qb") or starters.name_key(m.get("player")) == starters.name_key(x["last"])) for m in missing or []): continue
        pieces.append((f"qb_{s}", sign * x["move"])); notes[f"qb_{s}"] = how.said(starters.said(x))
    return pieces, notes


def lost(mine: list[dict], who: list[str], own: str, other: str) -> dict:
    """Who is out, and what it takes from one side of the ball and gives to the other."""
    out = how.said(*who[:4]); a, b = (sum(x[k] for x in mine) for k in ("offense_loss", "defense_loss"))
    return {"text": f"{out['text']} About {a:.1f} fewer points for {own} and {b:.1f} more for {other}."} if out and a >= .05 and b >= .05 else out


def explain(sport: str, g: dict, r, skip: set[str], audit: dict, pm: float, pt: float, sky: tuple | None = None, past: dict | None = None, fixes: tuple = ((), (), {})) -> dict | None:
    """How we got the margin and the total, one team and one factor at a time."""
    try:
        h, a = g["home"]["id"], g["away"]["id"]; margin, start, total = r.why(h, a, g["neutral"], skip); notes = {}; few = ratings.SET[sport]["few"] / 2
        teams = [t for t in r.m if t != ratings.OTHER and (r.games.get(t, 0) >= few or t in (h, a))]; full = hasattr(r, "O")
        off, dfn = ({t: r.O[t] for t in teams}, {t: r.D[t] for t in teams}) if full else ({t: r.t[t] + r.m[t] for t in teams}, {t: r.m[t] - r.t[t] for t in teams})
        for s, sign in (("home", 1), ("away", -1)):
            t = g[s]["id"]; mine = [x for x in audit["players"] if x["status"] == "estimated" and x.get("team") == g[s]["abbr"]]
            margin.append((f"missing_{s}", -sign * sum(x["offense_loss"] + x["defense_loss"] for x in mine))); total.append((f"missing_{s}", sum(x["defense_loss"] - x["offense_loss"] for x in mine)))
            who = [x["player"] for x in mine] + [n + " (sat last game)" for n in sat(r, g[s], skip)]
            notes.update({f"attack_{s}": how.said(f"about {r.me + r.O[t]:.0f} points per 100 possessions" if full and t in r.O else "points scored, adjusted for schedule", how.place(off, t)), f"defense_{s}": how.said(f"allows about {r.me - r.D[t]:.0f} per 100 possessions" if full and t in r.D else "points allowed, adjusted for schedule", how.place(dfn, t)),
                          f"missing_{s}": lost(mine, who, g[s]["abbr"], g["away" if s == "home" else "home"]["abbr"]), f"tired_{s}": how.said("played yesterday"), **({f"minutes_{s}": how.said(r.shifted(t, skip))} if hasattr(r, "shifted") and r.shifted(t, skip) else {})})
            if sport == "ncaaf" and not r.games.get(t, 0): notes.update({f"{k}_{s}": how.said("from last season" + (" and who is on the roster now" if t in getattr(r, "brings", {}) else "")) for k in ("attack", "defense")})
            if full and t in r.P: notes[f"pace_{s}"] = how.said(f"{r.mp + 2 * r.P[t]:.0f} possessions a game", "pace " + how.place({x: r.P[x] for x in teams}, t))
        if sky: total.append(("weather", sky[0])); notes["weather"] = {"text": sky[1]}
        margin += list(fixes[0]); total += list(fixes[1]); notes.update(fixes[2])
        if past: margin.append(("pastlines", past["margin"])); total.append(("pastlines", past["total"])); notes["pastlines"] = {"text": past_lines.text(past["margin"], g["home"]["abbr"], g["away"]["abbr"], past["total"])}
        return {**how.finish(margin, round(pm, 2), {k: v for k, v in notes.items() if v}), "total": how.finish_total(start, total, round(pt, 2))}
    except Exception as e:      # an extra, never a reason to lose the card
        print(f"WARNING: no {sport} breakdown: {e!r}"); return None


def build(sport: str, g: dict, lines: list[MarketLine], odds_id, r: ratings.CollegeRating, old: dict | None, now: datetime, missing: list[dict] | None = None, histories: dict | None = None, use: dict | None = None, weather: dict | None = None, player_profiles: dict | None = None) -> dict:
    if config.standalone_predictions():
        lines, odds_id = [], None
    skip = known_out(sport, g, r, missing, histories, now) if sport=="ncaab" else set()
    if sport == "ncaab": drop_reported(r, g, missing)
    # A secondary report must not stack on top of the model's existing
    # missed-last-game adjustment for that same athlete.
    if sport=="ncaab" and missing:
        already={(g[s]["abbr"],availability.key(n)) for s in ("home","away") for p,n,_ in getattr(r,"out",{}).get(g[s]["id"],[]) if p not in skip}
        missing=[{**x,"already_in_rating":True} if (x.get("team"),availability.key(x.get("player"))) in already else x for x in missing]
        worth={(g[s]["abbr"],availability.key(n)):[v,k] for s in ("home","away") for n,v,k in getattr(r,"values",{}).get(str(g[s]["id"]),{}).values()}
        missing=[{**x,"player_value":worth[k]} if (k:=(x.get("team"),availability.key(x.get("player")))) in worth else x for x in missing]
    pm, pt = r.predict(g["home"]["id"], g["away"]["id"], g["neutral"], **({"skip": skip} if skip else {})); past = None
    try: past = past_lines.expect(sport, g["start"].astimezone(ZoneInfo("America/New_York")).date().isoformat(), g["home"]["id"], g["away"]["id"], g["neutral"])
    except Exception as e: print(f"WARNING: no past lines: {e!r}")
    if past: pm += past["margin"]; pt += past["total"]
    fixes = ((), (), {})
    try: fixes = situations(sport, g, r, pm); pm += sum(v for _, v in fixes[0]); pt += sum(v for _, v in fixes[1])
    except Exception as e: print(f"WARNING: situations skipped: {e!r}")
    sd = SPORTS[sport]["sd"]; win = SPORTS[sport].get("win", sd[0]); stamp = now.isoformat(timespec="seconds")
    sky = sky_delta(weather) if sport == "ncaaf" else None; pt += sky[0] if sky else 0.
    if sport == "ncaaf":
        missing = None if missing is None else [dict(x) for x in missing]
        try: more = quarterbacks(g, missing, (player_profiles or {}).get("_qb") or {}); pm += sum(v for _, v in more[0]); fixes = ([*fixes[0], *more[0]], fixes[1], {**fixes[2], **more[1]})
        except Exception as e: print(f"WARNING: quarterback piece skipped: {e!r}")
        try: more = coaches.pieces(g); pm += sum(v for _, v in more[0]); fixes = ([*fixes[0], *more[0]], fixes[1], {**fixes[2], **more[1]})
        except Exception as e: print(f"WARNING: coaches skipped: {e!r}")
        pm, pt, audit = absences.apply(g, pm, pt, missing, use or {})
        if player_profiles:
            try:
                from college_player_context import describe, apply_replacement
                pm, pt, audit = apply_replacement(g, missing, player_profiles, pm, pt, audit, now)
                audit["player_context"] = describe(g, missing, player_profiles)
            except Exception as e: print(f"WARNING: no player context: {e!r}")
        if player_profiles:
            try:
                from college_units import exposure
                audit["unit_exposure"]=exposure(g,missing,player_profiles.get("_starter_history"))
                pm, pt, audit = absences.apply_starts(g, pm, pt, audit, audit["unit_exposure"])
                audit["pace_context"]={g[side]["abbr"]:player_profiles.get("_pace",{}).get(str(g[side]["id"])) for side in ("away","home") if str(g[side]["id"]) in player_profiles.get("_pace",{})}
            except Exception as e: print(f"WARNING: no CFB unit context: {e!r}")
        try: audit = absences.settle_rest(g, audit, (use or {}).get("_seen"))
        except Exception as e: print(f"WARNING: listed players not checked against box scores: {e!r}")
        if g.get("coaching_context"):audit["coaching_context"]=g["coaching_context"]
    else: pm,pt,audit=availability.apply(sport,g,pm,pt,missing,histories or {},now)
    audit["baseline"]["home_win_prob"]=round(phi(audit["baseline"]["margin_home"]/win),4)
    sd=tuple(math.hypot(v,audit["sd_extra"]) for v in sd); win=math.hypot(win,audit["sd_extra"])
    few = [x["short"] for x in (g["away"], g["home"]) if r.games.get(x["id"], 0) < MIN_GAMES]
    med = lambda name: (lambda v: statistics.median(v) if v else None)([getattr(x, name) for x in lines if getattr(x, name) is not None])
    ms = markets(lines, (g["away"]["abbr"], g["home"]["abbr"]), pm, pt, sd, now, win); by = {m["market"]: m["consensus"] for m in ms}
    history = list((old or {}).get("line_history") or [])
    if by["spread"]["line"] is not None and by["total"]["line"] is not None and (not history or (history[-1]["spread"], history[-1]["total"]) != (by["spread"]["line"], by["total"]["line"])):
        history = (history + [{"t": stamp[:16], "spread": by["spread"]["line"], "total": by["total"]["line"]}])[-12:]
    side = lambda x: {k: x[k] for k in ("abbr", "name", "short", "record", "rank", "colors")}
    delta = audit["margin_delta"]
    why = explain(sport, g, r, skip, audit, pm, pt, sky, past, fixes)
    faced = versus(sport, g, r)
    limits = list(audit["limitations"])  # Missing availability is not evidence of a healthy lineup.
    return {"sport": sport, "event_id": g["id"], "odds_id": odds_id, "team_ids": {"home": str(g["home"]["id"]), "away": str(g["away"]["id"])}, **({"past_lines": {"version": past_lines.VERSION, **past}} if past else {}), "model_version": getattr(r, "version", VERSIONS[sport]), "total_probability_order": "over_under", "football_venue": g.get("football_venue") if sport == "ncaaf" else None, **({"football_inputs": {"baseline_weather_delta": sky[0], "weather_note": sky[1], "weather": weather}} if sky else {}), "away": side(g["away"]), "home": side(g["home"]), "neutral": g["neutral"], "note": g["note"],
            "start_time_et": dashboard._fmt_start(g["start"].isoformat()), "start_utc": g["start"].isoformat(), "status": g["status"], "result": None,
            "data_quality_badge": "missing_odds" if not lines else "degraded" if few or limits else "good", "data_quality_reasons": ([f"only a few games to judge {' and '.join(few)} by"] if few else []) + limits,
            "top_tier": "none", "markets": ms, "alerts": [], "suspects": [], "scenarios": [], "context_chips": [], "drivers": drivers(sport, g, r, missing, audit), "how": why, "matchup": faced, "injury_report": missing, "availability_adjustment": audit,
            "uncertainty": {"source": "sigma_prior", "margin_home": quantiles(pm, sd[0]), "total": quantiles(pt, sd[1]), "home_win_prob_ci80": None},
            "movement": {"spread_open": med("open_spread_home"), "spread_now": by["spread"]["line"], "total_open": med("open_total"), "total_now": by["total"]["line"]},
            "conference_report": g.get("conference_report"),
            "min_games_played": min(int(r.games.get(x["id"], 0)) for x in (g["home"], g["away"])),
            "snapshot_captured_at": stamp, "model_weight": {"moneyline": 0, "spread": 0, "total": 0}, "line_history": history,
            "proj": {"margin_home": round(pm, 2), "total": round(pt, 2), "home_win_prob": round(phi(pm / win), 4), "home_score": round((pt + pm) / 2, 2), "away_score": round((pt - pm) / 2, 2)}}


def settle(card: dict, g: dict) -> None:
    """Put the real status and score on a card without touching the pregame numbers."""
    card["status"] = g["status"]
    if g["final"] and g["home"]["score"] is not None and g["away"]["score"] is not None:
        card["result"] = {"home_score": g["home"]["score"], "away_score": g["away"]["score"], "end_type": "OT" if "OT" in g["detail"] else "REG"}


def trim(card: dict) -> dict:
    """What finished games need, in the same shape as the other sports."""
    return {**{k: card.get(k) for k in ("sport", "event_id", "start_utc", "status", "result", "snapshot_captured_at", "model_version", "total_probability_order", "availability_adjustment", "movement")},
            **{s: {k: card[s].get(k) for k in ("abbr", "name", "short", "rank", "colors")} for s in ("away", "home")},
            "proj": {k: (card.get("proj") or {}).get(k) for k in ("margin_home", "total", "home_win_prob")},
            "markets": [{"market": m["market"], "side_labels": m["side_labels"], "consensus": {k: m["consensus"].get(k) for k in ("line", "fair_prob_a", "fair_prob_b")}} for m in card.get("markets") or []]}


def same_people(a, b) -> bool:
    who = lambda x: None if x is None else sorted((p["team"], p["player"], p["status"], (p.get("replacement") or {}).get("name","")) for p in x)
    return who(a) == who(b)


def moved_bowls(games, events, now):
    """Use matched current/opening quotes solely to prioritize trusted source
    refreshes, never to change a rating or player-impact estimate."""
    out=[]
    for g in games:
        if not g.get("note") or not now < g["start"] <= now + timedelta(hours=48): continue
        lines,_=match(g,events or [])
        for key,cutoff in (("spread_home",3.0),("total",3.5)):
            changes=[getattr(x,key)-getattr(x,"open_"+key) for x in lines
                     if getattr(x,key,None) is not None and getattr(x,"open_"+key,None) is not None]
            if changes and abs(statistics.median(changes))>=cutoff:
                out.append(g); break
    return out


def bowl_news(state: dict, sport: str, games: list[dict], today: date, raw: pd.DataFrame, now: datetime, events=None) -> dict[str, list[dict]]:
    """Game id -> players at least two trackers name. Only for football's postseason. The pages are kept in college.json so they aren't fetched every few minutes."""
    if sport != "ncaaf" or today.month not in (12, 1) or not any(x["note"] and x["start"] > now for x in games): return {}
    season = ratings.season_for(sport, today); info = team_info(sport, raw, ratings.read("ncaab", ratings.season_for("ncaab", today))); listed = set(ratings.load_state()["ncaaf"]["m"])
    near = any(x["note"] and now < x["start"] <= now + timedelta(hours=4) for x in games)
    moved=moved_bowls(games,events,now)
    # A market move triggers verification before today's forecasts are rebuilt,
    # with a 15-minute throttle. It does not supply any numeric adjustment.
    every=900 if moved else 3600 if near else absences.EVERY
    state["news"] = absences.refresh(state.get("news") or {}, season, [v for k, v in info.items() if k in listed], now.timestamp(), every=every)
    verified={}; coaching={}
    try:
        endpoint=f"{espn.SITE}/football/college-football/news"
        payload=http.get(endpoint,params={"limit":80},timeout=4,cache_seconds=900)
        articles=list(payload.get("articles") or [])
        # On a large move, also look for team-scoped reports that may not
        # reach the rotating national feed. Exact game/team/athlete evidence
        # is still required, even if a provider ignores the team filter.
        targets=list(dict.fromkeys(str(g[s]["id"]) for g in moved for s in ("away","home")))[:4]
        def extra(t):
            try: return http.get(endpoint,params={"limit":40,"team":t},timeout=4,cache_seconds=900).get("articles") or []
            except Exception: return []
        with ThreadPoolExecutor(max_workers=4) as pool:
            for group in pool.map(extra,targets):
                articles.extend(group)
        verified=absences.coach_news(state["news"],games,articles,now)
        from college_units import coaching_reports
        coaching=coaching_reports(games,articles,now)
    except Exception as e:
        print(f"WARNING: bowl coach news unavailable: {e!r}")
    # Keep verified, game-specific reports if the rotating feed drops
    # them, but not across rescheduled game identity or after kickoff.
    cache=state.setdefault("bowl_coaching",{})
    for g in games:
        gid=str(g["id"]); ident=[g["start"].isoformat(),str(g["away"]["id"]),str(g["home"]["id"])]
        if g["start"]<=now:cache.pop(gid,None);continue
        old=cache.get(gid) or {}
        rows={r["url"]:r for r in (old.get("rows") or []) if old.get("identity")==ident and now-timedelta(days=7)<=when(r["published_at"])<=now}
        rows.update({r["url"]:r for r in coaching.get(gid,[])})
        if rows:
            g["coaching_context"]=sorted(rows.values(),key=lambda v:v["published_at"],reverse=True)[:4]
            cache[gid]={"identity":ident,"rows":g["coaching_context"]}
    # Prevent orphaned records from accumulating indefinitely.
    state["bowl_coaching"]={k:v for k,v in cache.items() if when(v["identity"][0])>now}
    # Preview calls can cover other dates, so preserve other events' verified inputs.
    saved=state.get("espn_bowl_reports") or {}
    checked=absences.merge_coach_news(saved,verified,games,now)
    state["espn_bowl_reports"]={**{k:v for k,v in saved.items() if k not in {str(g["id"]) for g in games}
                                    and any(x.get("at",0)>=now.timestamp()-7*86400 for x in v.get("rows") or [])},**checked}
    reports=absences.game_reports(state["news"],checked,games,season)
    print(f"Bowl news: {', '.join(state['news'])}; {sum(map(len, reports.values()))} corroborated players for these games; {sum(len(x['rows']) for x in checked.values())} coach reports")
    return reports


def update(sport: str, saved: dict, games: list[dict], events: list[dict], r: ratings.CollegeRating | None, today: date, now: datetime, missing: dict | None = None, histories: dict | None = None, use: dict | None = None, sky: dict | None = None, player_profiles: dict | None = None) -> dict:
    """saved: {"date", "cards", "recent"}. Pregame cards are rebuilt; started games keep their last pregame card."""
    if config.standalone_predictions():
        events = []
    old = {c["event_id"]: c for c in saved.get("cards") or []}; recent = {c["event_id"]: c for c in saved.get("recent") or []}
    if saved.get("date") != today.isoformat():
        for c in old.values():
            if (c.get("proj") or {}).get("total") is not None: recent[c["event_id"]] = trim(c)
        old = {}
    cards, checks = [], []
    for g in games:
        c = old.get(g["id"])
        if g["start"].astimezone(ET).date() != today or any(x in g["status"].upper() for x in DEAD):
            continue
        if g["start"] > now and r is not None:
            lines, oid = match(g, events)
            check = check_for(events, oid)
            if not lines and check:
                checks.append(empty_card(sport, g, check))
            if lines or sport == "ncaaf" or c or (config.standalone_predictions() and all(str(g[s]["id"]) in r.m for s in ("home", "away"))):
                report=(missing or {}).get(g["id"]); current=(sky or {}).get(g["id"])
                if sky_delta(current) is None: current=((c or {}).get("football_inputs") or {}).get("weather")      # a weather feed that blinks keeps the last forecast
                if not config.standalone_predictions() and not lines and c and c.get("conference_report") == g.get("conference_report") and same_people(c.get("injury_report"),report) and c.get("model_version")==getattr(r,"version",VERSIONS[sport]):
                    c = {**c, "start_utc": g["start"].isoformat(), "status": g["status"]}
                else:
                    # New availability information must not be held back by a quote outage.
                    # Rebuild without odds rather than falsely retimestamp old prices.
                    c = build(sport,g,lines,oid,r,c,now,report,histories,use,current,player_profiles)
                    c["odds_check"] = check
            else: c = None
        if c is None: continue
        settle(c, g); cards.append(c)
    first = today - timedelta(days=SPORTS[sport]["days"])
    keep = [c for c in recent.values() if first <= when(c["start_utc"]).astimezone(ET).date() < today and (c.get("result") or now - when(c["start_utc"]) < timedelta(days=2))]
    return {"date": today.isoformat(), "checks": checks, "cards": sorted(cards, key=lambda c: (c["start_utc"], c["event_id"])), "recent": sorted(keep, key=lambda c: (c["start_utc"], c["event_id"]))}


# ---------- Team list and pages ----------
def wl(rows: list[tuple]) -> str:
    return f"{sum(x > y for x, y in rows)}-{sum(x < y for x, y in rows)}"


def team_tables(sport: str, season: int, g: pd.DataFrame, r: ratings.CollegeRating, info: dict, lines: dict, saved: dict) -> tuple[list[dict], dict]:
    """The standings list, by our rating, and each team's games. Lines are only known from the day we started saving them."""
    logs: dict[str, list] = {}
    for x in g.itertuples():
        logs.setdefault(x.h, []).append((x.day, x.a, 1, int(x.hs), int(x.as_), bool(x.neutral)))
        logs.setdefault(x.a, []).append((x.day, x.h, 0, int(x.as_), int(x.hs), bool(x.neutral)))
    listed = [t for t in r.m if t != ratings.OTHER and t in info and len(logs.get(t, [])) >= ratings.SET[sport]["few"]]
    avg = statistics.mean(r.m[t] for t in listed); teams, pages = [], {}
    kept = {(a, q[0], q[1]): q[5:8] for a, p in ((saved.get("teams") or {}) if saved.get("season") == season else {}).items() for q in p["games"] if q[6] is not None}
    for t in sorted(listed, key=lambda t: -r.m[t]):
        i, log = info[t], sorted(logs[t]); run = 0
        for q in reversed(log):
            s = 1 if q[3] > q[4] else -1
            if run and (s > 0) != (run > 0): break
            run += s
        pts = lambda k: round(statistics.mean(q[k] for q in log), 2)
        teams.append({"abbr": i["abbr"], "name": i["name"], "short": i["short"], "colors": i["colors"], "record": wl([(q[3], q[4]) for q in log]), "win_pct": round(sum(q[3] > q[4] for q in log) / len(log), 4),
                      "home": wl([(q[3], q[4]) for q in log if q[2] and not q[5]]), "road": wl([(q[3], q[4]) for q in log if not q[2] and not q[5]]), "last10": wl([(q[3], q[4]) for q in log[-10:]]) if sport == "ncaab" else None,
                      "streak": ("W" if run > 0 else "L") + str(abs(run)), "scored": pts(3), "allowed": pts(4), "played": len(log), "rating": round(r.m[t] - avg, 1), "place": len(teams) + 1})
        rows = []
        for q in log:
            opp = (info.get(q[1]) or {}).get("short") or "Other"
            rows.append([q[0], opp, q[2], q[3], q[4], *(lines.get((i["abbr"], q[0], q[2])) or kept.get((i["abbr"], q[0], opp)) or (None, None, None))])
        pages[i["abbr"]] = {"games": rows, "players": []}
    return teams, {"season": season, "players_through": None, "teams": pages}


def team_info(sport: str, raw: pd.DataFrame, names: pd.DataFrame) -> dict:
    """ESPN team id -> names and colours. Schools share one id across sports, so basketball's file names both."""
    out = {}
    for d, full in ((names, "display_name"), (raw, "team" if sport == "ncaaf" else "display_name")):
        for s in ("home", "away"):
            col = lambda c: d[f"{s}_{c}"] if f"{s}_{c}" in d else [None] * len(d)
            for i, ab, n, sh, c1, c2 in zip(d[f"{s}_id"], d[f"{s}_abbreviation"], d[f"{s}_{full}"], col("short_display_name"), col("color"), col("alternate_color")):
                if pd.isna(i) or int(i) <= 0 or pd.isna(n) or pd.isna(ab): continue
                x = out.setdefault(str(int(i)), {"colors": [], "short": None}); x["name"], x["abbr"] = str(n), str(ab)
                if isinstance(sh, str): x["short"] = sh
                got = [str(c).upper().split(".")[0].zfill(6) for c in (c1, c2) if c is not None and not pd.isna(c)]
                if got and all(re.fullmatch("[0-9A-F]{6}", c) for c in got): x["colors"] = got
    for x in out.values(): x["short"] = x["short"] or x["name"]
    return out


def saved_lines(cards: list[dict]) -> dict:
    """(team, day, home) -> [spread for that team, total, moneyline] from our last pregame look at each finished game."""
    out = {}
    for c in cards:
        by = {m["market"]: m["consensus"] for m in c.get("markets") or []}; s, t = (by.get("spread") or {}).get("line"), (by.get("total") or {}).get("line")
        if t is None: continue
        day = when(c["start_utc"]).astimezone(ET).date().isoformat()
        out[(c["away"]["abbr"], day, 0)] = [None if s is None else -s, t, None]; out[(c["home"]["abbr"], day, 1)] = [s, t, None]
    return out


# ---------- Run ----------
def merge(dash: dict, state: dict, upcoming: list[dict], today: str) -> None:
    for sport in SPORTS:
        s = state.get(sport) or {}
        for name, rows in (("slate", s.get("cards") if s.get("date") == today else []), ("recent", s.get("recent"))):
            dash[name] = sorted([g for g in dash.get(name) or [] if g["sport"] != sport] + list(rows or []), key=lambda g: g.get("start_utc") or "")
    dash["upcoming"] = [u for u in dash.get("upcoming") or [] if u["sport"] not in SPORTS] + upcoming
    dash["meta"]["sports"] = [s for s in dash["meta"].get("sports") or [] if s not in SPORTS] + list(SPORTS)
    for card in dash["slate"] + dash["recent"]:
        if card.get("sport") in SPORTS:
            card["total_probability_order"] = "over_under"


AHEAD_DAYS, AHEAD_MINUTES = 6, 25


def who_plays(season: int, games: list[dict], reports: dict, g: pd.DataFrame, day: str, now: datetime) -> tuple[dict, dict]:
    """Box-score shares, playing history and recent starters behind the names on football's reports. Used for today's games and the coming days alike."""
    use, people, box = {}, {}, None; playing = {str(x[s]["id"]) for x in games if x["start"] > now for s in ("home", "away")}
    if any(reports.values()) or playing:
        try:
            box = absences.read_box(season); order = dict(zip(g["gid"], g["day"])); use = absences.usage(box, order); use["_seen"] = absences.seen(box, order)
            from college_player_context import profiles
            people = profiles(box, g, day, playing | {str(x[s]["id"]) for x in games for s in ("home", "away") if reports.get(x["id"])})
        except Exception as e: print(f"WARNING: no football box scores or player history: {e!r}")
    if any(x["start"] > now for x in games):
        from college_units import fetch_history
        try: people["_starter_history"] = fetch_history(games, reports, g, day, now, people)
        except Exception as e: print(f"WARNING: no historical starting rosters: {e!r}")
        if box is not None:
            props = []
            try:
                if not config.standalone_predictions():
                    first = min(x["start"] for x in games if x["start"] > now).astimezone(ET); props = starters.posted(starters.read_props(first.strftime("%Y%m%d")))
            except Exception as e: print(f"WARNING: no college passing props: {e!r}")
            try:
                people["_qb"] = starters.expected([x for x in games if x["start"] > now], people, starters.behind(box, order, day, playing), props, day, {t: v.get("players") for t, v in (people.get("_starter_history") or {}).items()})
                changed = starters.replaced(games, reports, use, people["_qb"], now)
                print(f"College quarterbacks: {len(people['_qb'])} teams, {sum(x['from'] == 'props' for x in people['_qb'].values())} from sportsbook props, {changed} regulars not expected to start")
            except Exception as e: print(f"WARNING: college quarterbacks not compared: {e!r}")
    return use, people


def look_ahead(r, today: date, now: datetime, saved: dict) -> dict | None:
    """Our number on basketball games in the coming days, as soon as sportsbooks post a total. price_watch.py records the early totals
    worth recording. None if it was checked less than AHEAD_MINUTES ago."""
    at = saved.get("checked_at")
    if at and now - when(at) < timedelta(minutes=AHEAD_MINUTES): return None
    out = []
    for n in range(1, AHEAD_DAYS + 1):
        day = today + timedelta(days=n)
        try: games = scoreboard("ncaab", day); events = odds("ncaab", day) if games else []
        except Exception as e: print(f"WARNING: no college games for {day}: {e!r}"); continue
        then = r.on(day.isoformat())
        for g in games:
            if g["start"].astimezone(ET).date() != day or g["start"] <= now or any(x in g["status"].upper() for x in DEAD): continue
            lines, oid = match(g, events)
            if not lines: continue
            c = build("ncaab", g, lines, oid, then, None, now)
            if c["movement"]["total_open"] is None: continue
            out.append({**{k: c[k] for k in ("sport", "event_id", "start_utc", "data_quality_badge", "data_quality_reasons", "movement", "model_version")}, "away": {"abbr": c["away"]["abbr"]}, "home": {"abbr": c["home"]["abbr"]}, "result": None, "status": g["status"],
                        "proj": {"total": c["proj"]["total"]}, "markets": [m for m in c["markets"] if m["market"] == "total"]})
    return {"checked_at": now.isoformat(timespec="seconds"), "games": out}


PREVIEW_DAYS = {"ncaaf": 7, "ncaab": 3}


def preview(sport: str, r, today: date, now: datetime, saved: dict, state: dict, raw, season: int, done: pd.DataFrame | None = None, sources=()) -> dict | None:
    """Full cards for the coming days, for the site only: never recorded, graded or offered as plays. None if it was done under AHEAD_MINUTES ago.
    When most basketball lines go up, tomorrow's games alone are looked at in between (QUICK_MINUTES, QUICK_HOURS in ahead.py)."""
    import ahead
    at = (saved.get("checked") or {}).get(sport); full = not at or saved.get("date") != today.isoformat() or now - when(at) >= timedelta(minutes=AHEAD_MINUTES)
    if not full and not (sport == "ncaab" and ahead.quick((saved.get("quick") or {}).get(sport) or at, now, ahead.QUICK_MINUTES)): return None
    later = lambda c: not full and when(c["start_utc"]).astimezone(ET).date() > today + timedelta(days=1)      # a short check leaves these as they were
    checks = [c for c in saved.get("checks", []) if c["sport"] != sport or later(c)]
    out, kept = [], [c for c in saved.get("games") or [] if c["sport"] == sport]; out += [c for c in kept if later(c)]
    for n in range(1, (PREVIEW_DAYS[sport] if full else 1) + 1):
        day = today + timedelta(days=n)
        try:
            games = [g for g in scoreboard(sport, day) if g["start"].astimezone(ET).date() == day and g["start"] > now and not any(x in g["status"].upper() for x in DEAD)]
            events = odds(sport, day) if games else []; then = r.on(day.isoformat()) if hasattr(r, "on") else r; news, use, people = {}, {}, {}
            if sport == "ncaaf" and games:
                try:
                    news = bowl_news(state, sport, games, day, raw, now, events)
                except Exception as e: print(f"WARNING: no player news for {day}: {e!r}")
            official.merge(games, news, sources, sport, now)
            if sport == "ncaaf" and games and done is not None:
                use, people = who_plays(season, games, news, done, today.isoformat(), now)
            if sport == "ncaaf" and games:
                try: coaches.attach(state, games, season, now)
                except Exception as e: print(f"WARNING: no coaches for {day}: {e!r}")
            sky = skies(to_check(games, now), now) if sport == "ncaaf" else {}
            for g in games:
                lines, oid = match(g, events)
                check = check_for(events, oid)
                if not lines and sport == "ncaab" and not (g["home"]["rank"] or g["away"]["rank"]):
                    if check:
                        checks.append(empty_card(sport, g, check))
                    continue
                c = build(sport, g, lines, oid, then, None, now, news.get(g["id"]), None, use, sky.get(g["id"]), people)
                out.append({**c, "odds_check": check, "total_probability_order": "over_under", "line_history": [], "ahead": True, **({"football_challenger": {"weather": sky.get(g["id"]) or {}, "research_only": True}} if sport == "ncaaf" else {})})
        except Exception as e:      # that day keeps its last forecast, with its own time on it
            print(f"WARNING: no {sport} look-ahead for {day}: {e!r}"); out += [c for c in kept if when(c["start_utc"]).astimezone(ET).date() == day]
    same = [c for c in saved.get("games") or [] if c["sport"] != sport and when(c["start_utc"]).astimezone(ET).date() > today]
    return {"date": today.isoformat(), "checks": checks, "checked": {**(saved.get("checked") or {}), **({sport: now.isoformat(timespec="seconds")} if full else {})}, "quick": {**(saved.get("quick") or {}), sport: now.isoformat(timespec="seconds")}, "games": sorted({(c["sport"], c["event_id"]): c for c in same + out}.values(), key=lambda c: c["start_utc"])}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dashboard", type=Path, required=True); ap.add_argument("--data-dir", type=Path, required=True)
    ap.add_argument("--teams", action="store_true", help="write the team list and pages instead of today's games")
    a = ap.parse_args(argv); dash = json.loads(a.dashboard.read_text()); path = a.data_dir / "college.json"
    state = json.loads(path.read_text()) if path.exists() else {}
    now = datetime.now(timezone.utc); today = date.fromisoformat(dash["meta"]["date"]); prior = ratings.load_state(); upcoming = []; feeds = []
    for sport in SPORTS:
        season = ratings.season_for(sport, today); errors = 0; r = None
        try:
            try: raw = ratings.read(sport, season)
            except Exception:      # the new season's file may not be out before the first game
                if sport != "ncaaf" or today.month not in (8, 9): raise
                raw = ratings.read(sport, season - 1).iloc[:0]
            g = ratings.tidy(sport, raw); begin, brings = None, {}
            if sport == "ncaaf":
                try:
                    done = g[g["day"] < today.isoformat()]
                    prior, begin, brings = football_start.current(season, prior, a.data_dir / "college_football_start.json", set(done["h"]) | set(done["a"]), now, fetch=not a.teams)
                except Exception as e: print(f"WARNING: football's new season not set up: {e!r}")
            if sport == "ncaab":
                try: begin = rosters.current(season)
                except Exception as e: print(f"WARNING: basketball rosters not read, using last season's ratings: {e!r}")
            r = ratings.CollegeRating(sport, g, today.isoformat(), prior[sport] if prior[sport]["season"] == season - 1 else None, begin)
            if begin: print(f"{sport} rosters: {len(begin)} teams")
            r.version = VERSIONS[sport] if sport == "ncaaf" else "college_rating_v3"
            if sport == "ncaaf":
                try:
                    old = prior.get("ncaaf_box") or {}
                    if old.get("season") != season - 1: raise RuntimeError("last season's box-score ratings aren't stored")
                    r = ratings.add_box(r, g, ratings.read_box(season) if len(g) else None, today.isoformat(), old, begin)
                except Exception as e: print(f"WARNING: college football is using scores only: {e!r}"); r.version = "college_rating_v4"
                r.brings = brings
                if begin: r.version += "_rosters"
            if sport == "ncaab" and not a.teams:
                try: r = hoops_rating(season, g, today.isoformat(), begin); r.version = VERSIONS[sport]
                except Exception as e: print(f"WARNING: basketball is using scores only: {e!r}")
        except Exception as e:
            print(f"WARNING: no {sport} ratings: {e!r}"); errors += 1
        if a.teams:
            try:
                names = ratings.read("ncaab", ratings.season_for("ncaab", today)); f = a.data_dir / "teams" / f"{sport}.json"; tf = a.data_dir / "teams.json"
                saved = json.loads(f.read_text()) if f.exists() else {}; s = state.get(sport) or {}
                teams, page = team_tables(sport, season, g[g["day"] < today.isoformat()], r, team_info(sport, raw, names), saved_lines((s.get("recent") or []) + (s.get("cards") or [])), saved)
                if len(teams) < 100: raise RuntimeError(f"only {len(teams)} teams")
                if {k: v for k, v in saved.items() if k != "generated_at"} != json.loads(json.dumps(page)): write(f, {"generated_at": now.isoformat(timespec="seconds"), **page}, indent=None)
                every = json.loads(tf.read_text()) if tf.exists() else {"sports": {}}
                if (every["sports"].get(sport) or {}).get("teams") != teams:
                    every["sports"][sport] = {"updated_at": now.isoformat(timespec="seconds"), "teams": teams}; write(tf, every, indent=None)
                print(f"College teams {sport}: {len(teams)}")
            except Exception as e:
                print(f"WARNING: no {sport} team pages: {e!r}")
            continue
        try:
            games = scoreboard(sport, today); events = odds(sport, today) if any(x["start"] > now for x in games) else []
            news = {}
            try: news = bowl_news(state, sport, games, today, raw, now, events)
            except Exception as e: print(f"WARNING: no player news: {e!r}")
            reports=combine_reports(games,news,league_reports(sport,[g for g in games if g["start"]>now],now),now)
            sources = official.refresh(state.setdefault("conference_sources", {}).setdefault(sport, {}), sport, now)
            try:
                official.archive(a.data_dir, sport, sources)
            except Exception as e:
                print(f"WARNING: no {sport} conference history update: {e!r}")
            official.merge(games, reports, sources, sport, now)
            confirmed = {x["id"]: x.get("_reported", set()) for x in games}; posted = {x["id"]: (x.get("conference_report") or {}).get("published") for x in games}
            use, histories, player_profiles = {}, {}, {}
            if sport == "ncaab":
                try:
                    import college_basketball_health as health
                    state["cbb_injury_source"]=health.refresh(state.get("cbb_injury_source"),now)
                    eligible=[x for x in games if x["start"]>now and (match(x,events)[0] or (config.standalone_predictions() and all(str(x[s]["id"]) in r.m for s in ("home", "away"))))]
                    teams={str(x[s]["id"]) for x in eligible for s in ("home","away")}
                    if teams:
                        histories,identities=health.player_histories(rosters.read_box(season,cache_seconds=3600),g,today.isoformat(),teams)
                        secondary=health.reports(eligible,state["cbb_injury_source"],identities,now)
                        for event,rows in secondary.items():
                            existing=reports.setdefault(event,[])
                            seen={(x.get("team"),availability.key(x.get("player"))) for x in existing}
                            for row in rows:
                                k=(row["team"],availability.key(row["player"]))
                                if (row["team"], official.player_key(row["player"])) in confirmed.get(event, set()) and not official.later(row, posted.get(event)):
                                    continue
                                if k not in seen:existing.append(row);seen.add(k)
                        print(f"College hoops injuries: {sum(map(len,secondary.values()))} identity-matched secondary reports across {len(secondary)} games")
                except Exception as e:print(f"WARNING: basketball player availability: {e!r}")
                if not histories:histories=historical_boxes(sport,games,reports,r,now)
            elif sport == "ncaaf": use, player_profiles = who_plays(season, games, reports, g, today.isoformat(), now)
            if sport == "ncaaf" and any(x["start"] > now for x in games):
                try: coaches.attach(state, games, season, now)
                except Exception as e: print(f"WARNING: no coaches: {e!r}")
            if sport=="ncaaf" and any(x["start"]>now for x in games):
                from college_units import read_pace
                try:
                    ids={str(x[s]["id"]) for x in games if x["start"]>now for s in ("away","home")}
                    player_profiles["_pace"]=read_pace(season,g,today.isoformat(),ids)
                except Exception as e: print(f"WARNING: no historical pace context: {e!r}")
            state[sport] = update(sport,state.get(sport) or {},games,events,r,today,now,reports,histories,use,skies(to_check(games,now),now) if sport == "ncaaf" else None,player_profiles)
            if not config.standalone_predictions() and sport == "ncaab" and hasattr(r, "on"):
                try:
                    f = a.data_dir / "college_ahead.json"; ahead = look_ahead(r, today, now, json.loads(f.read_text()) if f.exists() else {})
                    if ahead is not None: write(f, ahead, indent=None); print(f"College look-ahead: {len(ahead['games'])} games with totals in the next {AHEAD_DAYS} days")
                except Exception as e: print(f"WARNING: no college look-ahead: {e!r}")      # today's games come first
            if not config.standalone_predictions() and r is not None:
                try:
                    f = a.data_dir / "college_preview.json"; nxt = preview(sport, r, today, now, json.loads(f.read_text()) if f.exists() else {}, state, raw, season, g[g["day"] < today.isoformat()], sources)
                    if nxt is not None: write(f, nxt, indent=None); print(f"College {sport} coming days: {sum(c['sport'] == sport for c in nxt['games'])} games")
                except Exception as e: print(f"WARNING: no {sport} coming days: {e!r}")      # today's games come first
            waiting = {when(c["start_utc"]).astimezone(ET).date() for c in state[sport]["recent"] if not c.get("result")}
            for day in sorted(waiting):
                done = {x["id"]: x for x in scoreboard(sport, day)}
                for c in state[sport]["recent"]:
                    if not c.get("result") and c["event_id"] in done: settle(c, done[c["event_id"]])
            if sport=="ncaaf":
                from college_units import record_pregame
                try:
                    ledger=a.data_dir/"college_unit_study.json"
                    previous=json.loads(ledger.read_text()) if ledger.exists() else {}
                    study=record_pregame(previous,state[sport]["cards"],state[sport]["recent"],now)
                    if study!=previous: write(ledger,study,indent=None)
                except Exception as e: print(f"WARNING: no CFB unit evidence ledger: {e!r}")
            print(f"College {sport}: {len(games)} games listed, {len(state[sport]['cards'])} shown, {sum(bool(c['markets'][1]['books']) for c in state[sport]['cards'])} with spreads, {len(state[sport]['recent'])} recent")
        except Exception as e:     # the last good cards for today stay up
            print(f"WARNING: {sport} not updated: {e!r}"); errors += 1
        try:
            for ahead in range(1, 8):
                nxt = scoreboard(sport, today + timedelta(days=ahead))
                if sport == "ncaab": nxt = sorted((x for x in nxt if x["home"]["rank"] or x["away"]["rank"]), key=lambda x: min(x[s]["rank"] or 99 for s in ("home", "away"))) or nxt
                upcoming += [{"sport": sport, "event_id": x["id"], "matchup": f"{x['away']['abbr']} @ {x['home']['abbr']}", "start_time_et": dashboard._fmt_start(x["start"].isoformat())} for x in sorted(nxt[:10], key=lambda x: x["start"])]
                if nxt: break
        except Exception as e:
            print(f"WARNING: no upcoming {sport}: {e!r}"); errors += 1
        feeds.append({"sport": sport, "provider": "disabled_standalone" if config.standalone_predictions() else "actionnetwork", "errors": errors})
    if a.teams: return
    merge(dash, state, upcoming, today.isoformat())
    dash["meta"].setdefault("automation", {}).setdefault("feeds", []).extend(feeds)
    ledger_path=a.data_dir/"college_availability_results.json"
    ledger=json.loads(ledger_path.read_text()) if ledger_path.exists() else {}
    ledger=availability.grade(ledger,[c for sp in SPORTS for part in ("cards","recent") for c in (state.get(sp) or {}).get(part,[])])
    dash["college_availability_validation"]=availability.validation(ledger)
    write(ledger_path,ledger,indent=None)
    write(path, state, indent=None); write(a.dashboard, dash)


if __name__ == "__main__":
    main()

