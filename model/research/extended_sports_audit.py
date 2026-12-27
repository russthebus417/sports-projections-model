"""Leakage-resistant research challengers; never writes live weights or published picks."""
from __future__ import annotations

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date
import io
import json
import math
from pathlib import Path
import re
import time

import numpy as np
import pandas as pd
import requests

FOOTBALL_URL = "https://www.football-data.co.uk/mmz4281/{season}/{league}.csv"
UFC_URL = "https://raw.githubusercontent.com/Greco1899/scrape_ufc_stats/main/{name}.csv"
LEAGUE_CODES = {"E0": "EPL", "SP1": "La Liga", "I1": "Serie A", "D1": "Bundesliga", "F1": "Ligue 1"}


def download(url):
    for attempt in range(3):
        try:
            r = requests.get(url, timeout=(15, 90), headers={"User-Agent": "Russdex-model-research/1.0"})
            r.raise_for_status()
            return r.content
        except requests.RequestException:
            if attempt == 2:
                raise
            time.sleep(1 + attempt)


def sigmoid(x):
    return 1 / (1 + math.exp(-max(-20, min(20, x))))


def probability_metrics(rows, keys):
    """Same paired games for every model in keys, never compare mismatched samples."""
    paired = [r for r in rows if all(r.get(k) is not None for k in keys)]
    out = {"n": len(paired)}
    for k in keys:
        if not paired:
            continue
        p = np.array([r[k] for r in paired], dtype=float)
        y = np.array([r["actual"] for r in paired], dtype=int)
        truth = np.eye(p.shape[1])[y]
        out[k] = {"brier": round(float(np.mean(np.sum((p - truth) ** 2, axis=1))), 6),
                  "log_loss": round(float(-np.log(np.clip(p[np.arange(len(y)), y], 1e-8, 1)).mean()), 6),
                  "accuracy": round(float((p.argmax(axis=1) == y).mean()), 6)}
    return out


def market_1x2(row, prefixes):
    for prefix in prefixes:
        try:
            dec = np.array([float(row[prefix + c]) for c in "HDA"])
            if np.isfinite(dec).all() and (dec > 1).all():
                p = 1 / dec
                return (p / p.sum()).tolist()
        except (KeyError, TypeError, ValueError):
            pass
    return None

def close_1x2(row):
    return market_1x2(row, ("AvgC", "B365C", "PSC"))

def early_1x2(row):
    return market_1x2(row, ("Avg", "B365", "PS"))

def blend_prob(market, model, weight):
    return [(1-weight)*m+weight*p for m,p in zip(market,model)] if market is not None else None


@dataclass
class Club:
    gp: int = 0
    gf: int = 0
    ga: int = 0
    points: int = 0
    attack: float = 0.0
    defense: float = 0.0
    last: object = None

    def profile(self, name):
        return {"name": name, "short_name": name, "abbr": name, "gp": self.gp,
                "gf": self.gf, "ga": self.ga, "points": self.points}

    def reset_season(self):
        self.gp = self.gf = self.ga = self.points = 0
        self.attack *= .75
        self.defense *= .75
        self.last = None


