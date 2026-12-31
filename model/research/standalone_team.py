"""Score-only opponent-adjusted offense/defense challenger.

Fit on completed games using exponentially discounted ridge least squares.
Replay games by calendar day, updating only after all forecasts for that day.
No market columns, prices or market-conditioned game selection.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from models.elo import EloRatingEngine, ELO_CONFIGS

VERSION = "opponent_scores_v1"
# Fixed specifications, chosen before replay: calendar-day decay, ridge in
# effective games, residual margin SD for an approximate win probability.
SETTINGS = {
    "nfl": (160., 6., 13.5),
    "nba": (75., 10., 13.5),
    "nhl": (100., 12., 2.4),
    "mlb": (90., 16., 3.2),
}
COLUMNS = ("game_id", "season", "date", "home", "away", "hs", "as", "neutral")


def clean(frame):
    g = frame.loc[:, list(COLUMNS)].copy()
    g["date"] = pd.to_datetime(g["date"], errors="coerce").dt.normalize()
    for col in ("season", "hs", "as"):
        g[col] = pd.to_numeric(g[col], errors="coerce")
    g = g.dropna(subset=list(COLUMNS))
    g = g[g["neutral"].isin([True, False]) & np.isfinite(g["hs"]) & np.isfinite(g["as"]) &
          (g["hs"] >= 0) & (g["as"] >= 0) & (g["home"] != g["away"])]
    # Never count ambiguous duplicate fixtures twice.
    return g.drop_duplicates("game_id", keep=False).sort_values(["date", "game_id"])


class OpponentScores:
    """Online ridge sufficient statistics; attacking team and opposing defense
    get separate coefficients. Positive defense coefficient = more conceded."""
    def __init__(self, sport):
        self.half, self.ridge, self.sd = SETTINGS[sport]
        self.prior = ELO_CONFIGS[sport].lg_team_score_prior
        self.index = {}
        self.a = np.zeros((2, 2))
        self.b = np.zeros(2)
        self.day = None
        self.coef = None

    def advance(self, day):
        day = pd.Timestamp(day).normalize()
        if self.day is not None and day < self.day:
            raise ValueError("Cannot move rating backwards")
        if self.day is not None and day > self.day:
            factor = .5 ** ((day - self.day).days / self.half)
            self.a *= factor
            self.b *= factor
            self.coef = None
        self.day = day

    def _add(self, team):
        if team not in self.index:
            self.index[team] = len(self.b)
            self.a = np.pad(self.a, ((0, 2), (0, 2)))
            self.b = np.pad(self.b, (0, 2))
            self.coef = None

    def _design(self, team, opponent, venue, add=False):
        if add:
            self._add(team)
            self._add(opponent)
        x = np.zeros(len(self.b))
        x[0], x[1] = 1., venue
        if team in self.index:
            x[self.index[team]] = 1.
        if opponent in self.index:
            x[self.index[opponent] + 1] = 1.
        return x

    def predict(self, home, away, neutral=False):
        if self.coef is None:
            penalty = np.full(len(self.b), self.ridge)
            penalty[:2] = [4., 8.]
            self.coef = np.linalg.solve(self.a + np.diag(penalty), self.b)
        h = max(.25, self.prior + self._design(home, away, 0. if neutral else .5) @ self.coef)
        a = max(.25, self.prior + self._design(away, home, 0. if neutral else -.5) @ self.coef)
        margin = float(h-a)
        return {"margin": margin, "total": float(h+a),
                "win": .5 * (1. + math.erf(margin / (self.sd * math.sqrt(2))))}

    def update(self, home, away, hs, a_score, neutral=False):
        self._add(home)
        self._add(away)
        x = self._design(home, away, 0. if neutral else .5)
        y = self._design(away, home, 0. if neutral else -.5)
        self.a += np.outer(x, x) + np.outer(y, y)
        self.b += x*(hs-self.prior) + y*(a_score-self.prior)
        self.coef = None


def replay(frame, sport, begin, end):
    """First predict every game on a day, then ingest results. This deliberately
    excludes earlier games on the same day, including MLB doubleheaders."""
    g = clean(frame)
    g = g[g["season"] <= end]
    model = OpponentScores(sport)
    elo = EloRatingEngine(sport)
    rows = []
    for _, day in g.groupby("date", sort=True):
        date = day["date"].iloc[0]
        model.advance(date)
        season = int(day["season"].iloc[0])
        elo.regress_for_new_season(season)
        for r in day.itertuples(index=False, name=None):
            event, year, _, home, away, hs, a_score, neutral = r
            if not begin <= year <= end:
                continue
            prior = elo.predict(home, away, neutral=bool(neutral))
            baseline = {"margin":prior["proj_margin"], "total":prior["proj_total"], "win":prior["home_win_prob"]}
            candidate = model.predict(home, away, neutral=bool(neutral))
            blend = {k:.5*(baseline[k]+candidate[k]) for k in baseline}
            rows.append({"game":str(event), "season":int(year), "block":date.strftime("%G-%V"),
                         "margin":float(hs-a_score), "total":float(hs+a_score),
                         "elo":baseline, "opponent":candidate, "blend":blend})
        for r in day.itertuples(index=False, name=None):
            _, year, _, home, away, hs, a_score, neutral = r
            model.update(home, away, hs, a_score, bool(neutral))
            elo.update(home, away, hs, a_score, neutral=bool(neutral), season=int(year))
    return rows


def paired_ci(rows, model, metric):
    blocks = {}
    for r in rows:
        n, delta = blocks.get(r["block"], (0, 0.))
        d = abs(r[model][metric]-r[metric])-abs(r["elo"][metric]-r[metric])
        blocks[r["block"]] = n+1, delta+d
    if len(blocks) < 10:
        return None
    b = np.array(list(blocks.values()))
    idx = np.random.default_rng(42).integers(0, len(b), size=(2000, len(b)))
    sums = b[idx].sum(axis=1)
    return [round(float(v), 4) for v in np.quantile(sums[:,1]/sums[:,0],[.025,.975])]


def summarize(rows):
    result = {"games":len(rows)}
    if not rows:
        return result
    for m in ("elo", "opponent", "blend", "incumbent"):
        if not all(m in row for row in rows):
            continue
        r = {}
        for k in ("margin", "total"):
            errors = np.array([x[m][k]-x[k] for x in rows])
            r[k+"_mae"] = round(float(np.abs(errors).mean()), 4)
            r[k+"_rmse"] = round(float(np.sqrt((errors**2).mean())), 4)
            if m != "elo":
                prior = np.abs([x["elo"][k]-x[k] for x in rows])
                r[k+"_paired_mae_delta"] = round(float((np.abs(errors)-prior).mean()), 4)
                r[k+"_paired_week_ci95"] = paired_ci(rows, m, k)
        decisions = [x for x in rows if x["margin"] != 0]
        r["winner_n"] = len(decisions)
        r["winner_accuracy"] = round(float(np.mean([(x[m]["win"]>=.5)==(x["margin"]>0) for x in decisions])), 4) if decisions else None
        r["brier"] = round(float(np.mean([(x[m]["win"]-(x["margin"]>0))**2 for x in decisions])), 5) if decisions else None
        result[m] = r
    return result


def nfl_frame(raw):
    return pd.DataFrame({"game_id":raw.game_id, "season":raw.season, "date":raw.gameday,
                         "home":raw.home_team, "away":raw.away_team, "hs":raw.home_score,
                         "as":raw.away_score, "neutral":raw.location.map({"Home":False,"Neutral":True})})


def fit_existing_scores(sport, frame, as_of_day):
    """Reuse the already loaded public history in a live standalone scan.
    Require recent score coverage and a minimum of ten games for each matchup
    team; the available season history can be shorter than the historical study."""
    g = clean(frame)
    g = g[g["date"] < pd.Timestamp(as_of_day)]
    if g.empty or (pd.Timestamp(as_of_day)-g["date"].max()).days > 7:
        return None
    model = OpponentScores(sport)
    count = {}
    for day, group in g.groupby("date",sort=True):
        model.advance(day)
        for _,_,_,h,a,hs,a_score,neutral in group.itertuples(index=False,name=None):
            model.update(h,a,hs,a_score,bool(neutral))
            count[h] = count.get(h,0)+1
            count[a] = count.get(a,0)+1
    model.advance(as_of_day)
    return model,count,g["date"].max().date().isoformat()


def existing_score_frame(sport, f, season):
    if sport == "nba":
        return pd.DataFrame({"game_id":f.game_id,"season":f.season_end,"date":f.game_date,
                         "home":f.abbr_home,"away":f.abbr_away,"hs":f.pts_home,
                         "as":f.pts_away,"neutral":f.neutral})
    return pd.DataFrame({"game_id":f.game_id,"season":season,"date":f.game_date,
                         "home":f.home_abbr,"away":f.away_abbr,"hs":f.home_score,"as":f.away_score,"neutral":False})


def live_nfl_totals(raw, dashboard, verified, now):
    """Use the QB research path's already verified event identifiers; reuse its
    score download. Compare the total forecasts on the next frozen slate."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from config import norm_nfl, resolve_season
    et = ZoneInfo("America/New_York")
    g = clean(nfl_frame(raw))
    g = g[g["season"] >= 2014]
    cache, out = {}, {}
    for card in dashboard.get("slate") or []:
        event = str(card.get("event_id"))
        if card.get("sport") != "nfl" or event not in verified or card.get("carried_snapshot"):
            continue
        try:
            start = datetime.fromisoformat(card["start_utc"].replace("Z","+00:00"))
            captured = datetime.fromisoformat(card["snapshot_captured_at"].replace("Z","+00:00"))
            if not captured <= now < start:
                continue
            day = min(captured.astimezone(et).date(), now.astimezone(et).date())
            season = int(resolve_season("nfl", day))
            if day not in cache:
                hist = g[(g["date"] < pd.Timestamp(day)) & (g["season"] <= season)]
                if len(hist) < 128:
                    continue
                model, elo = OpponentScores("nfl"), EloRatingEngine("nfl")
                for date, group in hist.groupby("date",sort=True):
                    model.advance(date)
                    for _,yr,_,h,a,hs,a_score,neutral in group.itertuples(index=False,name=None):
                        model.update(h,a,hs,a_score,bool(neutral))
                        elo.update(h,a,hs,a_score,neutral=bool(neutral),season=int(yr))
                model.advance(day)
                elo.regress_for_new_season(season)
                cache[day] = model, elo
            model, elo = cache[day]
            home,away = [norm_nfl(card[side]["abbr"]) for side in ("home","away")]
            if home not in model.index or away not in model.index:
                continue
            # The exact target schedule is only consulted for venue identity,
            # not its scores or any other target-game statistics.
            from research.standalone_nfl import espn_id
            match = raw[raw["espn"].map(espn_id)==event]
            if len(match)!=1 or match.iloc[0]["location"] not in ("Home","Neutral"):
                continue
            neutral = match.iloc[0]["location"] == "Neutral"
            base=elo.predict(home,away,neutral=neutral)["proj_total"]
            pred=model.predict(home,away,neutral=neutral)["total"]
            out[event]={"version":VERSION,"elo":round(base,4),"opponent":round(pred,4),
                        "blend":round((base+pred)*.5,4)}
        except (KeyError,TypeError,ValueError,AttributeError):
            continue
    return out


