"""Outcome-only NFL challenger and chronological audit.

Forecasts use prior-week game scores and starting QB identities, never market
columns or the target game's QB. The additive QB effect is deliberately shrunk.
No changes are made to the production model. Historical tests lack archived
pregame injury reports, so they exercise the participation-only method.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta
import json
import math
from pathlib import Path
import re
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

VERSION = "nfl_outcomes_qb_v1"
COLUMNS = ("game_id", "season", "week", "gameday", "gametime", "espn",
           "home_team", "away_team", "home_score", "away_score", "location",
           "home_qb_id", "away_qb_id", "home_qb_name", "away_qb_name")
HALF_WEEKS, TEAM_RIDGE, QB_RIDGE = 16., 4., 12.
QB_HISTORY = 6
ET = ZoneInfo("America/New_York")


def load_games(frame):
    # Physically discard all market columns at the input boundary.
    g = frame.loc[:, list(COLUMNS)].copy()
    g["gameday"] = pd.to_datetime(g["gameday"], errors="coerce")
    for col in ("season", "week", "home_score", "away_score"):
        g[col] = pd.to_numeric(g[col], errors="coerce")
    g = g.dropna(subset=["season", "week", "gameday", "game_id", "home_team", "away_team"])
    g = g.drop_duplicates("game_id", keep=False)
    return g.sort_values(["season", "week", "gameday", "game_id"]).reset_index(drop=True)


def norm(name):
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def clock(season, week):
    return (season - 2000) * 22 + week


def known(q):
    return isinstance(q, str) and bool(q)


def training(g, season, week, day):
    # Require both earlier week and earlier calendar date. Current-week final
    # scores, future games, and scheduled starting QB identities cannot enter.
    cutoff = clock(season, week)
    prior = clock(g["season"], g["week"]) < cutoff
    return g[prior & (g["gameday"] < pd.Timestamp(day)) &
             (g["season"] >= season - 4) & g["home_score"].notna() &
             g["away_score"].notna()].copy()


def participation(history, team):
    starts = []
    names = {}
    for r in history[(history["home_team"] == team) | (history["away_team"] == team)].itertuples():
        q, name = (r.home_qb_id, r.home_qb_name) if r.home_team == team else (r.away_qb_id, r.away_qb_name)
        if known(q):
            starts.append(q)
            if isinstance(name, str) and name.strip():
                names.setdefault(norm(name), set()).add(q)
    return starts[-QB_HISTORY:], names


def availability(names, team, rows):
    """Exact team/full-name matches only. Unknown names aren't assigned values."""
    misses, unmatched = {}, []
    for r in rows or []:
        if r.get("team") != team or str(r.get("position", "")).upper() != "QB":
            continue
        status = str(r.get("status", "")).lower().strip()
        p = {"out": 1., "ir": 1., "injured reserve": 1., "doubtful": .97,
             "questionable": .5, "active": 0., "available": 0., "probable": .1}.get(status)
        if p is None:
            continue
        ids = names.get(norm(r.get("player", "")), set())
        if len(ids) != 1:
            unmatched.append(str(r.get("player", "")))
            continue
        q = next(iter(ids))
        misses[q] = max(misses.get(q, 0.), p)
    return misses, sorted(set(unmatched))


def qb_distribution(starts, miss=None):
    """Last starter first; if he may sit, distribute that chance to recently
    observed alternatives, with an explicit unknown-QB fallback. This is
    an expected lineup, NOT a claim of confirmed starters."""
    if not starts:
        return {None: 1.}
    miss = miss or {}
    # Prior probability of alternatives comes from past starts only. New
    # unobserved backups receive the remaining probability, never a made-up id.
    ordered = list(dict.fromkeys(reversed(starts)))
    remaining, out = 1., {}
    for q in ordered:
        p = min(1., max(0., float(miss.get(q, 0.))))
        use = remaining * (1 - p)
        if use:
            out[q] = use
        remaining *= p
    if remaining:
        out[None] = remaining
    return out