def soccer_replay(frames, league, through, use_xg=False):
    from soccer import project_match, score_matrix
    clubs = defaultdict(Club)
    rows = []
    for season, frame in sorted(frames.items()):
        for t in clubs.values():
            t.reset_season()
        df = frame.copy()
        df["day"] = pd.to_datetime(df["Date"], dayfirst=True, errors="coerce", format="mixed").dt.date
        df = df.dropna(subset=["day", "FTHG", "FTAG", "HomeTeam", "AwayTeam"])
        df = df[df.day <= through].drop_duplicates(["day", "HomeTeam", "AwayTeam"])
        for day, group in df.groupby("day", sort=True):
            changes = []
            for r in group.to_dict("records"):
                hn, an = r["HomeTeam"], r["AwayTeam"]
                h, a = clubs[hn], clubs[an]
                hg, ag = int(r["FTHG"]), int(r["FTAG"])
                base = project_match(a.profile(an), h.profile(hn), league)
                # Ratings are updated only by opponent-adjusted scoring residuals.
                rest = 0.
                if h.last and a.last:
                    rest = .018 * max(-4, min(4, min(10, (day-h.last).days) - min(10, (day-a.last).days)))
                lh = float(np.clip(league["home_xg"] * math.exp(h.attack + a.defense + rest), .35, 3.8))
                la = float(np.clip(league["away_xg"] * math.exp(a.attack + h.defense - rest), .25, 3.4))
                grid = np.array(score_matrix(lh, la))
                p = [float(np.tril(grid, -1).sum()), float(np.trace(grid)), float(np.triu(grid, 1).sum())]
                if h.gp >= 4 and a.gp >= 4:
                    rows.append({"season": season, "actual": 0 if hg > ag else 2 if ag > hg else 1,
                                 "baseline": [base["home_win_prob"], base["draw_prob"], base["away_win_prob"]],
                                 "challenger": p, "closing": close_1x2(r)})
                # xG is an observation of this completed game, never its own predictor.
                xh, xa = r.get("xg1"), r.get("xg2")
                xg_valid = pd.notna(xh) and pd.notna(xa) and 0 <= xh <= 15 and 0 <= xa <= 15
                changes.append((h, a, hg, ag, lh, la, float(xh) if use_xg and xg_valid else hg,
                                float(xa) if use_xg and xg_valid else ag))
                if h.gp >= 4 and a.gp >= 4:
                    rows[-1]["key"] = (str(day), hn, an)
                    early = early_1x2(r)
                    rows[-1]["early"] = early
                    for weight in (.05,.15):
                        rows[-1][f"early_plus_{int(weight*100)}pct"] = blend_prob(early,p,weight)
                    spi = [r.get("prob1"), r.get("probtie"), r.get("prob2")]
                    rows[-1]["spi"] = spi if all(v is not None and pd.notna(v) and 0 <= v <= 1 for v in spi) and abs(sum(spi)-1) < .002 else None
            for h, a, hg, ag, lh, la, obs_h, obs_a in changes:
                for t, gf, ga in ((h, hg, ag), (a, ag, hg)):
                    t.gp += 1; t.gf += gf; t.ga += ga
                    t.points += 3 if gf > ga else int(gf == ga)
                    t.last = day
                # Bounded stochastic updates, exponentially favor recent results.
                eh = .035 * float(np.clip(obs_h-lh, -3, 3))
                ea = .035 * float(np.clip(obs_a-la, -3, 3))
                h.attack = float(np.clip(.99*h.attack+eh, -.8, .8))
                a.defense = float(np.clip(.99*a.defense+eh, -.8, .8))
                a.attack = float(np.clip(.99*a.attack+ea, -.8, .8))
                h.defense = float(np.clip(.99*h.defense+ea, -.8, .8))
    return rows


