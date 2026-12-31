"""Run one free-feed pregame refresh, validate, and export dashboard JSON.

The public workflow deliberately disables paid API keys. It does not reuse or
manufacture a historical SQLite database. Run only one cycle at a time.
"""
from __future__ import annotations
import argparse
import json
import math
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import config
import dashboard
import run
import evaluate
import auto_calibration
from data import espn
from models.pipeline import finalize_slate
from storage import db

ET = ZoneInfo(config.LOCAL_TZ)
SPORTS = list(config.SPORTS)
LOCAL_PATH = re.compile(r"(?:/workspace|/home/runner|/home/box|/Users/)[^\s\"']*")
KEY_PATTERN = re.compile(r"(?:apiKey=|api_key=|token=)[^&\s]+", re.IGNORECASE)

def safe_export(value):
    if isinstance(value, dict):
        return {k: safe_export(v) for k, v in value.items()}
    if isinstance(value, list):
        return [safe_export(v) for v in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, str):
        return KEY_PATTERN.sub("[credential removed]", LOCAL_PATH.sub("[local path removed]", value))
    return value

def key(game):
    return (str(game["sport"]), str(game["event_id"]))

def valid_projection(card):
    p = card.get("proj") or {}
    return isinstance(p.get("total"), (int, float)) and math.isfinite(p["total"])

def preserve_previous(dash, previous, now):
    """Carry only clearly labeled existing cards; never fabricate historical DB rows."""
    if not previous:
        return dash
    if not dash.get("historical_backtest") and previous.get("historical_backtest"):
        dash["historical_backtest"] = previous["historical_backtest"]
    if previous.get("meta", {}).get("date") != dash["meta"]["date"]:
        return dash
    old = {key(g): g for g in previous.get("slate", [])}
    new = {key(g): g for g in dash["slate"]}
    if old and not new:
        raise RuntimeError("Feed returned an empty slate on a date with previously stored games")
    carried = set()
    for k, g in old.items():
        current = new.get(k)
        if (current is None or not valid_projection(current)) and valid_projection(g):
            import copy
            retained = copy.deepcopy(g)
            if previous["meta"].get("total_probability_order") == "over_under":
                # This exporter uses legacy under/over storage. Align any
                # carried card with the new payload's declared ordering.
                for market in retained.get("markets", []):
                    if market.get("market") == "total":
                        for field, a, b in (("model","prob_a","prob_b"),
                                            ("consensus","fair_prob_a","fair_prob_b"),
                                            ("market_informed","prob_a","prob_b")):
                            o = market.get(field)
                            if o:
                                o[a], o[b] = o.get(b), o.get(a)
            retained["alerts"], retained["suspects"], retained["top_tier"] = [], [], "none"
            retained["data_quality_badge"] = "stale"
            retained["carried_snapshot"] = True
            retained["snapshot_captured_at"] = g.get("snapshot_captured_at") or previous["meta"]["generated_at_et"]
            if current:
                retained["status"] = current.get("status") or g.get("status")
                if current.get("result") is not None:
                    retained["result"] = current["result"]
            new[k] = retained
            carried.add(k)
    dash["slate"] = sorted(new.values(),key=lambda g: g.get("start_utc",""))
    dash["consolidated_discrepancies"] = [s for s in dash["consolidated_discrepancies"] if key(s) not in carried]
    return dash

def remove_started_signals(dash, now):
    def active(g):
        try:
            start = datetime.fromisoformat(g["start_utc"].replace("Z", "+00:00"))
            return start > now and not g.get("carried_snapshot") and not any(
                word in str(g.get("status", "")).upper() for word in ("FINAL","CANCEL","POSTPON","SUSPEND","IN_PROGRESS"))
        except (ValueError, KeyError, TypeError):
            return False
    active_ids = {key(g) for g in dash["slate"] if active(g)}
    for g in dash["slate"]:
        if key(g) not in active_ids:
            g["alerts"], g["suspects"], g["top_tier"] = [], [], "none"
    dash["consolidated_discrepancies"] = [s for s in dash["consolidated_discrepancies"] if key(s) in active_ids]
    dq = dash["meta"].get("data_quality") or {}
    for label in ("degraded", "stale", "missing_odds"):
        target = "stale_quotes" if label == "stale" else label
        dq[target] = sum(g.get("data_quality_badge") == label for g in dash["slate"])
    dq["games"] = len(dash["slate"])
    dash["meta"]["data_quality"] = dq
    return dash