class OutcomeRating:
    def __init__(self, history, season, week, qb=False):
        self.qb = qb
        self.teams = sorted(set(history["home_team"]) | set(history["away_team"]))
        self.players = sorted({x for x in list(history["home_qb_id"]) +
                               list(history["away_qb_id"]) if known(x)}) if qb else []
        self.ti = {t: i for i,t in enumerate(self.teams)}
        self.qi = {q: len(self.teams) + i for i,q in enumerate(self.players)}
        self.k = len(self.teams) + len(self.players)
        X = np.zeros((len(history), self.k + 1))
        for i,r in enumerate(history.itertuples()):
            X[i,self.ti[r.home_team]] += 1
            X[i,self.ti[r.away_team]] -= 1
            X[i,self.k] = r.location != "Neutral"
            if qb:
                if r.home_qb_id in self.qi: X[i,self.qi[r.home_qb_id]] += 1
                if r.away_qb_id in self.qi: X[i,self.qi[r.away_qb_id]] -= 1
        age = clock(season, week) - clock(history["season"].to_numpy(), history["week"].to_numpy())
        w = 0.5 ** (age / HALF_WEEKS)
        y = (history["home_score"] - history["away_score"]).clip(-24,24).to_numpy()
        ridge = np.array([TEAM_RIDGE]*len(self.teams) + [QB_RIDGE]*len(self.players) + [.1])
        self.b = np.linalg.solve((X*w[:, None]).T @ X + np.diag(ridge), (X*w[:, None]).T @ y)

    def margin(self, home, away, neutral, home_qbs=None, away_qbs=None):
        if home not in self.ti or away not in self.ti:
            return None
        val = self.b[self.ti[home]] - self.b[self.ti[away]] + (0 if neutral else self.b[self.k])
        def contribution(dist):
            return sum(p*self.b[self.qi[q]] for q,p in (dist or {}).items() if q in self.qi)
        return float(val + contribution(home_qbs) - contribution(away_qbs))


def win(p):
    return .5 * (1 + math.erf(p / (13.5 * math.sqrt(2))))


def fit(history, season, week):
    return OutcomeRating(history,season,week), OutcomeRating(history,season,week,qb=True)


def predict(history, models, home, away, neutral, injuries=None):
    if len(history) < 128:
        return None
    base, qb = models
    dists, inputs = {}, {}
    for t in (home,away):
        starts,names = participation(history,t)
        if not starts:
            return None
        miss, unknown = availability(names,t,injuries)
        dist = qb_distribution(starts,miss)
        dists[t] = dist
        inputs[t] = {"last_starter_id":starts[-1], "expected_qbs":[{"id":q,"probability":round(p,4)} for q,p in dist.items()],
                     "matched_miss_probability":miss, "unmatched_reported_qbs":unknown}
    plain = base.margin(home,away,neutral)
    candidate = qb.margin(home,away,neutral,dists[home],dists[away])
    if plain is None or candidate is None:
        return None
    return {"version":VERSION, "score_only_margin":round(plain,4), "qb_margin":round(candidate,4),
            "score_only_win":round(win(plain),6), "qb_win":round(win(candidate),6), "inputs":inputs}


def metrics(rows):
    out = {"n":len(rows)}
    for label,marg,wp in (("scores_only","score_only_margin","score_only_win"),("qb","qb_margin","qb_win"),("incumbent","incumbent_margin","incumbent_win")):
        selected = [r for r in rows if marg in r and wp in r]
        if not selected: continue
        errors = [r[marg]-r["actual_margin"] for r in selected]
        decisions = [r for r in selected if r["actual_margin"] != 0]
        out[label] = {"n":len(errors),"mae":round(float(np.mean(np.abs(errors))),4),
                      "rmse":round(float(np.sqrt(np.mean(np.square(errors)))),4),
                      "winner_n":len(decisions),"winner_accuracy":round(float(np.mean([(r[wp]>=.5)==(r["actual_margin"]>0) for r in decisions])),4) if decisions else None,
                      "brier":round(float(np.mean([(r[wp]-(r["actual_margin"]>0))**2 for r in decisions])),5) if decisions else None}
    if rows:
        # Resample weeks (not individual games); avoid falsely precise intervals
        # from games sharing a week. This is exploratory, not a promotion test.
        for label, comparator in (("score_only", "score_only_margin"), ("incumbent", "incumbent_margin")):
            paired = [r for r in rows if comparator in r]
            if not paired: continue
            delta = [abs(r["qb_margin"]-r["actual_margin"])-abs(r[comparator]-r["actual_margin"]) for r in paired]
            out[f"paired_mae_delta_vs_{label}"] = round(float(np.mean(delta)),4)
            groups = {}
            for r,d in zip(paired,delta):
                k = r.get("block")
                if k is None: continue
                n,total = groups.get(k,(0,0.))
                groups[k] = (n+1,total+d)
            if len(groups)>=10 and sum(n for n,_ in groups.values())==len(paired):
                values=np.array(list(groups.values()))
                idx=np.random.default_rng(42).integers(0,len(values),size=(4000,len(values)))
                sampled=values[idx].sum(axis=1)
                lo,hi=np.quantile(sampled[:,1]/sampled[:,0],[.025,.975])
                out[f"paired_mae_delta_95pct_week_bootstrap_vs_{label}"]=[round(float(lo),4),round(float(hi),4)]
    return out