def public_results(sport, years):
    # Leverage existing free score loaders. Avoid functions that request odds or
    # advanced data. In particular, NHL only needs the schedule CSV.
    from backtest import historical_data as h
    if sport == "nfl":
        from data.advanced import nflverse_games
        return nfl_frame(nflverse_games())
    if sport == "nba":
        f = h.load_nba_historical(tuple(years), neutral=True)
        return pd.DataFrame({"game_id":f.game_id, "season":f.season_end, "date":f.game_date,
                             "home":f.abbr_home, "away":f.abbr_away, "hs":f.pts_home,
                             "as":f.pts_away, "neutral":f.neutral})
    if sport == "nhl":
        frames = []
        for season in years:
            dest = h.HIST_CACHE_DIR / f"nhl_schedule_{season}.csv"
            h._download_cached(h.SDV_NHL_SCHEDULE.format(season=season), dest, timeout=45)
            f = pd.read_csv(dest)
            if "game_type" in f:
                f = f[f.game_type.astype(str).str.upper().isin(["2","R","REG","REGULAR"])]
            # Reject rows without two final numeric scores at the clean boundary.
            # The requested seasons are completed.
            frames.append(pd.DataFrame({"game_id":f.game_id, "season":season, "date":f.game_date,
                         "home":f.home_team_abbr.map(lambda t:h.norm_team("nhl",t)),
                         "away":f.away_team_abbr.map(lambda t:h.norm_team("nhl",t)),
                         "hs":f.home_score,"as":f.away_score,"neutral":False}))
        return pd.concat(frames, ignore_index=True)
    if sport == "mlb":
        f = h.load_mlb_historical(tuple(years))
        return pd.DataFrame({"game_id":f.game_id,"season":f.season,"date":f.game_date,
                             "home":f.home_abbr,"away":f.away_abbr,"hs":f.home_score,
                             "as":f.away_score,"neutral":False})
    raise ValueError(sport)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--sport", required=True, choices=SETTINGS)
    p.add_argument("--begin", required=True, type=int)
    p.add_argument("--end", required=True, type=int)
    p.add_argument("--csv", type=Path, help="Optional NFL nflverse schedule CSV")
    p.add_argument("--out", required=True, type=Path)
    args = p.parse_args()
    if args.csv and args.sport != "nfl":
        p.error("--csv is only supported for NFL")
    if args.begin > args.end:
        p.error("begin must precede end")
    frame = nfl_frame(pd.read_csv(args.csv, low_memory=False)) if args.csv else public_results(args.sport, range(args.begin-2,args.end+1))
    rows = replay(frame, args.sport, args.begin, args.end)
    if not rows:
        raise RuntimeError("No completed games available")
    report = {"version":VERSION, "sport":args.sport, "period":[args.begin,args.end],
              "method":"prior-day scores only, fixed model specs, equal-weight blend with score-only Elo; not the full production model",
              "settings":list(SETTINGS[args.sport]),"overall":summarize(rows),
              "by_season":{str(s):summarize([r for r in rows if r["season"]==s]) for s in range(args.begin,args.end+1)}}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, allow_nan=False)+"\n")
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