def soccer_audit(through):
    from soccer import LEAGUES
    end = through.year if through.month >= 7 else through.year - 1
    # First season warms ratings, last completed season and current season separately.
    seasons = range(end-4, end+1)
    rows = []
    leagues = {}
    failures = []
    for code, label in LEAGUE_CODES.items():
        frames = {}
        def load_season(year):
            token = f"{year%100:02d}{(year+1)%100:02d}"
            try:
                return year, pd.read_csv(io.BytesIO(download(FOOTBALL_URL.format(season=token, league=code)))), None
            except Exception as exc:
                return year, None, f"{code}/{token}: {type(exc).__name__}"
        with ThreadPoolExecutor(max_workers=5) as pool:
            for year, frame, err in pool.map(load_season, seasons):
                if err: failures.append(err)
                else: frames[year] = frame
        if not frames:
            continue
        league = next(l for l in LEAGUES if l["code"] == label)
        replay = [r for r in soccer_replay(frames, league, through) if r["season"] > end-4]
        rows.extend(replay)
        leagues[label] = probability_metrics(replay, ["baseline", "challenger", "closing"])
    if not rows: raise ValueError("No historical soccer matches passed validation")
    return {"scope": "Five European domestic leagues; goals-based, not real xG; no cups, MLS or player injuries. Closing 1X2 benchmarks and early archived (not verified executable) odds blends where available.",
            "sources": [FOOTBALL_URL], "coverage_errors": failures, "by_league_paired_closing": leagues,
            "by_season": {str(y): {"all": probability_metrics([r for r in rows if r["season"] == y], ["baseline", "challenger"]),
                                  "paired_closing": probability_metrics([r for r in rows if r["season"] == y], ["baseline", "challenger", "closing"]),
                                  "early_market_blends": probability_metrics([r for r in rows if r["season"] == y],
                                      ["early","early_plus_5pct","early_plus_15pct","closing"])}
                          for y in range(end-3, end+1)}}


def clock(s):
    m = re.fullmatch(r"(\d+):(\d\d)", str(s).strip())
    return int(m[1])+int(m[2])/60 if m and int(m[2]) < 60 else None


def pair(s):
    m = re.fullmatch(r"\s*(\d+)\s+of\s+(\d+)\s*", str(s))
    return (int(m[1]), int(m[2])) if m and int(m[1]) <= int(m[2]) else None


def norm(s):
    return " ".join(str(s).casefold().split())


@dataclass
class Fighter:
    elo: float = 1500.
    wins: int = 0
    losses: int = 0
    last: object = None
    minutes: float = 0.
    landed: float = 0.
    absorbed: float = 0.
    opp_attempt: float = 0.
    opp_td_attempt: float = 0.
    opp_td_landed: float = 0.

    def defense(self):
        # Shrink to stable neutral anchors until enough minutes/attempts exist.
        absorb = (self.absorbed + 60*3.6)/(self.minutes+60)
        strike_def = 1-(self.absorbed + 80*.44)/(self.opp_attempt+80)
        td_def = 1-(self.opp_td_landed + 20*.35)/(self.opp_td_attempt+20)
        return -.13*(absorb-3.6) + .55*(strike_def-.56) + .30*(td_def-.65)

    def layoff(self, day):
        return -.035*min(12, max(0, (day-self.last).days/30.44-6)) if self.last else 0.

    def record_rating(self):
        return 3.2*((self.wins+2.5)/(self.wins+self.losses+5)-.65)


def fight_key(r):
    # The stats archive lacks URL; normalized event+bout is common to both files.
    return norm(r["EVENT"]), norm(r["BOUT"])

