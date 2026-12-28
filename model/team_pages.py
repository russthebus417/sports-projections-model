"""Team pages: every game with its closing line, and each regular player's recent games. Writes one file per sport.

Game rows, oldest first: [date, opponent, home 1/0 (2 = neutral site), scored, allowed, spread, total, moneyline]. The spread is from this
team's side (-4 = favoured by 4). Players: {name, pos, gp, last, stats: {stat: [season average, [last 20 games, oldest first]]}}.
Lines already saved are kept, and at most MAX_DAYS missing days are looked up per run.
"""
from __future__ import annotations

import argparse
import io
import json
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

import config
from data import advanced, http
from price_watch import write

ET, MAX_DAYS, KEEP = ZoneInfo(config.LOCAL_TZ), 45, 20
STATS = {"nba": {"min": "min", "pts": "pts", "reb": "reb", "ast": "ast", "fg3m": "fg3m"},
         "nhl": {"toi": "toi_min", "sog": "shots_on_goal", "hpts": "points", "hg": "goals", "hast": "assists"},
         "nfl": {"pass_yds": "passing_yards", "pass_tds": "passing_tds", "rush_yds": "rushing_yards", "tgt": "targets", "rec": "receptions", "rec_yds": "receiving_yards"}}
FLOOR = {"pass_yds": 40, "pass_tds": .3, "rush_yds": 8, "tgt": 1.5, "rec": 1, "rec_yds": 10}   # NFL: skip stats a player barely has


def norm(sport: str, abbr: str) -> str:
    from backtest.historical_data import norm_team
    return norm_team(sport, abbr)


def season_of(sport: str, day) -> int:
    if sport == "nfl": return day.year - (day.month < 8)
    if sport == "mlb": return day.year - (day.month < 3)
    return day.year + (day.month >= 9)


def results(sport: str, season: int) -> list[tuple]:
    """(date, away, home, away score, home score, home spread, total, away price, home price) for finished games, plus True at a neutral site."""
    n = lambda a: norm(sport, str(a)); num = lambda v: None if pd.isna(v) else float(v)
    if sport == "nfl":
        g = advanced.nflverse_games(); g = g[(g["season"] == season) & g["home_score"].notna()]
        return [(r.gameday, n(r.away_team), n(r.home_team), int(r.away_score), int(r.home_score), None if pd.isna(r.spread_line) else -float(r.spread_line),
                 num(r.total_line), num(r.away_moneyline), num(r.home_moneyline)) for r in g.itertuples()]
    if sport == "nba":
        t = advanced.nba_season_logs(season)[0]; t = t[t["season_type"].astype(str).str.contains("regular|playoff|playin|play-in", case=False)]
        home, out = {}, []
        for r in t[t["matchup"].str.contains("vs.", regex=False)].itertuples(): home[r.game_id] = r
        for a in t[t["matchup"].str.contains(" @ ", regex=False)].itertuples():
            h = home.get(a.game_id)
            if h is not None: out.append((str(a.game_date)[:10], n(a.team_abbreviation), n(h.team_abbreviation), int(a.pts), int(h.pts), None, None, None, None))
        for gid, g in t[~t["game_id"].isin(home)].groupby("game_id"):      # neutral sites: the league marks both teams "@"
            if len(g) == 2:
                a, h = sorted(g.itertuples(), key=lambda x: n(x.team_abbreviation))
                out.append((str(a.game_date)[:10], n(a.team_abbreviation), n(h.team_abbreviation), int(a.pts), int(h.pts), None, None, None, None, True))
        return out
    from backtest import historical_data as H
    if sport == "nhl":
        s = pd.read_csv(io.BytesIO(http.get(H.SDV_NHL_SCHEDULE.format(season=season), as_json=False, cache_seconds=3600)), low_memory=False)
        s = s[s["game_type"].astype(str).isin(["R", "P", "2", "3"]) & s["home_score"].notna() & s["game_state"].astype(str).isin(["OFF", "FINAL"])]
        return [(str(r.game_date)[:10], n(r.away_team_abbr), n(r.home_team_abbr), int(r.away_score), int(r.home_score), None, None, None, None) for r in s.itertuples()]
    s = H.load_multiseason_mlb((season,))
    return [(str(r.game_date)[:10], n(r.away_abbr), n(r.home_abbr), int(r.away_score), int(r.home_score), None, None, None, None) for r in s.itertuples()]


