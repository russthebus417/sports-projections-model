"""Read-only official FPL availability and PitchAPI starting XI evidence.
No missing report is interpreted as a healthy team; no predicted XI is confirmed.
"""
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
import math
import os

import soccer_xg

FPL = "https://fantasy.premierleague.com/api"
ALIASES = {
    "brighton hove albion": "brighton", "brighton and hove albion": "brighton",
    "manchester city": "man city", "manchester united": "man utd",
    "nottingham forest": "nott m forest", "tottenham hotspur": "spurs",
    "leeds united": "leeds", "newcastle united": "newcastle",
    "west ham united": "west ham", "wolverhampton wanderers": "wolves",
}
STATUS = {"i": "Injured", "s": "Suspended", "d": "Doubtful"}
POSITIONS = {1: "Goalkeeper", 2: "Defender", 3: "Midfielder", 4: "Forward"}


def stamp(s):
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return d.timestamp() if d.tzinfo else None
    except (ValueError, TypeError):
        return None


def fetch(url, key=None):
    if os.environ.get("SPORTS_MODEL_OFFLINE", "").lower() in ("1", "true", "yes"):
        return None
    import requests
    try:
        r = requests.get(url, headers={"X-API-KEY": key} if key else {"User-Agent": "Russdex public sports research"}, timeout=(3, 5))
        return r.json() if r.status_code == 200 else None
    except (requests.RequestException, ValueError):
        return None


def canonical(s):
    name = soccer_xg.plain(s)
    return ALIASES.get(name, name)


def team_id(team, teams):
    names = {canonical(team.get(k)) for k in ("name", "short_name")} - {""}
    ids = {t["id"] for t in teams if canonical(t["name"]) in names}
    return next(iter(ids)) if len(ids) == 1 else None


def match_fpl(g, boot, fixtures):
    """The next-round probability cannot safely be assigned to a double gameweek."""
    if not isinstance(boot, dict) or not isinstance(fixtures, list):
        return None
    rounds = [e["id"] for e in boot.get("events", []) if e.get("is_next") is True]
    if len(rounds) != 1:
        return None
    h, a = (team_id(g[s], boot.get("teams", [])) for s in ("home", "away"))
    start = stamp(g.get("start_utc"))
    if h is None or a is None or h == a or start is None:
        return None
    rows = [f for f in fixtures if f.get("event") == rounds[0]]
    if any(sum(t in (f.get("team_h"), f.get("team_a")) for f in rows) != 1 for t in (h, a)):
        return None
    matches = [f for f in rows if f.get("team_h") == h and f.get("team_a") == a
               and f.get("started") is False and f.get("finished") is False
               and stamp(f.get("kickoff_time")) is not None
               and abs(stamp(f["kickoff_time"]) - start) <= 900]
    return matches[0] if len(matches) == 1 else None


def number(v):
    try:
        x = float(v)
        return x if math.isfinite(x) and x >= 0 else None
    except (ValueError, TypeError):
        return None


def player_history(payload, fixtures, team, player, now):
    """Only exact, finished, pre-check fixtures at this club. Require five recent rows."""
    if not isinstance(payload, dict):
        return None
    games = {f["id"]: f for f in fixtures if f.get("finished") is True and
             team in (f.get("team_h"), f.get("team_a")) and stamp(f.get("kickoff_time")) is not None
             and stamp(f["kickoff_time"]) < now}
    recent = sorted(games, key=lambda k: stamp(games[k]["kickoff_time"]))[-5:]
    rows = {}
    for r in payload.get("history", []):
        f = games.get(r.get("fixture"))
        if not f or r.get("element") != player or type(r.get("was_home")) is not bool:
            continue
        side = "team_h" if r["was_home"] else "team_a"
        opp = "team_a" if r["was_home"] else "team_h"
        if f[side] != team or r.get("opponent_team") != f[opp]:
            continue
        vals = [number(r.get(k)) for k in ("minutes", "expected_goals", "expected_assists")]
        if any(x is None for x in vals) or vals[0] > 120 or r["fixture"] in rows:
            return None
        rows[r["fixture"]] = vals
    if len(recent) != 5 or not all(k in rows for k in recent):
        return None
    return {"recent_minutes": sum(rows[k][0] for k in recent) / 5,
            "minutes": sum(v[0] for v in rows.values()),
            "attack": sum(v[1] + .5*v[2] for v in rows.values())}