def ufc_replay(events, results, stats, through, return_state=False):
    # Join on event and bout, never on a fighter's future career aggregate.
    dates = {norm(r["EVENT"]): pd.to_datetime(r["DATE"], errors="coerce").date()
             for r in events.to_dict("records") if pd.notna(pd.to_datetime(r["DATE"], errors="coerce"))}
    stat_map = defaultdict(dict)
    for r in stats.to_dict("records"):
        key = (fight_key(r), str(r["ROUND"]))
        name = norm(r["FIGHTER"])
        ss, td = pair(r.get("SIG.STR.", r.get("SIG. STR."))), pair(r["TD"])
        if ss and td:
            stat_map[key][name] = (ss, td)
    byday = defaultdict(list)
    for r in results.drop_duplicates("URL").to_dict("records"):
        day = dates.get(norm(r["EVENT"]))
        names = [norm(n) for n in str(r["BOUT"]).split(" vs. ")]
        outcome = str(r["OUTCOME"]).strip().upper().replace(" ", "")
        if day and day <= through and len(names)==2 and names[0]!=names[1] and outcome in ("W/L","L/W"):
            byday[day].append((r, names, int(outcome=="L/W")))
    fighters = defaultdict(Fighter)
    rows = []
    for day, bouts in sorted(byday.items()):
        changes = []
        for r, names, winner in bouts:
            a, b = (fighters[n] for n in names)
            p = sigmoid((a.elo-b.elo)*math.log(10)/400)
            record = sigmoid(a.record_rating()-b.record_rating())
            full = sigmoid(math.log(max(1e-6,p)/max(1e-6,1-p)) + a.defense()-b.defense() + a.layoff(day)-b.layoff(day))
            if min(a.wins+a.losses,b.wins+b.losses)>=2:
                record_logit = a.record_rating()-b.record_rating()
                defense_rest = a.defense()-b.defense() + a.layoff(day)-b.layoff(day)
                record_def = sigmoid(record_logit + defense_rest)
                blend = sigmoid(.75*record_logit + .25*math.log(max(1e-6,p)/max(1e-6,1-p)) + defense_rest)
                rows.append({"year": day.year, "day":str(day), "fighters": names, "actual": winner, "record_proxy": [record,1-record],
                             "record_defense": [record_def,1-record_def], "record_elo_defense": [blend,1-blend],
                             "elo": [p,1-p], "challenger": [full,1-full],
                             "defense_ready": min(a.minutes,b.minutes)>=15})
            changes.append((r, names, winner, p))
        for r, names, winner, p in changes:
            a,b = (fighters[n] for n in names)
            delta = 24*((winner==0)-p)
            a.elo += delta; b.elo -= delta
            for i, f in enumerate((a,b)):
                f.wins += int(i==winner); f.losses += int(i!=winner); f.last = day
            try:
                rounds = int(r["ROUND"]); final = clock(r["TIME"])
            except (ValueError, TypeError):
                continue
            if final is None or not 0 < final <= 5 or not 1 <= rounds <= 5:
                continue
            # Only paired round rows count. Missing statistics never become zeroes.
            for n in range(1, rounds+1):
                pair_rows = stat_map.get((fight_key(r), f"Round {n}"), {})
                if not all(name in pair_rows for name in names):
                    pair_rows = stat_map.get((fight_key(r), str(n)), {})
                if not all(name in pair_rows for name in names):
                    continue
                for i, f in enumerate((a,b)):
                    own, opp = pair_rows[names[i]], pair_rows[names[1-i]]
                    f.minutes += final if n==rounds else 5
                    f.landed += own[0][0]; f.absorbed += opp[0][0]; f.opp_attempt += opp[0][1]
                    f.opp_td_landed += opp[1][0]; f.opp_td_attempt += opp[1][1]
    return (rows, dict(fighters)) if return_state else rows


def ufc_audit(through):
    files = [pd.read_csv(io.BytesIO(download(UFC_URL.format(name=n)))) for n in
             ("ufc_event_details","ufc_fight_results","ufc_fight_stats")]
    rows = ufc_replay(*files, through)
    if not rows or not any(r["defense_ready"] for r in rows):
        raise ValueError("UFC historical outcome/defense join produced no usable history")
    return {"scope": "UFC bouts with decided winners; UFC-only records are a proxy, not full production replay. No independently verified historical closing odds or physical profiles.",
            "source": UFC_URL, "market_comparison": "unavailable", "latest_graded_bout":max(r["day"] for r in rows),
            "by_year": {str(y): {"all": probability_metrics([r for r in rows if r["year"]==y], ["record_proxy","elo","challenger","record_defense","record_elo_defense"]),
                                "paired_defense_history": probability_metrics([r for r in rows if r["year"]==y and r["defense_ready"]], ["record_proxy","elo","challenger","record_defense","record_elo_defense"])}
                        for y in sorted({r["year"] for r in rows if r["year"]>=2018})}}


SPI_URL = "https://raw.githubusercontent.com/Nick-Climaco/Rdataset/main/spi_matches.csv"
SPI_LEAGUES = {"Barclays Premier League": "EPL", "Spanish Primera Division": "La Liga",
               "Italy Serie A": "Serie A", "German Bundesliga": "Bundesliga", "French Ligue 1": "Ligue 1"}