def board_results(sport: str, dash: dict) -> list[tuple]:
    """Finished games on our own board. These arrive a day or two before the public logs do."""
    out, seen = [], set()
    for g in (dash.get("recent") or []) + (dash.get("slate") or []):
        if g.get("sport") != sport or not g.get("result"): continue
        k = (g["start_utc"], g["away"]["abbr"], g["home"]["abbr"])
        if k in seen: continue
        seen.add(k)
        day = datetime.fromisoformat(g["start_utc"].replace("Z", "+00:00")).astimezone(ET).date().isoformat()
        line = {m["market"]: (m.get("consensus") or {}).get("line") for m in g.get("markets") or []}
        out.append((day, norm(sport, g["away"]["abbr"]), norm(sport, g["home"]["abbr"]), g["result"]["away_score"], g["result"]["home_score"], line.get("spread"), line.get("total"), None, None))
    return out


def merge(board: list[tuple], logs: list[tuple]) -> list[tuple]:
    """One row per game, and the public logs win where both have it. Two games on one day can end with the same score."""
    out = {}
    for rows in (board, logs):
        n = {}
        for r in rows:
            k = (r[0], frozenset(((r[1], r[3]), (r[2], r[4])))); n[k] = n.get(k, 0) + 1; out[(k, n[k])] = r
    return list(out.values())


def closing(sport: str, days: list[str]) -> dict:
    from backtest import historical_data as H
    got = H.fetch_action_network_dates(sport, days) if days else {}
    return {k: (o.get("spread_home"), o.get("total"), o.get("ml_away"), o.get("ml_home")) for k, o in got.items()}


def games(sport: str, rows: list[tuple], saved: dict, today: str, lines=closing) -> dict[str, list]:
    """{team: rows}. A second game between the same teams on one day keeps its score but gets no line."""
    have = {}
    for team, t in (saved or {}).items():
        for d, opp, home, _, _, sp, tot, ml in t.get("games") or []:
            if home: have.setdefault((d, opp, team), {}).update(spread=sp, total=tot, mh=ml)
            else: have.setdefault((d, team, opp), {}).update(ma=ml)
    count = {}
    for r in rows: count[r[:3]] = count.get(r[:3], 0) + 1
    missing = sorted({r[0] for r in rows if r[6] is None and have.get(r[:3], {}).get("total") is None and r[0] < today}, reverse=True)[:MAX_DAYS]
    new, out = lines(sport, missing), {}
    for d, a, h, sa, sh, sp, tot, ma, mh, *neutral in sorted(rows, key=lambda r: r[0]):
        k, neutral = (d, a, h), any(neutral)
        if count[k] == 1:
            old, n = have.get(k, {}), new.get(k) or (None,) * 4
            if neutral:      # each side was saved as its own "home" row, and the books may list the teams the other way round
                old = {**old, "ma": have.get((d, h, a), {}).get("mh")}; f = new.get((d, h, a))
                if f and k not in new: n = (None if f[0] is None else 0.0 - f[0], f[1], f[3], f[2])
            pick = lambda *v: next((x for x in v if x is not None), None)
            sp, tot, ma, mh = pick(n[0], old.get("spread"), sp), pick(n[1], old.get("total"), tot), pick(n[2], old.get("ma"), ma), pick(n[3], old.get("mh"), mh)
        else: sp = tot = ma = mh = None
        i = lambda x: None if x is None else int(x)
        out.setdefault(h, []).append([d, a, 2 if neutral else 1, sh, sa, sp, tot, i(mh)])
        out.setdefault(a, []).append([d, h, 2 if neutral else 0, sa, sh, None if sp is None else 0.0 - sp, tot, i(ma)])
    return out