def replay(g, begin, end):
    rows = []
    complete = g[g["home_score"].notna() & g["away_score"].notna()]
    for (s,w), group in complete[(complete["season"]>=begin)&(complete["season"]<=end)].groupby(["season","week"]):
        hist = training(g,s,w,group["gameday"].min())
        if len(hist)<128: continue
        models=fit(hist,s,w)
        for r in group.itertuples():
            pred=predict(hist, models,r.home_team,r.away_team,r.location=="Neutral")
            if pred:
                rows.append({**pred,"season":int(s),"block":f"{int(s)}-{int(w)}","game":r.game_id,"actual_margin":float(r.home_score-r.away_score)})
    return {"overall":metrics(rows), "by_season":{str(s):metrics([r for r in rows if r["season"]==s]) for s in range(begin,end+1)}}


def espn_id(v):
    try:
        return str(int(v))
    except (TypeError,ValueError,OverflowError):
        return None


def current_candidates(g, dashboard, now):
    """Exact event + teams + kickoff check. Never read from target QB fields."""
    from config import norm_nfl
    if (dashboard.get("meta") or {}).get("automation",{}).get("mode") != "standalone":
        return {}
    out, cache = {}, {}
    for card in dashboard.get("slate") or []:
        if card.get("sport")!="nfl" or card.get("status")!="STATUS_SCHEDULED" or card.get("carried_snapshot"):
            continue
        try:
            start = datetime.fromisoformat(card["start_utc"].replace("Z","+00:00"))
            if now>=start: continue
            home,away = [norm_nfl(card[s]["abbr"]) for s in ("home","away")]
            event = str(card["event_id"])
            matches = g[g["espn"].map(espn_id)==event]
            if len(matches)!=1: continue
            r=matches.iloc[0]
            local=datetime.combine(r["gameday"].date(),datetime.strptime(r["gametime"],"%H:%M").time(),ET)
            if (r["home_team"],r["away_team"])!=(home,away) or abs(local-start)>timedelta(minutes=15): continue
            k=(r["season"],r["week"],r["gameday"].date())
            if k not in cache:
                h=training(g,*k)
                cache[k]=(h,fit(h,*k[:2])) if len(h)>=128 else (h,None)
            h,models=cache[k]
            if models is None: continue
            rows=[{**x,"team":norm_nfl(x["team"])} for x in card.get("injury_report") or [] if isinstance(x,dict) and x.get("team")]
            pred=predict(h,models,home,away,r["location"]=="Neutral",rows)
            if pred: out[event]=pred
        except (TypeError,ValueError,KeyError,AttributeError):
            continue
    return out


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--csv",type=Path,help="nflverse schedule CSV; otherwise use public data")
    p.add_argument("--out",required=True,type=Path)
    p.add_argument("--begin",type=int,default=2022)
    p.add_argument("--end",type=int,default=2025)
    a=p.parse_args()
    if a.csv: frame=pd.read_csv(a.csv,low_memory=False)
    else:
        from data.advanced import nflverse_games
        frame=nflverse_games()
    g=load_games(frame)
    report={"version":VERSION,"source":"nflverse/nfldata data/games.csv, scores and previous QB starts only",
            "method":"prior weeks only, fixed model specification; no archived pregame injuries used; not a comparison to the production model",
            "period":[a.begin,a.end],**replay(g,a.begin,a.end)}
    a.out.write_text(json.dumps(report,indent=2,allow_nan=False)+"\n")
    print(json.dumps(report,indent=2))


if __name__=="__main__":
    main()
