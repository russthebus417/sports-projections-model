"""Score the runtime-odds-free research run, even when no bookmaker exists.

Never grade a price, create plays, or backfill a forecast. The independent test
runs in a separate database and state branch; only fresh pregame forecasts
are frozen, and only exact matching official final results settle them.
"""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path

SPORTS = ("nfl", "nba", "nhl", "mlb", "ncaaf", "ncaab", "soccer", "ufc")
VERSION = 1


def finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def prob(v):
    return finite(v) and 0 <= v <= 1


def utc(v):
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d.astimezone(timezone.utc) if d.tzinfo else None
    except (TypeError, ValueError):
        return None


def identity(g):
    sport, event, start = g.get("sport"), g.get("event_id"), utc(g.get("start_utc"))
    teams = tuple((g.get(s) or {}).get("abbr") for s in ("away", "home"))
    if sport not in SPORTS or event is None or not start or not all(teams):
        return None
    return (f"{sport}:{event}", start, teams)


def has_quotes(g):
    # A contaminated card must never enter this ledger, even if the
    # standalone flag was accidentally set on a normal production export.
    for m in g.get("markets") or []:
        c = m.get("consensus") or {}
        if m.get("books") or m.get("market_informed") or any(c.get(k) is not None for k in ("line", "fair_prob_a", "fair_prob_b", "fair_value", "draw_prob", "fair_prob_draw")):
            return True
    return bool(g.get("past_lines") or g.get("alerts") or g.get("suspects") or
                any(v is not None for v in (g.get("movement") or {}).values()))


def forecast(g):
    p, sport = g.get("proj") or {}, g.get("sport")
    total, margin, win = p.get("total"), p.get("margin_home"), p.get("home_win_prob")
    if not (finite(total) and total >= 0 and prob(win)):
        return None
    if sport != "ufc" and (not finite(margin) or abs(margin) > total):
        return None
    if sport == "soccer":
        draw, away = p.get("draw_prob"), p.get("away_win_prob")
        if not all(map(prob, (win, draw, away))) or abs(win + draw + away - 1) > .003:
            return None
        return {"margin": margin, "total": total, "outcome": [win, draw, away]}
    return {"margin": margin if sport != "ufc" else None, "total": total, "outcome": win}


def update(dashboard, ledger, now, nfl_candidates=None, nfl_totals=None):
    if (dashboard.get("meta") or {}).get("automation", {}).get("mode") != "standalone":
        raise ValueError("Refusing a dashboard that was not created in standalone mode")
    if ledger.get("version", VERSION) != VERSION or not isinstance(ledger.get("games", {}), dict):
        raise ValueError("Unsupported standalone ledger")
    ledger["version"] = VERSION
    games = ledger.setdefault("games", {})
    for g in dashboard.get("slate") or []:
        ident = identity(g)
        captured = utc(g.get("snapshot_captured_at"))
        if not ident or not captured:
            continue
        key, start, teams = ident
        status = str(g.get("status", "")).upper()
        if (not captured <= now < start or g.get("result") or g.get("carried_snapshot")
                or any(w in status for w in ("FINAL", "IN_PROGRESS", "CANCEL", "POSTPON", "SUSPEND", "COMPLETED"))
                or has_quotes(g)):
            continue
        p = forecast(g)
        if p is None:
            continue
        record = {"sport": g["sport"], "teams": list(teams),
                               "start_utc": start.isoformat(), "captured_at": captured.isoformat(),
                               "model_version": g.get("model_version") or "unrecorded", "forecast": p,
                               "quality_reasons": [str(x) for x in (g.get("data_quality_reasons") or [])],
                               "availability": (g.get("availability_coverage") or {}).get("status"),
                               "injury_report_present": g.get("injury_report") is not None}
        # Do not add a newly calculated candidate to an already frozen record.
        # Both predictions are first-observed pregame outputs from the same run.
        if g["sport"] == "nfl":
            candidate = (nfl_candidates or {}).get(str(g["event_id"]))
            if candidate and (all(finite(candidate.get(k)) for k in ("score_only_margin", "qb_margin"))
                              and all(prob(candidate.get(k)) for k in ("score_only_win", "qb_win"))
                              and isinstance(candidate.get("version"), str)):
                record["outcome_only_nfl"] = {**candidate, "captured_at": now.isoformat()}
            total_candidate = (nfl_totals or {}).get(str(g["event_id"]))
            if (total_candidate and isinstance(total_candidate.get("version"), str)
                    and all(finite(total_candidate.get(k)) and total_candidate[k] >= 0
                            for k in ("elo", "opponent", "blend"))):
                record["outcome_only_nfl_totals"] = {**total_candidate, "captured_at": now.isoformat()}
        alternative = g.get("opponent_score_research")
        if (g["sport"] in ("nba","nhl","mlb") and isinstance(alternative,dict)
                and isinstance(alternative.get("version"),str)
                and all(isinstance(alternative.get(k),dict) and finite(alternative[k].get("margin"))
                        and finite(alternative[k].get("total")) and alternative[k]["total"] >= 0
                        and prob(alternative[k].get("win")) for k in ("elo","opponent","blend"))):
            record["opponent_score_research"] = alternative
        first = games.setdefault(key, record)
        # Preserve the opening forecast. Only replace the separate late sample
        # with a newer pregame observation for the same fixture and model.
        previous = first.get("latest") or first
        if (utc(first["start_utc"]) == start and first["teams"] == list(teams)
                and first["model_version"] == record["model_version"]
                and not first.get("result") and utc(previous["captured_at"]) < captured):
            first["latest"] = {k: record[k] for k in ("captured_at", "forecast", "availability",
                                                      "injury_report_present", "quality_reasons")}
    for g in (dashboard.get("slate") or []) + (dashboard.get("recent") or []):
        ident = identity(g)
        if not ident:
            continue
        key, start, teams = ident
        r = games.get(key)
        if not r or utc(r["start_utc"]) != start or tuple(r["teams"]) != teams or now < start:
            continue
        status = str(g.get("status", "")).upper()
        if "FINAL" not in status and status not in ("COMPLETED", "POST"):
            continue
        result = g.get("result") or {}
        h, a = result.get("home_score"), result.get("away_score")
        if not all(finite(v) and v >= 0 for v in (h, a)):
            continue
        r["result"] = {"home": h, "away": a}
        rounds = result.get("total_rounds")
        if r["sport"] == "ufc" and finite(rounds) and rounds >= 0:
            r["result"]["total_rounds"] = rounds
    ledger["updated_at"] = now.isoformat()
    return ledger