def player_rows(sport: str, season: int) -> pd.DataFrame:
    if sport == "nba":
        team_logs, t = advanced.nba_season_logs(season)
        t = t[~t["season_type"].astype(str).str.contains("pre|all", case=False)].copy()
        # Build game_id -> {team_norm: (pts, ha)} from already-fetched team logs (neutral sites have no "vs.")
        scores: dict[tuple, int] = {}
        has_home_flag: set = set()
        if team_logs is not None and len(team_logs):
            for r in team_logs.itertuples():
                gid = str(getattr(r, "game_id", ""))
                tm = norm("nba", str(getattr(r, "team_abbreviation", "")))
                pts = getattr(r, "pts", None)
                if gid and tm and pd.notna(pts):
                    scores[(gid, tm)] = int(float(pts))
                if "vs." in str(getattr(r, "matchup", "")):
                    has_home_flag.add(gid)
        opps, has, pfs, pas, gids, gdates = [], [], [], [], [], []
        for r in t.itertuples():
            gid = str(getattr(r, "game_id", ""))
            tm = norm("nba", str(getattr(r, "team_abbreviation", "")))
            mu = str(getattr(r, "matchup", "") or "")
            toks = mu.split()
            opp = norm("nba", toks[-1]) if toks else ""
            ha = 2 if (gid and gid not in has_home_flag and "@" in mu) else (1 if "vs." in mu else 0)
            opps.append(opp); has.append(ha)
            pfs.append(scores.get((gid, tm))); pas.append(scores.get((gid, opp)))
            gids.append(gid); gdates.append(str(getattr(r, "game_date", ""))[:10])
        t = t.assign(pos="", opp=opps, ha=has, pf=pfs, pa=pas, gid=gids, game_date_iso=gdates)
        return t.rename(columns={"player_name": "name", "team_abbreviation": "team", "game_date": "when"})
    if sport == "nhl":
        t = advanced.nhl_skater_boxscores(season).copy()
        m = t["toi"].astype(str).str.extract(r"(\d+):(\d+)").astype(float)
        sched_map: dict[str, tuple] = {}
        try:
            from backtest import historical_data as H
            s = pd.read_csv(io.BytesIO(http.get(H.SDV_NHL_SCHEDULE.format(season=season), as_json=False, cache_seconds=3600)), low_memory=False)
            for r in s.itertuples():
                gid = str(getattr(r, "game_id", ""))
                if not gid: continue
                aw = norm("nhl", str(getattr(r, "away_team_abbr", "")))
                hm = norm("nhl", str(getattr(r, "home_team_abbr", "")))
                aws = None if pd.isna(getattr(r, "away_score", None)) else int(float(r.away_score))
                hms = None if pd.isna(getattr(r, "home_score", None)) else int(float(r.home_score))
                sched_map[gid] = (aw, hm, aws, hms)
        except Exception:
            pass
        opps, has, pfs, pas, gids, gdates = [], [], [], [], [], []
        for r in t.itertuples():
            gid = str(getattr(r, "game_id", ""))
            tm = norm("nhl", str(getattr(r, "team_abbrev", "")))
            ha_raw = str(getattr(r, "home_away", "") or "").lower()
            sc = sched_map.get(gid)
            if sc:
                aw, hm, aws, hms = sc
                ha = 1 if (tm == hm or ha_raw == "home") else 0
                opp = aw if ha == 1 else hm
                pf, pa = (hms, aws) if ha == 1 else (aws, hms)
            else:
                ha = 1 if ha_raw == "home" else 0
                opp, pf, pa = "", None, None
            opps.append(opp); has.append(ha); pfs.append(pf); pas.append(pa)
            gids.append(gid); gdates.append(str(getattr(r, "game_date", ""))[:10])
        return t.assign(toi_min=(m[0] + m[1] / 60).round(1), opp=opps, ha=has, pf=pfs, pa=pas, gid=gids, game_date_iso=gdates).rename(columns={"player_name": "name", "team_abbrev": "team", "game_date": "when", "position": "pos"})
    t = advanced.nflverse_player_week(season).copy()
    gmap: dict[tuple, tuple] = {}
    try:
        gm = advanced.nflverse_games()
        gm = gm[gm["season"] == season]
        for r in gm.itertuples():
            wk = int(r.week)
            day = str(getattr(r, "gameday", ""))[:10]
            gid = str(getattr(r, "game_id", ""))
            aw, hm = norm("nfl", str(r.away_team)), norm("nfl", str(r.home_team))
            aws = None if pd.isna(getattr(r, "away_score", None)) else int(float(r.away_score))
            hms = None if pd.isna(getattr(r, "home_score", None)) else int(float(r.home_score))
            neu = str(getattr(r, "location", "") or "").lower() == "neutral"
            gmap[(wk, hm)] = (day, aw, 2 if neu else 1, hms, aws, gid)
            gmap[(wk, aw)] = (day, hm, 2 if neu else 0, aws, hms, gid)
    except Exception:
        pass
    opps, has, pfs, pas, gids, gdates = [], [], [], [], [], []
    for r in t.itertuples():
        wk = int(r.week) if pd.notna(getattr(r, "week", None)) else 0
        tm = norm("nfl", str(getattr(r, "team", "")))
        info = gmap.get((wk, tm))
        if info:
            day, opp, ha, pf, pa, gid = info
        else:
            day = f"Wk {wk}" if wk else ""
            opp = norm("nfl", str(getattr(r, "opponent_team", "") or ""))
            ha, pf, pa, gid = 0, None, None, ""
        opps.append(opp); has.append(ha); pfs.append(pf); pas.append(pa); gids.append(gid); gdates.append(day)
    return t.assign(opp=opps, ha=has, pf=pfs, pa=pas, gid=gids, game_date_iso=gdates).rename(columns={"player_display_name": "name", "week": "when", "position": "pos"})