def fpl_report(g, boot, fixtures, history_get, now):
    f = match_fpl(g, boot, fixtures)
    out = {"source": "Official Fantasy Premier League", "url": "https://fantasy.premierleague.com/",
           "status": "unavailable", "detail": "No unique next-round FPL fixture match; availability not verified.", "players": []}
    if not f:
        return out
    out.update(status="checked", detail="Official next-round player status estimates; not confirmed starting lineups.", fixture_id=f["id"])
    elements = boot.get("elements", [])
    losses = {}
    complete = True
    for side, team in (("home", f["team_h"]), ("away", f["team_a"])):
        players = [p for p in elements if p.get("team") == team]
        # This is an attack-only test, relative to the current same-position squad.
        # A player with little recent playing time is already largely reflected in team results.
        if not players:
            complete = False
        loss = 0.
        for p in sorted(players, key=lambda p: p.get("minutes") or 0, reverse=True):
            if p.get("status") not in STATUS:
                if p.get("status") not in ("a", "u"): complete = False
                continue
            pos = p.get("element_type")
            chance = p.get("chance_of_playing_next_round")
            name = " ".join(str(p.get(k) or "") for k in ("first_name", "second_name")).strip()
            row = {"name": name, "side": side, "status": STATUS[p["status"]],
                   "chance": chance if type(chance) in (int, float) and 0 <= chance <= 100 else None,
                   "position": POSITIONS.get(pos, "Unknown"), "season_minutes": p.get("minutes"),
                   "reported_at": p.get("news_added")}
            out["players"].append(row)
            if pos == 1:
                row["impact_note"] = "Goalkeeper impact not estimated"
                continue
            if (number(p.get("minutes")) or 0) < 270:
                row["impact_note"] = "Limited season minutes; no numerical adjustment"
                continue
            if row["chance"] is None or pos not in (2, 3, 4):
                complete = False
                continue
            hist = history_get(p, team, fixtures, now)
            if not hist:
                complete = False
                row["impact_note"] = "Recent club history unavailable"
                continue
            row["recent_minutes"] = round(hist["recent_minutes"], 1)
            if hist["minutes"] < 270 or hist["recent_minutes"] == 0:
                row["impact_note"] = "Little recent contribution or insufficient club history"
                continue
            peers = []
            # Current-team, same-position squad baseline; require sufficient minutes.
            for q in players:
                if q.get("status") != "a" or q.get("element_type") != pos or (number(q.get("minutes")) or 0) < 270:
                    continue
                # Aggregate current season values are a weaker proxy than verified club-only history.
                # Exclude obvious transfers by requiring all appearances' club history for peers.
                ph = history_get(q, team, fixtures, now)
                if not ph or ph["minutes"] < 270:
                    continue
                peers.append(ph["attack"] * 90 / ph["minutes"])
            if len(peers) < 2:
                complete = False
                row["impact_note"] = "Insufficient same-position comparison data"
                continue
            peers.sort()
            bench = peers[len(peers)//2]
            raw = hist["attack"] * 90 / hist["minutes"]
            excess = max(0., raw-bench)*hist["minutes"]/(hist["minutes"]+450)
            effect = .5 * excess * hist["recent_minutes"]/90 * (1-row["chance"]/100)
            row["attack_loss"] = round(effect, 4)
            loss += effect
        losses[side] = min(.35, loss)
    if complete:
        out["attack_loss"] = losses
    else:
        out["detail"] += " Attack test withheld because some relevant player inputs could not be verified."
    return out


def pitch_list(payload):
    if not isinstance(payload, dict):
        return []
    data = payload.get("data")
    return data if isinstance(data, list) else data.get("matches", []) if isinstance(data, dict) else []


def pitch_match(g, ratings, rows):
    code = (g.get("soccer") or {}).get("league_code")
    h, a = (ratings.club(code, g[s]) for s in ("home", "away"))
    start = stamp(g.get("start_utc"))
    if not h or not a or start is None:
        return None
    matches = [m for m in rows if str((m.get("home_team") or {}).get("id")) == str(h)
               and str((m.get("away_team") or {}).get("id")) == str(a)
               and m.get("status") == "not_started" and stamp(m.get("time_utc")) is not None
               and abs(stamp(m["time_utc"])-start) <= 900]
    return matches[0].get("id") if len(matches) == 1 else None


def pitch_lineup(payload):
    data = (payload or {}).get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        return {"status": "unavailable"}
    out = {"status": "unavailable", "source": "PitchAPI", "url": "https://pitchapi.dev/"}
    for side in ("home", "away"):
        s = data.get(side) or {}
        if not isinstance(s, dict): continue
        players = s.get("starters") or []
        if not isinstance(players, list) or not all(isinstance(p, dict) for p in players): continue
        names = [str(p.get("name") or "").strip() for p in players]
        if len(names) != 11 or not all(names) or len(set(n.casefold() for n in names)) != 11:
            continue
        confirmed = s.get("confirmed") is True and s.get("lineup_type") not in ("predicted", "expected")
        out[side] = {"confirmed": confirmed, "players": names, "formation": s.get("formation")}
    if any(side in out for side in ("home", "away")):
        out["status"] = "confirmed" if all(out.get(s, {}).get("confirmed") for s in ("home", "away")) else "partial_or_unconfirmed"
    return out