def summarize(ledger, include_updates=True):
    sports = {}
    for r in ledger["games"].values():
        s = sports.setdefault(r["sport"], {"recorded": 0, "graded": 0, "wins": 0, "winner_n": 0,
                                          "brier_sum": 0., "margin_n": 0, "margin_abs": 0., "margin_sq": 0.,
                                          "total_n": 0, "total_abs": 0., "total_sq": 0.})
        s["recorded"] += 1
        result = r.get("result")
        if not result:
            continue
        s["graded"] += 1
        h, a, f = result["home"], result["away"], r["forecast"]
        if r["sport"] == "soccer":
            y = 0 if h > a else 1 if h == a else 2
            ps = f["outcome"]
            s["winner_n"] += 1
            s["wins"] += int(ps.index(max(ps)) == y)
            s["brier_sum"] += sum((p - int(i == y))**2 for i, p in enumerate(ps)) / 2
        elif h != a:
            y, p = int(h > a), f["outcome"]
            s["winner_n"] += 1
            s["wins"] += int((p >= .5) == bool(y))
            s["brier_sum"] += (p - y)**2
        for name, y in (("margin", h-a), ("total", result.get("total_rounds") if r["sport"] == "ufc" else h+a)):
            if finite(y) and finite(f[name]):
                err = f[name]-y
                s[name+"_n"] += 1
                s[name+"_abs"] += abs(err)
                s[name+"_sq"] += err**2
    misses = {sport: {"margin": [], "total": []} for sport in SPORTS}
    for key, r in ledger["games"].items():
        y = r.get("result")
        if not y:
            continue
        vals = {"margin": y["home"]-y["away"],
                "total": y.get("total_rounds") if r["sport"] == "ufc" else y["home"]+y["away"]}
        for metric, value in vals.items():
            pred = r["forecast"][metric]
            if finite(pred) and finite(value):
                misses[r["sport"]][metric].append({"game": key, "teams": r["teams"], "prediction": pred,
                    "result": value, "error": round(pred-value, 3), "quality_reasons": r.get("quality_reasons", []),
                    "availability": r.get("availability"), "injury_report_present": r.get("injury_report_present")})
    out = {}
    for sport in SPORTS:
        s = sports.get(sport)
        if not s:
            out[sport] = {"recorded": 0, "graded": 0, "pending": 0}
            continue
        n = s["winner_n"]
        row = {"recorded": s["recorded"], "graded": s["graded"], "pending": s["recorded"]-s["graded"],
               "winner_n": n, "correct_outcomes": s["wins"],
               "winner_accuracy": round(s["wins"]/n, 4) if n else None,
               "brier": round(s["brier_sum"]/n, 5) if n else None}
        for name in ("margin", "total"):
            n = s[name+"_n"]
            row[name] = {"n": n, "mae": round(s[name+"_abs"]/n, 4) if n else None,
                         "rmse": round(math.sqrt(s[name+"_sq"]/n), 4) if n else None}
        row["largest_misses"] = {m: sorted(v, key=lambda x: -abs(x["error"]))[:5] for m,v in misses[sport].items()}
        out[sport] = row
    # Paired on the exact same frozen and subsequently graded games. Separate
    # model versions so a future challenger cannot rewrite an older record.
    paired = {}
    for r in ledger["games"].values():
        candidate, result = r.get("outcome_only_nfl"), r.get("result")
        if not candidate or not result or r["sport"] != "nfl":
            continue
        row = {**candidate, "block": utc(r["start_utc"]).strftime("%G-%V"), "actual_margin": result["home"]-result["away"],
               "incumbent_margin": r["forecast"]["margin"], "incumbent_win": r["forecast"]["outcome"]}
        paired.setdefault(candidate["version"], []).append(row)
    from research.standalone_nfl import metrics
    comparison = {v: metrics(rows) for v, rows in paired.items()}
    total_pairs = {}
    for r in ledger["games"].values():
        candidate, result = r.get("outcome_only_nfl_totals"), r.get("result")
        if not candidate or not result or r["sport"] != "nfl":
            continue
        outcome = result["home"] + result["away"]
        total_pairs.setdefault(candidate["version"], []).append(
            {**candidate, "incumbent":r["forecast"]["total"], "actual":outcome})
    total_comparison = {}
    for version, rows in total_pairs.items():
        row = {"n":len(rows)}
        for name in ("incumbent","elo","opponent","blend"):
            errors = [r[name]-r["actual"] for r in rows]
            row[name] = {"mae":round(sum(abs(e) for e in errors)/len(errors),4),
                         "rmse":round(math.sqrt(sum(e*e for e in errors)/len(errors)),4)}
        total_comparison[version] = row
    # Compare all three score-only predictions and the standalone incumbent on
    # identical first-observed games. Model versions never share a sample.
    team_pairs = {}
    for r in ledger["games"].values():
        candidate, result = r.get("opponent_score_research"), r.get("result")
        if not candidate or not result:
            continue
        h,a = result["home"],result["away"]
        row = {**candidate,"block":utc(r["start_utc"]).strftime("%G-%V"),"margin":h-a,"total":h+a,
               "incumbent":{"margin":r["forecast"]["margin"],"total":r["forecast"]["total"],"win":r["forecast"]["outcome"]}}
        team_pairs.setdefault(r["sport"],{}).setdefault(candidate["version"],[]).append(row)
    from research.standalone_team import summarize as summarize_team
    team_comparison = {sport:{v:summarize_team(rows) for v,rows in versions.items()} for sport,versions in team_pairs.items()}
    timing = {}
    if include_updates:
        matched = {k:r for k,r in ledger["games"].items() if r.get("latest") and r.get("result")}
        if matched:
            for label, rows in (("first", matched), ("latest", {k:{**r, **r["latest"]} for k,r in matched.items()})):
                sample = summarize({"games":rows, "updated_at":ledger["updated_at"]}, False)["sports"]
                for sport, stats in sample.items():
                    if stats["graded"]:
                        timing.setdefault(sport, {})[label] = {k:v for k,v in stats.items() if k != "largest_misses"}
    return {"version": VERSION, "updated_at": ledger["updated_at"], "sports": out,
            "paired_pregame_updates": timing,
            "nfl_outcome_only_challengers": comparison,
            "nfl_outcome_only_total_challengers": total_comparison,
            "opponent_score_challengers": team_comparison,
            "method": "first observed runtime-odds-free pregame forecast; final result grading; historical fit may have used lines; soccer uses three-way half Brier; not a betting return or market benchmark"}