def players(sport: str, t: pd.DataFrame, full_names: dict | None = None, include_all: bool = False) -> dict[str, list]:
    """Regulars on each player's current team who have played lately, most used first."""
    cols, out = STATS[sport], {}
    t = t.sort_values("when").copy(); t["team"] = t["team"].map(lambda x: norm(sport, str(x)))
    for c in cols.values(): t[c] = pd.to_numeric(t[c], errors="coerce").fillna(0)
    if sport == "nba": t = t[t["min"] > 0]
    has_meta = "opp" in t.columns and "ha" in t.columns
    recent = (lambda w: w >= t["when"].max() - 4) if sport == "nfl" else (lambda w: str(w)[:10] >= (datetime.fromisoformat(str(t["when"].max())[:10]) - timedelta(days=21)).date().isoformat())
    for _, g in t.groupby("player_id", sort=False):
        last = g.iloc[-1]
        if not include_all and (len(g) < 3 or not recent(last["when"])): continue
        tail = g.tail(KEEP)
        stats = {}
        for k, c in cols.items():
            v = g[c]; avg = float(v.mean())
            if sport == "nfl" and avg < FLOOR[k] and not (include_all and (v != 0).any()): continue
            stats[k] = [round(avg, 2), [round(float(x), 1) if k in ("min", "toi") else int(x) for x in tail[c]]]
        if not stats: continue
        use = stats.get("min") or stats.get("toi"); use = use[0] if use else sum(stats[k][0] for k in ("pass_yds", "rush_yds", "rec_yds") if k in stats)
        if not include_all and ((sport == "nba" and use < 10) or (sport == "nhl" and use < 9)): continue
        name = (full_names or {}).get((last["team"], str(last["name"])), str(last["name"]))
        rec = {"name": name, "pos": "" if pd.isna(last["pos"]) else str(last["pos"]), "gp": len(g), "last": str(last["when"])[:10], "stats": stats}
        if has_meta:
            g_list = []
            for r in tail.itertuples():
                d_str = str(getattr(r, "game_date_iso", "") or str(getattr(r, "when", ""))[:10])
                opp_s = norm(sport, str(getattr(r, "opp", "") or "")) if getattr(r, "opp", "") else ""
                ha_v = int(getattr(r, "ha", 0)) if pd.notna(getattr(r, "ha", None)) else 0
                tm_s = str(getattr(r, "team", "") or "")
                pf_v = None if pd.isna(getattr(r, "pf", None)) else int(float(getattr(r, "pf")))
                pa_v = None if pd.isna(getattr(r, "pa", None)) else int(float(getattr(r, "pa")))
                gid_s = str(getattr(r, "gid", "") or "")
                g_list.append([d_str, opp_s, ha_v, tm_s, pf_v, pa_v, gid_s])
            rec["games"] = g_list
        if include_all:
            rec["player_id"] = str(last["player_id"])
            rec["source_name"] = str(last["name"])
        out.setdefault(last["team"], []).append((use, rec))
    if include_all:
        return {k: [p for _, p in v] for k, v in out.items()}
    return {k: [p for _, p in sorted(v, key=lambda x: -x[0])[:16]] for k, v in out.items()}


