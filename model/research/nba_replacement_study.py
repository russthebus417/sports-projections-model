"""Archived pregame NBA rotation replay, using no market data or credentials.

Fixed challenger parameters. 2024/25 are earlier validation seasons; 2026 is
a separate chronological holdout. No outcome-driven coefficient fitting.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import date
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from backtest import historical_data as H
from data import advanced
from models import nba_lineup as L
from models.nba_replacements import VERSION, regulation_minutes, replacement_minutes

MISS = {"out": 1., "doubtful": .75, "questionable": .5, "probable": .1, "available": 0.}
SEASONS = (2024, 2025, 2026)
PLAYER_STATS = ("pts", "reb", "ast")


def report_utc(value):
    """Explicit offsets respected; naive archive timestamps conservatively ET.

    The later of the two plausible clocks (UTC or Eastern) prevents including
    a post-cutoff report when naive timestamp conventions are ambiguous.
    """
    try:
        t = pd.Timestamp(value)
        if pd.isna(t):
            return pd.NaT
        if t.tzinfo is None:
            t = t.tz_localize("America/New_York", ambiguous="NaT", nonexistent="NaT")
        return t.tz_convert("UTC")
    except (ValueError, TypeError):
        return pd.NaT


def snapshot(rows, tip, teams, lead):
    if rows is None or pd.isna(tip):
        return None
    cutoff = tip - pd.Timedelta(minutes=lead)
    eligible = rows[(rows["utc"] <= cutoff) & (rows["utc"] >= cutoff - pd.Timedelta(hours=24))]
    result = {}
    for team in teams:
        sub = eligible[eligible.team_id == team]
        if sub.empty:
            return None
        sub = sub[sub.utc == sub.utc.max()]
        if sub.current_status.fillna("").astype(str).str.lower().str.contains("not yet submitted").any():
            return None
        statuses = {}
        for x in sub.itertuples():
            s = str(x.current_status).strip().lower()
            if pd.notna(x.person_id) and s in MISS:
                p = int(x.person_id)
                # Conflicting duplicate listings cannot establish a confirmed out.
                statuses[p] = min(statuses.get(p, 1.), MISS[s])
        result[team] = statuses
    return result


def collect(seasons):
    for season in seasons:
        print(f"Loading NBA {season}: schedule, box scores, timestamped injury reports, dated impacts", flush=True)
        g = H.load_multiseason_nba((season,))
        pl = advanced.nba_player_game_logs(season)
        inj = advanced.nba_injury_report_archive(season)
        imp = advanced.nba_current_impact(season)
        pl = pl[pd.to_numeric(pl["min"], errors="coerce") > 0].copy()
        pl["team"] = pl.team_abbreviation.map(lambda x: H.norm_team("nba", str(x)))
        mins = {(int(gid), t): dict(zip(p.player_id.astype(int), p["min"].astype(float)))
                for (gid, t), p in pl.groupby(["game_id", "team"])}
        for col in PLAYER_STATS:
            pl[col] = pd.to_numeric(pl[col], errors="coerce")
        box = {(int(gid), t): {int(p.player_id): np.array([p.pts,p.reb,p.ast],dtype=float)
                              for p in team_rows.itertuples()}
               for (gid,t),team_rows in pl.groupby(["game_id","team"])}
        inj = inj.dropna(subset=["game_id", "report_datetime"]).copy()
        # Parse unique snapshots only (thousands rather than millions of rows).
        times = {x: report_utc(x) for x in inj.report_datetime.unique()}
        inj["utc"] = pd.to_datetime(inj.report_datetime.map(times), utc=True)
        inj["game_id"] = inj.game_id.astype(int)
        reports = dict(tuple(inj.groupby("game_id")))
        imp = imp.dropna(subset=["player_id", "as_of", "current_impact"]).copy()
        imp["day"] = pd.to_datetime(imp.as_of, errors="coerce", utc=True).dt.strftime("%Y-%m-%d")
        imp = imp.dropna(subset=["day"]).sort_values("day")
        ratings = {int(p): (x.day.values.astype(str), x.current_impact.astype(float).values)
                   for p, x in imp.groupby("player_id")}
        yield season, g, mins, reports, ratings, box


def rest(days, day):
    gap = (day-days[-1]).days - 1 if days else 7
    return {"b2b": gap == 0, "three_in_4": sum(1 <= (day-d).days <= 3 for d in days[-4:]) >= 2,
            "rest_days": max(0, gap)}


def rating_before(ratings, players, d):
    result = {}
    for p in players:
        if p in ratings:
            dates, v = ratings[p]
            i = np.searchsorted(dates, d, side="left") - 1
            if i >= 0 and math.isfinite(v[i]):
                result[p] = float(v[i])
    return result


def minute_error(p, a):
    # Half L1 = actual minutes that would need reallocation (both sum ~240).
    return .5 * sum(abs(p.get(i, 0.)-a.get(i, 0.)) for i in p.keys() | a.keys())


def summarize(rows, key):
    a = [r for r in rows if key(r)]
    if not a:
        return {"n": 0}
    fields = [("minute", "minute_reallocation_mae"), ("impact", "lineup_impact_mae")]
    out = {"n": len(a)}
    for p, name in fields:
        pairs = np.array([(r[p+"_base"], r[p+"_new"]) for r in a], dtype=float)
        valid = np.isfinite(pairs).all(axis=1)
        if valid.any():
            vals = pairs[valid].mean(axis=0)
            out[name] = {"n": int(valid.sum()), "incumbent": round(float(vals[0]), 4),
                         "challenger": round(float(vals[1]), 4), "delta": round(float(vals[1]-vals[0]), 4)}
    return out


def margin_summary(rows, changed_only=False):
    a = [r for r in rows if not changed_only or r["changed"]]
    if not a:
        return {"n": 0}
    errs = np.asarray([(r["base"]-r["actual"], r["new"]-r["actual"]) for r in a])
    vals = np.sqrt((errs**2).mean(axis=0))
    # Resample calendar dates, keeping games from the same day together.
    by_day = defaultdict(list)
    for r, e in zip(a, errs):
        by_day[r["date"]].append(e)
    daily = np.asarray([((np.asarray(x)**2).sum(axis=0).tolist()+[len(x)]) for x in by_day.values()])
    rng = np.random.default_rng(917)
    samples = daily[rng.integers(0, len(daily), size=(1000,len(daily)))].sum(axis=1)
    rmse = np.sqrt(samples[:,:2]/samples[:,2,None])
    ci = np.quantile(rmse[:,1]-rmse[:,0], [.025,.975])
    return {"n":len(a), "incumbent_rmse":round(float(vals[0]),4), "challenger_rmse":round(float(vals[1]),4),
            "delta":round(float(vals[1]-vals[0]),4), "delta_95pct_day_bootstrap":np.round(ci,4).tolist()}


def prior_stat_rates(entries, before_index):
    """Pure minutes-times-rate model: last 20 prior team games, 10-game half-life."""
    recent = [(age, m, v) for idx,m,v in entries if 0 < (age:=before_index-idx) <= 20]
    if len(recent) < 3 or sum(m for _,m,_ in recent) < 60:
        return None
    weights = np.asarray([.5**(age/10) for age,_,_ in recent])
    return (np.asarray([v for _,_,v in recent])*weights[:,None]).sum(axis=0) / sum(w*m for w,(_,m,_) in zip(weights,recent))


def player_summary(rows, changed_only=False):
    pairs=[(a,b) for changed,a,b in rows if not changed_only or changed]
    if not pairs:
        return {"n":0}
    errors=np.asarray(pairs).mean(axis=0)
    return {"n":len(pairs), **{k:{"incumbent_mae":round(float(errors[0,i]),4),
            "challenger_mae":round(float(errors[1,i]),4),"delta":round(float(errors[1,i]-errors[0,i]),4)}
            for i,k in enumerate(PLAYER_STATS)}}


def replay(source, lead):
    season, games, mins, reports, ratings, *extra = source
    box = extra[0] if extra else {}
    hist, days = defaultdict(L.TeamHistory), defaultdict(list)
    teams, matches, counters = [], [], Counter()
    stat_history, player_errors = defaultdict(list), []
    games = games.drop_duplicates("game_id", keep=False)
    for d, group in games.sort_values(["game_date","game_id"]).groupby("game_date", sort=True):
        d = str(d)[:10]
        day = date.fromisoformat(d)
        updates = []
        for r in group.itertuples():
            counters["games"] += 1
            sides = ((r.abbr_home, r.team_id_home, r.pts_home, r.pts_away, 2.),
                     (r.abbr_away, r.team_id_away, r.pts_away, r.pts_home, -2.))
            actual = {t: mins.get((int(r.game_id),t), {}) for t, *_ in sides}
            updates.append((r, sides, actual))
            if not r.start_time_verified or min(len(hist[t].net) for t, *_ in sides) < L.MIN_GAMES:
                continue
            counters["verified_start_with_history"] += 1
            st = snapshot(reports.get(int(r.game_id)), pd.to_datetime(r.scheduled_start_utc, utc=True, errors="coerce"),
                          [s[1] for s in sides], lead)
            if st is None:
                continue
            counters["pregame_reports_both_teams"] += 1
            views, alternative, rests, changed = [], [], [], False
            for t, tid, *_ in sides:
                h = hist[t]
                base = L.expected_minutes(h, st[tid])
                new, evidence = replacement_minutes(h, st[tid], base)
                act = regulation_minutes(actual[t])
                players = set(base) | set(act) | {p for g in h.minutes for p in g}
                rating = rating_before(ratings, players, d)
                good_ratings = bool(act and sum(m for p,m in act.items() if p in rating) >= 204
                                    and sum(m for p,m in base.items() if p in rating) >= 204)
                if act and base:
                    a = {"changed": evidence["weight"] > 0, "minute_base": minute_error(base,act),
                         "minute_new": minute_error(new,act), "impact_base": float("nan"), "impact_new":float("nan")}
                    if good_ratings:
                        observed = L.strength(act, rating, True)
                        a.update(impact_base=abs(L.strength(base,rating,True)-observed),
                                 impact_new=abs(L.strength(new,rating,True)-observed))
                    teams.append(a)
                # Evaluate a line-free player-stat forecast with identical prior
                # per-minute rates. Eligibility is pregame only, including DNPs.
                today_box = box.get((int(r.game_id),t))
                if act and today_box is not None and all(np.isfinite(v).all() for v in today_box.values()):
                    for p, m in base.items():
                        if m < 5:
                            continue
                        rate = prior_stat_rates(stat_history[t,p], len(h.net))
                        if rate is None:
                            continue
                        actual_stats = today_box.get(p, np.zeros(len(PLAYER_STATS)))
                        player_errors.append((evidence["weight"] > 0, np.abs(m*rate-actual_stats),
                                              np.abs(new.get(p,0.)*rate-actual_stats)))
                if not good_ratings:
                    continue
                v = L.team_view(h, rating, st[tid])
                views.append(v)
                alternative.append({**v, "lineup": L.strength(new,rating,True)})
                rests.append(rest(days[t],day))
                changed |= evidence["weight"] > 0
            if len(views) == 2:
                # The same fixed coefficients/home assumption for both variants;
                # only expected lineup minutes differ. Not a full live ensemble.
                base = L.margin(*views,*rests,home_abbr=r.abbr_home)
                new = L.margin(*alternative,*rests,home_abbr=r.abbr_home)
                matches.append({"date":d,"actual":float(r.pts_home-r.pts_away),"base":base,"new":new,"changed":changed})
        # Strict day-level separation: today's outcomes cannot enter today's forecasts.
        for r, sides, actual in updates:
            for t, _, pts, opp, court in sides:
                h=hist[t]
                for p, v in box.get((int(r.game_id),t),{}).items():
                    m=actual[t].get(p,0.)
                    if m>0 and np.isfinite(v).all() and (v>=0).all():
                        stat_history[t,p].append((len(h.net),m,v))
                h.net.append(100*(pts-opp)/r.pace-court)
                h.minutes.append(actual[t])
                h.pace.append(r.pace)
                h.ortg.append(100*pts/r.pace)
                h.drtg.append(100*opp/r.pace)
                days[t].append(day)
    return {"season_end":season,"counts":dict(counters),"team_all":summarize(teams,lambda r:True),
            "team_changed":summarize(teams,lambda r:r["changed"]),"margin_all":margin_summary(matches),
            "margin_changed":margin_summary(matches,True),
            "player_stats_all":player_summary(player_errors),
            "player_stats_changed":player_summary(player_errors,True)}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--out", default="output/nba-replacement-study.json")
    p.add_argument("--seasons", nargs="+", type=int, default=list(SEASONS))
    args = p.parse_args()
    out = {"version":VERSION,"market_inputs":False,"holdout_season":2026,"lead_minutes":[60,360],
           "rating_date":"strictly prior calendar day","player_stats":"Pregame eligible players, prior same-team rates x expected minutes; DNP=0, actual counts include OT; no props lines", "results":[]}
    for source in collect(args.seasons):
        for lead in out["lead_minutes"]:
            r = replay(source,lead)
            r["lead_minutes"]=lead
            out["results"].append(r)
            print(f"Completed {source[0]} / {lead} minutes: {r['counts']}",flush=True)
    if not any(r["team_changed"]["n"] for r in out["results"]):
        raise RuntimeError("No valid historical replacement cases; inspect archive/source coverage")
    path=Path(args.out)
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(out,indent=2)+"\n")
    print(path.read_text())


if __name__ == "__main__":
    main()