def xg_audit(through):
    from soccer import LEAGUES
    raw = pd.read_csv(io.BytesIO(download(SPI_URL)))
    raw = raw.dropna(subset=["score1", "score2", "xg1", "xg2"])
    raw["date"] = pd.to_datetime(raw["date"], format="%Y-%m-%d", errors="coerce").dt.strftime("%d/%m/%Y")
    reports = {}; all_rows = []
    for spi_name, code in SPI_LEAGUES.items():
        df = raw[raw.league == spi_name].rename(columns={"date":"Date", "team1":"HomeTeam",
                         "team2":"AwayTeam", "score1":"FTHG", "score2":"FTAG"})
        if df.empty:
            continue
        league = next(l for l in LEAGUES if l["code"]==code)
        frames = dict(tuple(df.groupby("season")))
        goal = soccer_replay(frames, league, through)
        xg = soccer_replay(frames, league, through, use_xg=True)
        lookup = {r["key"]: r for r in xg}
        rows = [{**r, "xg_challenger": lookup[r["key"]]["challenger"]} for r in goal
                if r["key"] in lookup and r["season"] > min(frames)]
        all_rows.extend(rows)
        reports[code] = probability_metrics(rows, ["baseline","challenger","xg_challenger","spi"])
    if not all_rows: raise ValueError("No usable historical xG fixtures")
    return {"scope": "Historical shot-based xG from FiveThirtyEight mirror (2016–2022 archive), not a current feed. Complete-xG matches only; compares actual-goals opponent adjustment with xG update and archived SPI forecasts; no closing-line comparison.",
            "source": SPI_URL, "by_league": reports,
            "by_season": {str(y): probability_metrics([r for r in all_rows if r["season"]==y], ["baseline","challenger","xg_challenger","spi"])
                          for y in sorted({r["season"] for r in all_rows})}}

CFB_PBP = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/espn_cfb_pbp/play_by_play_{season}.parquet"
CFB_COLS = ["game_id","game_play_number","pos_team_id","def_pos_team_id","rush","pass","EPA",
            "wp_before","yds_rushed","yds_receiving","kneel_down","cleaned_text","period"]

def idstr(x):
    return str(x).removesuffix(".0")

def cfb_box(plays):
    """Aggregate genuine offensive EPA, explosive rate and regulation pace per team/game."""
    d = plays.drop_duplicates(["game_id","game_play_number"]).copy()
    truth = lambda col: d[col].astype(str).str.lower().isin(["true","1","1.0"])
    rush, passing = truth("rush"), truth("pass")
    valid = (rush | passing) & ~truth("kneel_down") & ~d.cleaned_text.fillna("").str.contains(r"\bspik(?:e|ed|es|ing)\b",case=False,regex=True) & (d.period <= 4)
    d["epa"] = pd.to_numeric(d.EPA, errors="coerce")
    d["explosive"] = ((rush & (d.yds_rushed>=10)) | (passing & (d.yds_receiving>=20))).astype(float)
    d = d[valid].dropna(subset=["game_id","pos_team_id","def_pos_team_id"])
    d["gid"] = d.game_id.map(idstr); d["team"] = d.pos_team_id.map(idstr)
    # Full regulation pace; efficiency/explosiveness exclude extreme game states.
    pace = d.groupby(["gid","team"]).size().rename("pace")
    comp = d[d.wp_before.between(.10,.90) & d.epa.notna()]
    quality = comp.groupby(["gid","team"]).agg(epa=("epa","mean"), explosive=("explosive","mean"), snaps=("epa","size"))
    out = quality.join(pace).reset_index()
    return out[out.snaps>=15]