def player_key(name) -> str:
    s = unicodedata.normalize("NFD", str(name or ""))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = re.sub(r"['’.]", "", s)
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return re.sub(r"\s+(jr|sr|ii|iii|iv)$", "", s)


def player_names_match(sport: str, a: str, b: str) -> bool:
    x, y = player_key(a), player_key(b)
    if not x or not y: return False
    if x == y: return True
    if sport != "nhl": return False
    for short, full, short_key, full_key in ((a, b, x, y), (b, a, y, x)):
        if re.match(r"^\s*\w\.\s+", str(short)) and not re.match(r"^\s*\w\.\s+", str(full)):
            xs, ys = short_key.split(" ", 1), full_key.split(" ", 1)
            if len(xs) == len(ys) == 2 and xs[0] == ys[0][:1] and xs[1] == ys[1]:
                return True
    return False


def extra_players(sport: str, t: pd.DataFrame, regular: dict, dash: dict, props: dict, names: dict, saved: dict | None = None) -> dict[str, list]:
    """Dated logs for players mentioned on the site but left out of the regular team lists.
    Reuses the logs already downloaded for the regular lists."""
    refs: dict[str, set] = {}
    texts: dict[str, list] = {}
    def add(team, name):
        if team and isinstance(name, str) and name.strip():
            refs.setdefault(norm(sport, str(team)), set()).add(name.strip())
    for key, rows in ((props or {}).get("games") or {}).items():
        if key.startswith(sport + ":"):
            for name, r in (rows or {}).items():
                if isinstance(r, dict): add(r.get("team"), name)
    for g in (dash.get("slate") or []) + (dash.get("recent") or []):
        if g.get("sport") != sport: continue
        sides = [norm(sport, str((g.get(side) or {}).get("abbr") or "")) for side in ("away", "home")]
        for r in g.get("injury_report") or []:
            if isinstance(r, dict): add(r.get("team"), r.get("player"))
        for r in g.get("scenarios") or []:
            if isinstance(r, dict): add(r.get("team"), r.get("player"))
        adj = g.get("availability_adjustment") or {}
        for r in adj.get("players") or []:
            if isinstance(r, dict): add(r.get("team"), r.get("player"))
        chunks = [d for d in g.get("drivers") or [] if isinstance(d, str)]
        chunks += [str(c.get("text") or "") for c in g.get("context_chips") or [] if isinstance(c, dict)]
        for note in ((g.get("how") or {}).get("notes") or {}).values():
            if isinstance(note, dict):
                if note.get("text"): chunks.append(str(note["text"]))
                for side in ("home", "away"):
                    if isinstance(note.get(side), list): chunks.extend(str(x) for x in note[side])
        for team in sides:
            if team: texts.setdefault(team, []).extend(chunks)

    # Index each player's latest team and names without rebuilding every player's log.
    base = t.sort_values("when")
    if sport == "nba": base = base[pd.to_numeric(base["min"], errors="coerce").fillna(0) > 0]
    latest = base.drop_duplicates("player_id", keep="last")
    people = []
    for r in latest[["player_id", "name", "team"]].itertuples(index=False):
        team = norm(sport, str(r.team)); raw = str(r.name)
        full = (names or {}).get((team, raw), raw)
        people.append((r.player_id, team, raw, full))

    exact: dict[str, list] = {}
    abbreviated: dict[str, list] = {}
    for person in people:
        for n in {person[2], person[3]}:
            exact.setdefault(player_key(n), []).append(person)
        if sport == "nhl":
            raw = person[2]
            if re.match(r"^\w\.\s+", raw):
                abbreviated.setdefault(player_key(raw), []).append(person)

    wanted: dict[tuple, tuple] = {}
    def request(team, person, display=None):
        pid = person[0]
        current = regular.get(team, [])
        if any(player_names_match(sport, q["name"], person[3]) or player_names_match(sport, q["name"], person[2]) for q in current):
            # Distinct NHL players can share an abbreviated name; only skip when this is the same published player.
            if team == person[1]: return
        wanted[(team, str(pid))] = (person, display)

    for team, ns in refs.items():
        for name in sorted(ns):
            matches = list({str(x[0]): x for x in exact.get(player_key(name), [])}.values())
            if not matches and sport == "nhl":
                parts = player_key(name).split(" ", 1)
                if len(parts) == 2:
                    matches = list({str(x[0]): x for x in abbreviated.get(parts[0][:1] + " " + parts[1], [])}.values())
            same = [x for x in matches if x[1] == team]
            if same: matches = same
            if len(matches) == 1:
                request(team, matches[0], name)

    # Names mentioned only in explanatory text, matched against that game's two teams.
    normalized_texts = {team: " " + " | ".join(player_key(x) for x in chunks) + " " for team, chunks in texts.items()}
    for person in people:
        team = person[1]
        text = normalized_texts.get(team)
        if not text: continue
        for n in {person[2], person[3]}:
            k = player_key(n)
            if " " in k and (" " + k + " ") in text:
                request(team, person)
                break

    # Keep previously published extra logs while the player is still in this season's data.
    by_id = {str(x[0]): x for x in people}
    for team, old in ((saved or {}).get("teams") or {}).items():
        for q in old.get("extra_players") or []:
            person = by_id.get(str(q.get("player_id")))
            if person:
                request(norm(sport, team), person, q.get("name"))

    if not wanted: return {}
    ids = {str(person[0]) for person, _ in wanted.values()}
    subset = t[t["player_id"].astype(str).isin(ids)]
    built = players(sport, subset, names, include_all=True)
    records = {q["player_id"]: q for rows in built.values() for q in rows}
    out: dict[str, list] = {}
    for (team, pid), (person, display) in wanted.items():
        q = records.get(pid)
        if not q: continue
        q = dict(q)
        q.pop("source_name", None)
        # Prefer a full name when the source abbreviates it.
        if display and sport == "nhl" and re.match(r"^\w\.\s+", q["name"]) and not re.match(r"^\w\.\s+", display) and player_names_match(sport, q["name"], display):
            q["name"] = display
        out.setdefault(team, []).append(q)
    return {k: sorted(v, key=lambda q: q["name"]) for k, v in out.items()}