def cycle(output: Path, previous: Path | None, grade: bool = True):
    if os.environ.get("ODDS_API_KEY") or config.ODDS_API_KEY:
        raise RuntimeError("Free automation refuses to run with ODDS_API_KEY configured")
    # Same model and cap pipeline as the existing CLI; no special algorithm.
    began = datetime.now(timezone.utc)
    today = began.astimezone(ET).date()
    prev = json.loads(previous.read_text()) if previous and previous.exists() else None
    if prev:      # college.py adds and keeps its own cards
        prev["slate"] = [g for g in prev.get("slate") or [] if g.get("sport") in SPORTS]
    con = db.connect()
    try:
        downgrade = run._active_drift_sports(con)
        results = []
        feed_status = []
        failed = []
        for sport in SPORTS:
            try:
                r = run.collect(sport, today, False, con, provider="free", defer_store=True,
                                pregame_only=True, drift_downgrade=sport in downgrade)
            except Exception as e:   # keep the other sports; earlier cards for this one are carried, marked old
                print(f"WARNING: {sport} skipped this run: {e!r}")
                feed_status.append({"sport": sport, "provider": None, "errors": 1})
                failed.append(sport)
                continue
            results.extend(r["game_results"])
            odds = r["odds"] or {}
            feed_status.append({"sport": sport, "provider": odds.get("provider"), "errors": len(r["errors"])})
        if len(failed) == len(SPORTS):
            raise RuntimeError("Every sport failed; keeping the last published projections")
        # Long collection must not capture predictions after actual start.
        still_pregame = [gr for gr in results if gr.game.start_utc > datetime.now(timezone.utc)]
        final = finalize_slate(still_pregame, min_tier="watch")
        run._persist_finalized_slate(con, still_pregame, final["paper_positions"])
        # Upcoming schedule is opportunistic; no full projections/odds calls for tomorrow.
        for sport in SPORTS:
            try:
                for game in espn.scoreboard(sport, (today + timedelta(days=1)).isoformat()):
                    db.upsert_game(con, game)
            except Exception:
                feed_status.append({"sport": sport, "provider": "upcoming_schedule", "errors": 1})
        con.commit()
        grade_status = "not_due"
        if grade:
            last = con.execute("SELECT MAX(finished_at) FROM evaluation_runs").fetchone()[0]
            if not last or began - datetime.fromisoformat(last) >= timedelta(hours=2):
                try:
                    evaluate.run_evaluation(sports=SPORTS, date_to=today.isoformat(), days=3, con=con)
                    con.commit()
                    grade_status = "completed"
                except Exception:
                    con.rollback()
                    grade_status = "failed"
                    print("Grading did not complete; no new grading results are claimed.")
        dash = dashboard.build_dashboard(today.isoformat(), SPORTS, 1, con=con)
        # A newly empty/not-ready model should not erase usable known data.
        if still_pregame and not any(valid_projection(g) for g in dash["slate"]):
            raise RuntimeError("Model produced no usable pregame projections")
        if prev and prev.get("meta", {}).get("date") == today.isoformat() and not dash["slate"] and prev.get("slate"):
            raise RuntimeError("Empty replacement slate")
        dash = preserve_previous(dash, prev, datetime.now(timezone.utc))
        dash = remove_started_signals(dash, datetime.now(timezone.utc))
        # Optional research layer; a failure cannot block the normal slate or mutate raw grades.
        con.execute("SAVEPOINT calibration_export")
        try:
            auto_calibration.attach_report(con, dash, datetime.now(timezone.utc))
            con.execute("RELEASE calibration_export")
            con.commit()
        except Exception as exc:
            con.execute("ROLLBACK TO calibration_export")
            con.execute("RELEASE calibration_export")
            for card in dash.get("slate", []):
                card.pop("calibrated_forecasts", None)
            dash["model_calibration"] = {"status": "unavailable", "note": "Calibration checks did not finish; current forecasts unchanged."}
            print(f"WARNING: Calibration export skipped: {type(exc).__name__}")
        dash["meta"]["automation"] = {"mode":"standalone" if config.standalone_predictions() else "free_scheduled","provider_key_enabled":False,
                                        "grading":grade_status,"feeds":feed_status,
                                        "history":"new prospective history; historical DB was not imported"}
        # Producer retains known v2.4 order; the frontend version-scoped fix applies to all cards.
        dash["meta"]["total_probability_order"] = "under_over"
        dash = safe_export(dash)
        output.parent.mkdir(parents=True, exist_ok=True)
        tmp = output.with_suffix(".tmp")
        tmp.write_text(json.dumps(dash, ensure_ascii=False, allow_nan=False, indent=2) + "\n")
        os.replace(tmp, output)
        print(f"Exported {len(dash['slate'])} games / {len(dash['consolidated_discrepancies'])} active research signals; grading {grade_status}.")
    finally:
        con.close()

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--no-grade", action="store_true")
    args = parser.parse_args()
    cycle(args.out, args.previous, grade=not args.no_grade)