def cfb_features(games, box):
    """Prior-game opponent-adjusted history, per-season shrinkage, same-day freeze."""
    from research.college_tournament import History
    hist = History()
    lookup = {(r["gid"],r["team"]): r for r in box.to_dict("records")}
    rows = []
    for season, sg in games.groupby("season",sort=True):
        hist.season()
        for day,dg in sg.groupby("day",sort=True):
            pending=[]; played=set()
            for r in dg.itertuples(index=False):
                h,a,gid = idstr(r.h),idstr(r.a),idstr(r.gid)
                # Existing tournament feature prefixes: EPA/explosiveness in efficiency, pace in pace.
                rows.append({"gid":gid,**hist.features(h,a,day,r.neutral,["epa","explosive","pace"]),
                             "epa_history":min(hist.count[(h,"off","epa")],hist.count[(a,"off","epa")])})
                hb,ab = lookup.get((gid,h)),lookup.get((gid,a))
                if hb and ab:
                    for x,y,b in ((h,a,hb),(a,h,ab)):
                        pending += list(hist.update(x,y,{k:b[k] for k in ("epa","explosive","pace")},day))
                played.update((h,a))
            for key,value in pending:
                hist.add(key,value)
            for team in played:
                hist.last[team] = pd.Timestamp(day)
    return pd.DataFrame(rows)


def cfb_audit(through):
    from models import college_rating as C
    from research.college_tournament import league_tournament, attach_market
    years=range(2022, min(2026,through.year)+1)
    games=[]; boxes=[]; coverage={}
    for y in years:
        print("CFB loading", y, flush=True)
        g=C.tidy("ncaaf",pd.read_csv(C.FILES["ncaaf"].format(season=y),low_memory=False))
        g=g[g.day<=through.isoformat()]
        # Process a single season at a time, reading only the actual feature columns.
        b=cfb_box(pd.read_parquet(CFB_PBP.format(season=y),columns=CFB_COLS))
        b=b[b.gid.isin(g.gid)]
        games.append(g); boxes.append(b)
        paired=b.groupby("gid").team.nunique()
        coverage[str(y)]={"schedule_games":len(g),"two_team_pbp_games":int((paired==2).sum()),
                          "competitive_snaps":int(b.snaps.sum())}
    g=pd.concat(games,ignore_index=True)
    b=pd.concat(boxes,ignore_index=True)
    f=cfb_features(g,b)
    w,_=C.walk("ncaaf",g)
    d=w.merge(f,on="gid",validate="one_to_one")
    d=d[d.own & (d.epa_history>=2)].copy()
    d["margin"]=d.hs-d.as_; d["total"]=d.hs+d.as_
    result={"scope":"Research only, score-only baseline (not full live injury model); EPA-derived historical challenger uses 10–90% win-probability snaps, regulation pace, explosive rush >=10 / pass >=20 yards, and opponent-adjusted prior-game history. Upstream EPA model may have been fit retrospectively, so not prospective evidence.",
            "coverage":coverage,"source":CFB_PBP,"eligible_games":len(d),
            "split":{"train_through":2024,"validation":2025,"holdout":2026}}
    try:
        d,n=attach_market("ncaaf",d); result["market_matches"]=n
    except Exception as exc:
        result["market_error"]=str(exc)
    for target,base,opening in (("margin","pm","om"),("total","pt","ot")):
        result[target]=league_tournament(d,target,base,[opening] if opening in d else [])
    return result


AUDITS = {"soccer":soccer_audit, "soccer_xg":xg_audit, "ufc":ufc_audit, "ncaaf":cfb_audit}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sport",choices=AUDITS,required=True)
    parser.add_argument("--through",type=date.fromisoformat,default=date.today())
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    result={"sport":args.sport,"through":str(args.through),"research_only":True,
            "live_weight_changed":False, **AUDITS[args.sport](args.through)}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,indent=2,allow_nan=False,default=str)+"\n")
    print(json.dumps(result,indent=2,allow_nan=False,default=str))

if __name__=="__main__":
    main()