def write(path, obj):
    path = Path(path)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(obj, allow_nan=False, separators=(",", ":")) + "\n")
    temp.replace(path)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--dashboard", required=True, type=Path)
    p.add_argument("--ledger", required=True, type=Path)
    p.add_argument("--summary", required=True, type=Path)
    a = p.parse_args()
    dash = json.loads(a.dashboard.read_text())
    state = json.loads(a.ledger.read_text()) if a.ledger.exists() else {}
    now = datetime.now(timezone.utc)
    candidates, total_candidates = {}, {}
    if any(g.get("sport") == "nfl" and g.get("status") == "STATUS_SCHEDULED" for g in dash.get("slate") or []):
        try:
            from data.advanced import nflverse_games
            from research.standalone_nfl import load_games, current_candidates
            raw = nflverse_games()
            candidates = current_candidates(load_games(raw), dash, now)
            from research.standalone_team import live_nfl_totals
            total_candidates = live_nfl_totals(raw, dash, candidates, now)
        except Exception as exc:
            print(f"WARNING: independent NFL outcome-only challenger unavailable: {type(exc).__name__}")
    # A slow data request must not allow a prediction that crossed kickoff.
    state = update(dash, state, datetime.now(timezone.utc), nfl_candidates=candidates, nfl_totals=total_candidates)
    summary = summarize(state)
    write(a.ledger, state)
    write(a.summary, summary)
    for sport, row in summary["sports"].items():
        print(f"{sport}: {row['recorded']} forecasts, {row['graded']} graded, {row['pending']} pending")


if __name__ == "__main__":
    main()

