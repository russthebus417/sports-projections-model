"""First-observed, line-free NBA player forecasts and final box-score grading.

Research state is isolated from the website and sportsbook props. The two
variants use identical prior per-minute rates and different rotation estimates.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

import config
from models import nba_lineup as L
from models.adjustments import injury_miss_prob
from models.nba_replacements import replacement_minutes, regulation_minutes
from research.nba_replacement_study import prior_stat_rates
from standalone import has_quotes, identity, utc, finite, write

VERSION = "nba_player_rates_rotation_v1"
ET = ZoneInfo("America/New_York")
METRICS = ("minutes", "points", "rebounds", "assists")
MAX_HORIZON = timedelta(hours=48)


def season(start):
    d = start.astimezone(ET).date()
    return d.year + (d.month >= 9)


def team_name(s):
    return config.norm_nba({"BRK":"BKN","PHO":"PHX"}.get(str(s).strip().upper(),str(s).strip().upper()))


class BoxScores:
    """Join official league game logs by league game ID and validated team.

    ESPN and league IDs differ; match game date, ordered teams and final score
    only after the public game ledger has confirmed the final result.
    """
    def __init__(self, teams, players):
        self.by_team = defaultdict(list)
        self.fixtures = defaultdict(list)
        p = players.copy()
        p["day"] = p.game_date.astype(str).str[:10]
        p["team"] = p.team_abbreviation.map(team_name)
        p["min"] = pd.to_numeric(p["min"], errors="coerce")
        p = p[p["min"] > 0]
        groups = dict(tuple(p.groupby(["game_id", "team", "day"])))
        t = teams[teams.season_type.astype(str).str.lower().str.contains("regular|playoff", na=False)].copy()
        t["day"] = t.game_date.astype(str).str[:10]
        t["team"] = t.team_abbreviation.map(team_name)
        for (day, gid), pair in t.sort_values(["day","game_id"]).groupby(["day","game_id"], sort=False):
            if len(pair) != 2 or pair.team.nunique() != 2:
                continue
            home = pair[pair.matchup.astype(str).str.contains(r"vs\.", regex=True)]
            away = pair[pair.matchup.astype(str).str.contains("@", regex=False)]
            if len(home) != 1 or len(away) != 1:
                continue
            h, a = home.iloc[0], away.iloc[0]
            if not all(pd.notna(r.pts) and 0 < float(r.pts) < 250 for r in (a,h)):
                continue
            data = {}
            for row in (a,h):
                name = row.team
                box = self._box(groups.get((gid,name,day)), float(row.pts))
                self.by_team[name].append((day, int(gid), box))
                data[name] = box
            self.fixtures[(day,a.team,h.team)].append(
                {"id":int(gid), "away":float(a.pts), "home":float(h.pts), "boxes":data})

    @staticmethod
    def _box(rows, points):
        if rows is None or rows.empty or rows.player_id.isna().any() or rows.player_id.duplicated().any():
            return None
        out = {}
        for r in rows.itertuples():
            try:
                vals = [float(r.min),float(r.pts),float(r.reb),float(r.ast)]
                pid = int(r.player_id)
                if not all(np.isfinite(vals)) or min(vals) < 0 or pd.isna(r.player_name) or not str(r.player_name).strip():
                    return None
            except (TypeError, ValueError):
                return None
            out[pid] = (str(r.player_name), vals)
        mins = {p:v[1][0] for p,v in out.items()}
        total = sum(mins.values())
        # Validate the team point total and plausible team minutes (240 + 25/OT).
        if (len(out) < 5 or not regulation_minutes(mins)
                or abs(total-(240+25*round((total-240)/25))) > 4
                or abs(sum(v[1][1] for v in out.values())-points) > .01):
            return None
        return out

    def history(self, team, before):
        past = [(day,gid,b) for day,gid,b in self.by_team.get(team,[]) if day < before]
        if len(past) < 4 or any(b is None for _,_,b in past[-2:]):
            return None
        if (pd.Timestamp(before)-pd.Timestamp(past[-1][0])).days > 10:
            return None
        hist, stat, names, ids = L.TeamHistory(), defaultdict(list), {}, defaultdict(set)
        for i, (_,_,box) in enumerate(past):
            hist.minutes.append({p:v[1][0] for p,v in (box or {}).items()})
            for p,(name,v) in (box or {}).items():
                stat[p].append((i,v[0],np.asarray(v[1:],dtype=float)))
                names[p] = name
                ids[L.norm_name(name)].add(p)
        return hist, stat, names, ids, past[-1][0]

    def final(self, record, official):
        start = utc(record["start_utc"])
        day = start.astimezone(ET).date().isoformat()
        away,home = record["teams"]
        options = self.fixtures.get((day,away,home),[])
        if len(options) != 1:
            return None
        match = options[0]
        if (not all(match["boxes"].values()) or match["away"] != official["away"]
                or match["home"] != official["home"] or match["home"]==match["away"]):
            return None
        return match


def forecasts(book, card, teams, captured, now):
    # Strict calendar-day cutoff as in the historical replay, even for
    # tomorrow's game. The current feed may include same-day finals.
    before = captured.astimezone(ET).date().isoformat()
    report = card.get("injury_report")
    if not isinstance(report, list):
        return None
    coverage = card.get("nba_official_availability") or {}
    output = {}
    for team in teams:
        h = book.history(team, before)
        if h is None:
            continue
        hist, stats, names, ids, latest = h
        missing, unmatched = {}, 0
        for row in report:
            if not isinstance(row,dict) or team_name(row.get("team")) != team:
                continue
            stamp = utc(row.get("report_timestamp"))
            if stamp and stamp > captured:
                continue
            hit = ids.get(L.norm_name(row.get("player")),set())
            p = injury_miss_prob(row.get("status"))
            if len(hit) != 1:
                unmatched += int(p > 0)
                continue
            pid = next(iter(hit))
            # Conflicts conservatively don't establish a confirmed absence.
            missing[pid] = min(missing.get(pid,1.),p)
        base = L.expected_minutes(hist,missing)
        if not base:
            continue
        repl,evidence = replacement_minutes(hist,missing,base)
        players = {}
        for pid,m in sorted(base.items()):
            # Same eligibility and identical rate model as the historical study.
            rate=prior_stat_rates(stats[pid],len(hist.minutes))
            if m < 5 or rate is None or not np.isfinite(rate).all() or (rate < 0).any():
                continue
            n=repl.get(pid,0.)
            def line(x):
                return {k:round(float(v),4) for k,v in zip(METRICS,[x,*list(x*rate)])}
            players[str(pid)] = {"name":names[pid],"incumbent":line(m),"replacement":line(n),
                                 "reported_miss_probability":missing.get(pid)}
        if not players:
            continue
        official = next((v for k,v in coverage.items() if team_name(k)==team),None)
        output[team] = {"report_status":"submitted" if official=="submitted" else "unverified",
                        "unmatched_absent_or_uncertain":unmatched,"last_box_date":latest,
                        "analogs":evidence,"players":players}
    if set(output) != set(teams):
        return None
    return {"recorded_at":now.isoformat(),"injury_snapshot_at":captured.isoformat(),
            "version":VERSION,"teams":output}


def eligible(card, game, now):
    ident=identity(card)
    if not ident or ident[0].split(":")[0]!="nba" or not game:
        return None
    key,start,team_ids=ident
    snap=utc(card.get("snapshot_captured_at"))
    if (not snap or not snap <= now < start or start-now>MAX_HORIZON
            or now-snap>timedelta(hours=3) or card.get("carried_snapshot") or card.get("result")
            or has_quotes(card) or any(word in str(card.get("status","")).upper()
              for word in ("FINAL","IN_PROGRESS","CANCEL","POSTPON","SUSPEND","COMPLETED"))
            or utc(game.get("start_utc"))!=start or tuple(game.get("teams",[]))!=team_ids
            or game.get("result")):
        return None
    return key,start,tuple(map(team_name,team_ids)),snap


def wanted_seasons(dashboard, state, game_ledger, now):
    required=set()
    games=game_ledger.get("games",{})
    for card in dashboard.get("slate",[]):
        ident=identity(card)
        valid=eligible(card,games.get(ident[0]),now) if ident else None
        if valid:
            required.add(season(valid[1]))
    for key,r in state.get("games",{}).items():
        start=utc(r.get("start_utc"))
        if not r.get("final") and start and start<=now and (games.get(key) or {}).get("result"):
            # Grade older records too when the final has arrived, even across seasons.
            required.add(season(start))
    return required


def update(dashboard, state, game_ledger, books, now):
    if (dashboard.get("meta") or {}).get("automation",{}).get("mode")!="standalone":
        raise ValueError("Refusing non-standalone dashboard")
    if state.get("schema",1)!=1 or not isinstance(state.get("games",{}),dict):
        raise ValueError("Unsupported NBA player ledger")
    state["schema"]=1
    records=state.setdefault("games",{})
    games=game_ledger.get("games",{})
    skipped=Counter()
    for card in dashboard.get("slate",[]):
        ident=identity(card)
        valid=eligible(card,games.get(ident[0]),now) if ident else None
        if not valid:
            continue
        key,start,teams,snap=valid
        book=books.get(season(start))
        if book is None:
            skipped["box_feed_unavailable"]+=1
            continue
        old=records.get(key)
        if old:
            # Immutable first prediction; an entirely new eligible fixture
            # with reused ESPN ID cannot overwrite it.
            if (utc(old["start_utc"])!=start or tuple(old["teams"])!=teams or old.get("final")
                    or old["first"]["version"]!=VERSION
                    or utc((old.get("latest") or old["first"])["injury_snapshot_at"])>=snap):
                continue
        observation=forecasts(book,card,teams,snap,now)
        if observation is None:
            skipped["insufficient_history_or_report"]+=1
            continue
        if old:
            old["latest"]=observation
        else:
            records[key]={"start_utc":start.isoformat(),"teams":list(teams),"first":observation}
    for key,r in records.items():
        start=utc(r["start_utc"])
        g=games.get(key) or {}
        official=g.get("result")
        if (r.get("final") or not official or now<start or utc(g.get("start_utc"))!=start
                or tuple(map(team_name,g.get("teams",[])))!=tuple(r["teams"])
                or not all(finite(official.get(k)) and official[k]>=0 for k in ("home","away"))):
            continue
        book=books.get(season(start))
        match=book.final(r,official) if book else None
        if match is None:
            skipped["awaiting_complete_matching_final_box"]+=1
            continue
        actual={}
        for t in r["teams"]:
            observed=match["boxes"][t]
            normalized=regulation_minutes({p:v[1][0] for p,v in observed.items()})
            # Missing player means zero only after validated complete team box.
            pids=set(r["first"]["teams"][t]["players"])
            pids.update((r.get("latest") or r["first"])["teams"][t]["players"])
            actual[t]={}
            for pid in sorted(pids):
                v=observed.get(int(pid))
                vals=[normalized.get(int(pid),0.),*(v[1][1:] if v else [0.,0.,0.])]
                actual[t][pid]={k:round(float(x),4) for k,x in zip(METRICS,vals)}
        r["final"]={"league_game_id":match["id"],"graded_at":now.isoformat(),
                    "scores":official,"players":actual}
    state["updated_at"]=now.isoformat()
    state["last_run_skipped"]=dict(skipped)
    return state


def score(rows):
    result={"player_games":len(rows)}
    for metric in METRICS:
        result[metric]={}
        for variant in ("incumbent","replacement"):
            e=[p[variant][metric]-a[metric] for p,a in rows]
            result[metric][variant]={"mae":round(float(np.mean(np.abs(e))),4) if e else None,
                "rmse":round(float(np.sqrt(np.mean(np.square(e)))),4) if e else None}
        if rows:
            result[metric]["mae_delta"]=round(result[metric]["replacement"]["mae"]-result[metric]["incumbent"]["mae"],4)
    return result


def summarize(state):
    groups=defaultdict(lambda:defaultdict(list))
    recorded=Counter()
    for r in state["games"].values():
        for when in ("first","latest"):
            obs=r.get(when)
            if not obs:
                continue
            version=obs["version"]+":"+when
            recorded[(version,"games")]+=1
            recorded[(version,"player_games")]+=sum(len(v["players"]) for v in obs["teams"].values())
            actual=(r.get("final") or {}).get("players")
            if not actual:
                continue
            recorded[(version,"graded_games")]+=1
            for t,info in obs["teams"].items():
                for pid,p in info["players"].items():
                    row=(p,actual[t][pid])
                    groups[version]["all"].append(row)
                    groups[version][info["report_status"]].append(row)
                    if info["analogs"]["weight"]>0:
                        groups[version]["replacement_activated"].append(row)
    out={}
    for version,_ in recorded:
        if version in out:
            continue
        vals={k:recorded[(version,k)] for k in ("games","graded_games","player_games")}
        vals["pending_games"]=vals["games"]-vals["graded_games"]
        vals["results"]={k:score(groups[version][k]) for k in ("all","submitted","unverified","replacement_activated")}
        out[version]=vals
    return {"schema":1,"updated_at":state["updated_at"],"last_run_skipped":state.get("last_run_skipped",{}),
            "versions":out,"method":"No sportsbook inputs; frozen pregame expected minutes x prior per-minute box-score rates; minutes normalized to regulation, actual stats include OT; DNPs count zero only against a validated final; research, not betting returns."}


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--dashboard",required=True,type=Path)
    p.add_argument("--game-ledger",required=True,type=Path)
    p.add_argument("--ledger",required=True,type=Path)
    p.add_argument("--summary",required=True,type=Path)
    a=p.parse_args()
    dashboard=json.loads(a.dashboard.read_text())
    games=json.loads(a.game_ledger.read_text())
    state=json.loads(a.ledger.read_text()) if a.ledger.exists() else {}
    if not config.standalone_predictions() or (dashboard.get("meta") or {}).get("automation",{}).get("mode")!="standalone":
        raise ValueError("NBA player runner requires standalone mode")
    from data.advanced import nba_season_logs
    books={}
    for sy in sorted(wanted_seasons(dashboard,state,games,datetime.now(timezone.utc))):
        try:
            books[sy]=BoxScores(*nba_season_logs(sy))
        except Exception as e:
            print(f"WARNING: NBA {sy} player logs unavailable: {type(e).__name__}: {e}",flush=True)
    state=update(dashboard,state,games,books,datetime.now(timezone.utc))
    summary=summarize(state)
    write(a.ledger,state)
    write(a.summary,summary)
    print("Independent NBA player research: "+json.dumps({k:{x:v[x] for x in ("games","graded_games","player_games","pending_games")} for k,v in summary["versions"].items()}),flush=True)


if __name__=="__main__":
    main()