def nhl_names(props: dict) -> dict:
    """The NHL logs shorten first names. Sportsbook lists have them in full."""
    out = {}
    for key, rows in (props.get("games") or {}).items():
        if key.startswith("nhl:"):
            for name, r in rows.items():
                first, _, rest = name.partition(" ")
                k = (norm("nhl", str(r.get("team"))), f"{first[:1]}. {rest}"); out[k] = None if k in out and out[k] != name else name
    return {k: v for k, v in out.items() if v}


def build(sport: str, espn: list[str], dash: dict, saved: dict, names: dict, now: datetime, props: dict | None = None, history: dict | None = None) -> dict:
    day = now.astimezone(ET).date(); season = season_of(sport, day); back = {norm(sport, a): a for a in espn}
    old = {norm(sport, k): {**v, "games": [[g[0], norm(sport, g[1]), *g[2:]] for g in v.get("games") or []]} for k, v in (saved.get("teams") or {}).items()} if saved.get("season") == season else {}
    g = games(sport, merge(board_results(sport, dash), results(sport, season)), old, day.isoformat())
    p, through, extras = {}, None, {}
    if sport in STATS:
        t = player_rows(sport, season); p = players(sport, t, names)
        if props is not None:
            try:
                extras = extra_players(sport, t, p, dash, props, names, saved if saved.get("season") == season else {})
            except Exception as e:   # extra logs must not prevent the regular team pages from publishing
                print(f"WARNING: no extra {sport} player logs: {e!r}")
                extras = {norm(sport, k): v.get("extra_players") or [] for k, v in ((saved.get("teams") or {}) if saved.get("season") == season else {}).items()}
        through = f"Week {int(t['when'].max())}" if sport == "nfl" else str(t["when"].max())[:10]
        if history is not None:
            try:
                import player_history
                history[sport] = player_history.build(sport, t, espn, names, season, norm)
            except Exception as e:   # display-only history must not stop the regular team pages
                print(f"WARNING: no {sport} player history: {e!r}")
    def map_players(plist: list[dict]) -> list[dict]:
        mapped = []
        for pl in plist:
            if "games" in pl:
                pl = {**pl, "games": [[gm[0], back.get(gm[1], gm[1]), gm[2], back.get(gm[3], gm[3]), gm[4], gm[5], gm[6]] for gm in pl["games"]]}
            mapped.append(pl)
        return mapped
    teams = {back[k]: {"games": [[x[0], back.get(x[1], x[1]), *x[2:]] for x in v], "players": map_players(p.get(k, []))} for k, v in sorted(g.items()) if k in back}
    for k in g:
        if k in back and extras.get(k):
            teams[back[k]]["extra_players"] = map_players(extras[k])
    return {"season": season, "players_through": through, "teams": teams}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    for a in ("--teams", "--dashboard", "--props", "--out"): ap.add_argument(a, type=Path, required=True)
    args = ap.parse_args(argv); load = lambda p: json.loads(p.read_text()) if p.exists() else {}
    props = load(args.props)
    standings, dash, names, now = load(args.teams), load(args.dashboard), nhl_names(props), datetime.now(timezone.utc)
    for sport in ("nfl", "nba", "nhl", "mlb"):
        try:
            f = args.out / f"{sport}.json"; saved = load(f); espn = [t["abbr"] for t in standings["sports"][sport]["teams"]]
            history = {}
            page = build(sport, espn, dash, saved, names, now, props=props, history=history)
            if len(page["teams"]) < len(espn) * 0.8: raise RuntimeError(f"only {len(page['teams'])} teams")
            if {k: v for k, v in saved.items() if k != "generated_at"} != page:     # no commit when nothing changed
                write(f, {"generated_at": now.isoformat(timespec="seconds"), **page}, indent=None)
            if sport in history:
                try:
                    import player_history
                    player_history.save(args.out / "history" / f"{sport}.json", history[sport])
                except Exception as e:
                    print(f"WARNING: no {sport} player history saved: {e!r}")
            gs = [g for t in page["teams"].values() for g in t["games"]]
            print(f"Team pages {sport}: {len(gs) // 2} games, {sum(g[6] is not None for g in gs) // 2} with lines, {sum(len(t['players']) for t in page['teams'].values())} players")
        except Exception as e:   # keep the last good copy for this sport
            print(f"WARNING: no {sport} team pages: {e!r}")


if __name__ == "__main__":
    main()
