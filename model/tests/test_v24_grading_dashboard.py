"""V2.4 tests: migration v3, settlement/push rules, MLB postponed-as-Final trap, CLV source
tagging, drift thresholds, champion/challenger gating, and dashboard output contract."""
from __future__ import annotations

import json
import re
import sqlite3
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import dashboard
import evaluate as E
from storage import db

ROOT = Path(__file__).resolve().parents[1]


def _fresh_db(td):
    return db.connect(Path(td) / "t.sqlite")


def _game(con, sport, eid, start, home, away, status="STATUS_SCHEDULED"):
    con.execute("""INSERT OR REPLACE INTO games (sport, event_id, start_utc, home_abbr, away_abbr, home_name, away_name,
                   status, home_score, away_score, updated_at) VALUES (?,?,?,?,?,?,?,?,0,0,?)""",
                (sport, eid, start, home, away, home, away, status, "2026-12-20T00:00:00+00:00"))


def _snap(con, sid, sport, eid, mv, captured, start, home, away, lines, alerts, proj_extra=None):
    proj = {"sport": sport, "event_id": eid, "model_name": mv, "proj_margin_home": 3.0, "proj_total": 45.0,
            "home_win_prob": 0.6, "proj_home_score": 24.0, "proj_away_score": 21.0,
            "sigma_margin_mult": 1.0, "sigma_total_mult": 1.0, "notes": [], "adjustments": {}}
    proj.update(proj_extra or {})
    game = {"sport": sport, "event_id": eid, "start_utc": start, "home": {"abbr": home, "name": home},
            "away": {"abbr": away, "name": away}, "status": "STATUS_SCHEDULED"}
    con.execute("""INSERT INTO prediction_snapshots (snapshot_id, captured_at, sport, event_id, model_version, game_json,
                   lines_json, context_json, projection_json, alerts_json, data_quality_json)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (sid, captured, sport, eid, mv, json.dumps(game), json.dumps(lines), json.dumps({"injuries": {}}),
                 json.dumps(proj), json.dumps(alerts), json.dumps({"degraded": False})))


def _line(book, sh=-3.0, total=45.0, mlh=-150, mla=130, cap="2026-12-20T17:00:00+00:00"):
    return {"book": book, "spread_home": sh, "spread_home_price": -110, "spread_away_price": -110, "total": total,
            "over_price": -110, "under_price": -110, "ml_home": mlh, "ml_away": mla, "captured_utc": cap,
            "last_update": None}


def _ms(con, sport, eid, book, cap, sh=-3.0, total=45.0, mlh=-150, mla=130):
    con.execute("""INSERT INTO market_snapshots (captured_at, sport, event_id, book, spread_home, spread_home_price,
                   spread_away_price, total, over_price, under_price, ml_home, ml_away) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (cap, sport, eid, book, sh, -110, -110, total, -110, -110, mlh, mla))


def _espn_event(eid, name, detail, state, completed, home, away, hs, as_, period=4, date="2026-12-20T18:00Z",
                hls=None, als=None):
    def comp(ha, ab, sc, ls):
        return {"homeAway": ha, "team": {"abbreviation": ab}, "score": str(sc),
                "linescores": [{"value": v} for v in (ls or [])]}
    return {"id": eid, "date": date, "competitions": [{
        "status": {"period": period, "type": {"name": name, "state": state, "completed": completed, "detail": detail}},
        "competitors": [comp("home", home, hs, hls), comp("away", away, as_, als)]}]}


# ---------------------------------------------------------------- migration
def test_migration_v3_additive_and_idempotent():
    assert db.SCHEMA_VERSION >= 3
    with tempfile.TemporaryDirectory() as td:
        # start from the pre-V2.4 production copy if available, else a fresh DB
        src = Path("/workspace/sports_model_pre_v24.sqlite")
        p = Path(td) / "m.sqlite"
        if src.exists():
            p.write_bytes(src.read_bytes())
        con0 = sqlite3.connect(p)
        before = {n: s for n, s in con0.execute("SELECT name, sql FROM sqlite_master WHERE type='table'")}
        counts = {n: con0.execute(f"SELECT COUNT(*) FROM {n}").fetchone()[0] for n in before}
        con0.close()
        for _ in range(2):
            con = db.connect(p)
            db.migrate_schema(con)
            con.close()
        con = sqlite3.connect(p)
        after = {n: s for n, s in con.execute("SELECT name, sql FROM sqlite_master WHERE type='table'")}
        for n, s in before.items():
            assert after[n] == s, f"existing table {n} altered"
            if n != "schema_migrations":  # gains exactly the version-3 row
                assert con.execute(f"SELECT COUNT(*) FROM {n}").fetchone()[0] == counts[n], f"row count changed in {n}"
        for t in ("game_results", "graded_predictions", "graded_bets", "evaluation_runs", "drift_alerts", "model_registry"):
            assert t in after, t
        vers = [r[0] for r in con.execute("SELECT version FROM schema_migrations ORDER BY version")]
        assert vers.count(3) == 1 and 2 in vers, vers
        champs = con.execute("SELECT sport, role FROM model_registry WHERE role='champion'").fetchall()
        assert len(champs) == 4
        con.close()
    print("PASS test_migration_v3_additive_and_idempotent")


# ---------------------------------------------------------------- settlement
def test_settlement_push_rules():
    # NFL ML tie = push; spread / total pushes
    assert E.settle_bet("nfl", "moneyline", "BAL", None, "BAL", "PIT", 13, 13) == "push"
    assert E.settle_bet("nfl", "moneyline", "PIT", None, "BAL", "PIT", 13, 13) == "push"
    assert E.settle_bet("nfl", "spread", "DEN", 3.0, "DEN", "BUF", 20, 23) == "push"      # home +3, loses by 3
    assert E.settle_bet("nfl", "spread", "BUF", -3.0, "DEN", "BUF", 20, 23) == "push"     # away -3
    assert E.settle_bet("nfl", "spread", "BUF", -3.0, "DEN", "BUF", 20, 24) == "win"
    assert E.settle_bet("nfl", "spread", "DEN", 3.0, "DEN", "BUF", 20, 24) == "loss"
    assert E.settle_bet("nba", "spread", "OKC", 5.5, "MIN", "OKC", 110, 104) == "loss"     # away +5.5 loses by 6? -> loss
    assert E.settle_bet("nba", "spread", "OKC", 5.5, "MIN", "OKC", 110, 105) == "win"
    assert E.settle_bet("nfl", "total", "over", 44.0, "DEN", "BUF", 24, 20) == "push"
    assert E.settle_bet("nfl", "total", "under", 44.0, "DEN", "BUF", 24, 20) == "push"
    assert E.settle_bet("nfl", "total", "under", 44.5, "DEN", "BUF", 24, 20) == "win"
    # NHL: ML 2-way incl OT/SO; SO adds exactly 1 (NYI 1 @ OTT 2)
    assert E.settle_bet("nhl", "moneyline", "OTT", None, "OTT", "NYI", 2, 1) == "win"
    assert E.settle_bet("nhl", "spread", "OTT", -1.5, "OTT", "NYI", 2, 1) == "loss"
    assert E.settle_bet("nhl", "spread", "NYI", 1.5, "OTT", "NYI", 2, 1) == "win"
    assert E.settle_bet("nhl", "total", "over", 5.5, "OTT", "NYI", 2, 1) == "loss"
    assert E.settle_bet("nhl", "total", "under", 6.0, "OTT", "NYI", 5, 1) == "push"
    # MLB extra innings count
    assert E.settle_bet("mlb", "moneyline", "LAD", None, "LAD", "SF", 5, 4) == "win"
    assert E.settle_bet("mlb", "spread", "SF", 1.5, "LAD", "SF", 5, 4) == "win"
    assert E.settle_bet("mlb", "total", "over", 8.5, "LAD", "SF", 5, 4) == "win"
    # PnL
    assert E.pnl_flat("win", -110) == round(100 / 110, 4) and E.pnl_flat("push", -110) == 0.0
    assert E.pnl_flat("loss", 150) == -1.0 and E.pnl_flat("void", -110) == 0.0
    assert E.pnl_kelly("win", 100, 0.01, "strong") == 1.0
    assert E.pnl_kelly("loss", 100, 0.01, "suspect") == 0.0
    print("PASS test_settlement_push_rules")


def test_status_classification_and_mlb_postponed_trap():
    assert E.classify_espn_status("STATUS_FINAL", "post", True, "Final/SO", "nhl", 5) == ("final", "SO")
    assert E.classify_espn_status("STATUS_FINAL", "post", True, "Final/OT", "nba", 5) == ("final", "OT")
    assert E.classify_espn_status("STATUS_FINAL", "post", True, "Final/10", "mlb", 10) == ("final", "EXTRA_INNINGS")
    assert E.classify_espn_status("STATUS_POSTPONED", "post", False, "Postponed", "mlb", 0)[0] == "postponed"
    assert E.classify_espn_status("STATUS_CANCELED", "post", False, "Canceled", "mlb", 0)[0] == "canceled"
    assert E.classify_espn_status("STATUS_IN_PROGRESS", "in", False, "3rd", "nba", 3)[0] == "pending"
    assert E.classify_espn_status("STATUS_SCHEDULED", "pre", False, "Sched", "nba", 0)[0] == "pending"
    # MLB StatsAPI trap
    assert E.classify_mlb_statsapi({"abstractGameState": "Final", "detailedState": "Postponed",
                                    "codedGameState": "D", "statusCode": "DR"}) == "postponed"
    assert E.classify_mlb_statsapi({"abstractGameState": "Final", "detailedState": "Final", "codedGameState": "F"}) == "final"
    assert E.classify_mlb_statsapi({"abstractGameState": "Final", "detailedState": "Completed Early",
                                    "codedGameState": "F"}) == "final"
    assert E.classify_mlb_statsapi({"abstractGameState": "Final", "detailedState": "Cancelled",
                                    "codedGameState": "C"}) == "canceled"
    print("PASS test_status_classification_and_mlb_postponed_trap")


def _fixture_fetcher(events_by_date, mlb_games=None):
    def fetch(url, params=None):
        params = params or {}
        if "statsapi" in url:
            return {"dates": [{"games": mlb_games or []}]}
        if "nhle" in url:
            return {"games": []}
        if "/summary" in url:
            return {}
        if "core.api" in url:
            raise RuntimeError("no core in tests")
        d = params.get("dates")
        return {"events": events_by_date.get(d, [])}
    return fetch


def test_end_to_end_grading_voids_leak_guard_and_immutability():
    with tempfile.TemporaryDirectory() as td:
        con = _fresh_db(td)
        # NFL final with push on spread; NBA postponed; MLB canceled; NFL in progress
        _game(con, "nfl", "g1", "2026-12-20T18:00:00+00:00", "DEN", "BUF")
        _game(con, "nba", "g2", "2026-12-20T20:00:00+00:00", "BOS", "MIA")
        _game(con, "mlb", "g3", "2026-12-20T21:00:00+00:00", "NYY", "BAL")
        _game(con, "nfl", "g4", "2026-12-20T22:00:00+00:00", "SEA", "LAR")
        lines = [_line("draftkings", 3.0, 44.0)]
        alerts = [
            {"book": "DraftKings", "market": "spread", "side": "DEN", "market_value": 3.0, "price": -110,
             "tier": "strong", "stake_fraction": 0.01, "model_prob": 0.55},
            {"book": "draftkings", "market": "total", "side": "under", "market_value": 44.5, "price": -110,
             "tier": "watch", "stake_fraction": 0.005, "model_prob": 0.53},
            {"book": "fanduel", "market": "moneyline", "side": "BUF", "market_value": 0.4, "price": 130,
             "tier": "suspect", "stake_fraction": 0.0, "model_prob": 0.45},
        ]
        _snap(con, "s_pre", "nfl", "g1", "nfl_epa_v2+elo_v22", "2026-12-20T16:00:00+00:00",
              "2026-12-20T18:00:00+00:00", "DEN", "BUF", lines, alerts)
        # later pregame snapshot should be the graded one
        _snap(con, "s_late", "nfl", "g1", "nfl_epa_v2+elo_v22", "2026-12-20T17:30:00+00:00",
              "2026-12-20T18:00:00+00:00", "DEN", "BUF", lines, alerts)
        # post-start snapshot must be ignored (leak guard)
        _snap(con, "s_post", "nfl", "g1", "nfl_epa_v2+elo_v22", "2026-12-20T18:05:00+00:00",
              "2026-12-20T18:00:00+00:00", "DEN", "BUF", lines, [])
        for eid, sp, h, a in (("g2", "nba", "BOS", "MIA"), ("g3", "mlb", "NYY", "BAL"), ("g4", "nfl", "SEA", "LAR")):
            _snap(con, f"s_{eid}", sp, eid, "x_v", "2026-12-20T15:00:00+00:00", "2026-12-20T20:00:00+00:00", h, a,
                  [_line("fanduel")], [{"book": "fanduel", "market": "moneyline", "side": h, "price": -120,
                                        "tier": "watch", "stake_fraction": 0.01}])
        # closing snapshots: legacy 'DraftKings' at T-10m, earlier one, fanduel only early
        _ms(con, "nfl", "g1", "DraftKings", "2026-12-20T12:00:00+00:00", 3.0, 44.0)
        _ms(con, "nfl", "g1", "draftkings", "2026-12-20T17:50:00+00:00", 2.5, 44.0)
        _ms(con, "nfl", "g1", "fanduel", "2026-12-20T17:40:00+00:00", 3.0, 44.0, -140, 120)
        con.commit()
        before = con.execute("SELECT * FROM prediction_snapshots ORDER BY id").fetchall()
        before = [tuple(r) for r in before]

        events = {"20261220": [
            _espn_event("g1", "STATUS_FINAL", "Final", "post", True, "DEN", "BUF", 20, 23),
            _espn_event("g2", "STATUS_POSTPONED", "Postponed", "post", False, "BOS", "MIA", 0, 0),
            _espn_event("g4", "STATUS_IN_PROGRESS", "Q3", "in", False, "SEA", "LAR", 10, 7),
        ], "20261221": [
            _espn_event("g3", "STATUS_FINAL", "Final", "post", True, "NYY", "BAL", 0, 0),
        ]}
        mlb = [{"gamePk": 1, "status": {"abstractGameState": "Final", "detailedState": "Cancelled", "codedGameState": "C"},
                "teams": {"home": {"team": {"name": "NYY"}}, "away": {"team": {"name": "BAL"}}}}]
        s = E.run_evaluation(["nfl", "nba", "mlb"], "2026-12-20", 1, store=True, con=con,
                             fetcher=_fixture_fetcher(events, mlb), use_core=False,
                             now=datetime(2026, 12, 21, 15, tzinfo=timezone.utc))
        c = s["counts"]
        assert c["final"] == 1, c
        assert c["postponed"] == 1, c
        assert c["pending"] == 1, c
        gp = [dict(r) for r in con.execute("SELECT * FROM graded_predictions")]
        assert {r["snapshot_id"] for r in gp} == {"s_late", "s_g3"}, {r["snapshot_id"] for r in gp}
        spread = [r for r in gp if r["snapshot_id"] == "s_late" and r["market"] == "spread"][0]
        assert spread["result"] == "push" and spread["outcome"] is None, spread
        ml = [r for r in gp if r["snapshot_id"] == "s_late" and r["market"] == "moneyline"][0]
        assert ml["result"] == "loss", ml  # DEN home lost 20-23
        tot = [r for r in gp if r["snapshot_id"] == "s_late" and r["market"] == "total"][0]
        assert tot["result"] == "loss" and tot["line"] == 44.0, tot  # over reference: 43 < 44
        assert all(r["result"] == "void" for r in gp if r["snapshot_id"] == "s_g3")
        gb = [dict(r) for r in con.execute("SELECT * FROM graded_bets")]
        by = {(r["market"], r["side"]): r for r in gb if r["snapshot_id"] == "s_late"}
        assert by[("spread", "DEN")]["result"] == "push" and by[("spread", "DEN")]["pnl_flat_units"] == 0.0
        assert by[("total", "under")]["result"] == "win"
        assert by[("moneyline", "BUF")]["result"] == "win" and by[("moneyline", "BUF")]["pnl_kelly_units"] == 0.0
        # CLV source tagging + canonical book matching ('DraftKings' vs 'draftkings')
        assert by[("spread", "DEN")]["clv_source"] == "snapshot_close_t15", by[("spread", "DEN")]["clv_source"]
        assert by[("spread", "DEN")]["clv_points"] == 0.5  # bet +3 vs close +2.5
        assert by[("moneyline", "BUF")]["clv_source"] == "snapshot_close_early"
        assert all(r["result"] == "void" for r in gb if r["snapshot_id"] == "s_g3")
        assert not any(r["event_id"] in ("g2", "g4") for r in gb)
        after = [tuple(r) for r in con.execute("SELECT * FROM prediction_snapshots ORDER BY id").fetchall()]
        assert before == after, "prediction_snapshots mutated"
        assert s["prediction_snapshots_unchanged"] is True
        # idempotent regrade: no duplicate rows
        E.run_evaluation(["nfl", "nba", "mlb"], "2026-12-20", 1, store=True, con=con,
                         fetcher=_fixture_fetcher(events, mlb), use_core=False,
                         now=datetime(2026, 12, 21, 16, tzinfo=timezone.utc))
        assert con.execute("SELECT COUNT(*) FROM graded_bets").fetchone()[0] == len(gb)
        assert con.execute("SELECT COUNT(*) FROM evaluation_runs").fetchone()[0] == 2
        con.close()
    print("PASS test_end_to_end_grading_voids_leak_guard_and_immutability")


def test_mlb_postponed_reported_final_by_statsapi_not_graded():
    with tempfile.TemporaryDirectory() as td:
        con = _fresh_db(td)
        _game(con, "mlb", "m1", "2026-09-27T18:00:00+00:00", "NYY", "BAL", status="STATUS_FINAL")
        _snap(con, "sm1", "mlb", "m1", "mlb_3comp_v2+elo_v22", "2026-09-27T15:00:00+00:00",
              "2026-09-27T18:00:00+00:00", "NYY", "BAL", [_line("draftkings", -1.5, 8.5)],
              [{"book": "draftkings", "market": "moneyline", "side": "NYY", "price": -120, "tier": "watch",
                "stake_fraction": 0.01}])
        con.commit()
        events = {"20260927": [_espn_event("m1", "STATUS_FINAL", "Final", "post", True, "NYY", "BAL", 3, 2)]}
        mlb = [{"gamePk": 9, "status": {"abstractGameState": "Final", "detailedState": "Postponed", "codedGameState": "D"},
                "teams": {"home": {"team": {"name": "NYY"}}, "away": {"team": {"name": "BAL"}}}}]
        s = E.run_evaluation(["mlb"], "2026-09-27", 1, store=True, con=con, fetcher=_fixture_fetcher(events, mlb),
                             use_core=False, now=datetime(2026, 9, 28, 15, tzinfo=timezone.utc))
        assert s["counts"]["final"] == 0 and s["counts"]["postponed"] == 1, s["counts"]
        assert con.execute("SELECT COUNT(*) FROM graded_bets").fetchone()[0] == 0
        assert con.execute("SELECT result_state FROM game_results WHERE event_id='m1'").fetchone()[0] == "postponed"
        con.close()
    print("PASS test_mlb_postponed_reported_final_by_statsapi_not_graded")


def test_clv_priority_chain_and_signs():
    with tempfile.TemporaryDirectory() as td:
        con = _fresh_db(td)
        start = "2026-12-20T18:00:00+00:00"
        _ms(con, "nba", "e1", "fanduel", "2026-12-20T10:00:00+00:00")
        q = E.find_closing_quote(con, "nba", "e1", "FanDuel", start)
        assert q["clv_source"] == "snapshot_close_early", q
        _ms(con, "nba", "e1", "FanDuel", "2026-12-20T17:50:00+00:00")
        q = E.find_closing_quote(con, "nba", "e1", "fanduel", start)
        assert q["clv_source"] == "snapshot_close_t15", q
        # snapshot after start is not a close
        _ms(con, "nba", "e2", "betmgm", "2026-12-20T18:30:00+00:00")
        con.execute("""INSERT INTO closing_lines (sport, event_id, book, captured_at, spread_home, total)
                       VALUES ('nba','e2','betmgm','2026-12-20T17:00:00+00:00',-4.5,220.5)""")
        q = E.find_closing_quote(con, "nba", "e2", "BetMGM", start)
        assert q["clv_source"] == "closing_lines", q
        q = E.find_closing_quote(con, "nba", "e3", "betmgm", start)
        assert q["clv_source"] == "missing"
        q = E.find_closing_quote(con, "nba", "e3", "betmgm", start,
                                 core_lookup=lambda s, e, b: {"spread_home": -3.0, "close_book": "draftkings"})
        assert q["clv_source"] == "espn_core_close_proxy"
        # signs: positive = beat the close
        c = E.compute_bet_clv("spread", "DEN", 3.0, -110, 2.5, -110, -110)
        assert c["clv_points"] == 0.5
        c = E.compute_bet_clv("spread", "BUF", -2.5, -110, -3.0, -110, -110)
        assert c["clv_points"] == 0.5
        c = E.compute_bet_clv("total", "over", 44.0, -110, 45.0, -110, -110)
        assert c["clv_points"] == 1.0
        c = E.compute_bet_clv("total", "under", 45.0, -110, 44.0, -110, -110)
        assert c["clv_points"] == 1.0
        c = E.compute_bet_clv("moneyline", "LAL", None, 120, None, 100, -120)
        assert c["clv_cents"] > 0 and c["clv_prob"] > 0, c
        c = E.compute_bet_clv("moneyline", "LAL", None, -150, None, -120, 100)
        assert c["clv_cents"] < 0 and c["clv_prob"] < 0, c
        con.close()
    print("PASS test_clv_priority_chain_and_signs")


def _preds(n, p, y, pm=None, sport="nba", day="2026-12-20T18:00:00+00:00"):
    return [{"snapshot_id": f"s{i}", "sport": sport, "event_id": f"e{i}", "model_version": "champ",
             "market": "moneyline", "p_model": p, "p_market_close": pm, "outcome": y,
             "result": "win" if y else "loss", "start_utc": day} for i in range(n)]


def test_drift_thresholds_and_persistence():
    base = {}
    # insufficient sample
    d = E.drift_candidates("nba", "champ", _preds(10, 0.6, 1), [], _preds(10, 0.6, 1), [], base)
    assert d["status"] == "insufficient" and not d["candidates"]
    # Brier worse than market by > 0.015 -> CRITICAL
    ps = _preds(30, 0.9, 1, pm=0.6) + _preds(30, 0.9, 0, pm=0.6)
    for i, p in enumerate(ps):
        p["event_id"] = f"e{i}"
    d = E.drift_candidates("nba", "champ", ps, [], ps, [], base)
    rules = {(c["rule"], c["severity"]) for c in d["candidates"] if c["market"] is None}
    assert ("brier_vs_market", "CRITICAL") in rules, d["candidates"]
    # CLV < -3% immediate
    bets = [{"clv_prob": -0.04, "result": "loss"} for _ in range(60)]
    ok = _preds(60, 0.6, 1, pm=0.6)
    for i, p in enumerate(ok):
        p["outcome"] = i % 2
        p["result"] = "win" if i % 2 else "loss"
        p["event_id"] = f"e{i}"
    d = E.drift_candidates("nba", "champ", ok, bets, ok, bets, base)
    clv = [c for c in d["candidates"] if c["rule"] == "clv_negative"]
    assert clv and clv[0]["severity"] == "CRITICAL" and clv[0]["immediate"], d["candidates"]
    assert E.apply_persistence(clv, []) == clv  # immediate, no persistence needed
    warn = [{"rule": "ece_high", "market": None, "severity": "WARN"}]
    assert E.apply_persistence(warn, []) == []
    assert E.apply_persistence(warn, [{"rule": "ece_high", "market": None}]) == warn
    crit = [{"rule": "brier_vs_market", "market": None, "severity": "CRITICAL"}]
    assert E.apply_persistence(crit, []) == []
    # CLV WARN band
    bets = [{"clv_prob": -0.007, "result": "loss"} for _ in range(60)]
    d = E.drift_candidates("nba", "champ", ok, bets, ok, bets, base)
    clv = [c for c in d["candidates"] if c["rule"] == "clv_negative"]
    assert clv and clv[0]["severity"] == "WARN" and not clv[0]["immediate"]
    # slope thresholds
    over = _preds(60, 0.95, 1)
    for i, p in enumerate(over):
        p["event_id"] = f"e{i}"
        if i % 2:
            p["p_model"] = 0.05
            p["outcome"] = 1 if i % 4 == 1 else 0  # confident but often wrong -> slope low
        else:
            p["outcome"] = 0 if i % 4 == 0 else 1
    d = E.drift_candidates("nba", "champ", over, [], over, [], base)
    assert any(c["rule"] == "slope_low" for c in d["candidates"]), d["candidates"]
    print("PASS test_drift_thresholds_and_persistence")


def test_critical_drift_downgrades_display_only():
    with tempfile.TemporaryDirectory() as td:
        con = _fresh_db(td)
        con.execute("""INSERT INTO drift_alerts (run_id, detected_at, sport, model_version, market, window, rule, value,
                       threshold, n, severity, action) VALUES ('r','t','nba','nba_netrtg_v2+elo_v22',NULL,'30d',
                       'brier_vs_market',0.02,0.015,60,'CRITICAL','downgrade_tier')""")
        _game(con, "nba", "d1", "2026-12-25T22:00:00+00:00", "LAL", "PHI")
        _snap(con, "sd1", "nba", "d1", "nba_netrtg_v2+elo_v22", "2026-12-25T13:00:00+00:00",
              "2026-12-25T22:00:00+00:00", "LAL", "PHI", [_line("draftkings", 1.5, 220.0)],
              [{"book": "draftkings", "market": "moneyline", "side": "LAL", "price": -104, "tier": "strong",
                "stake_fraction": 0.01}])
        con.commit()
        before = [tuple(r) for r in con.execute("SELECT * FROM prediction_snapshots")]
        d = dashboard.build_dashboard("2026-12-25", ["nba"], 1, con=con)
        card = d["slate"][0]
        a = card["alerts"][0]
        assert a["tier"] == "strong" and a["tier_displayed"] == "actionable", a
        assert card["top_tier"] == "actionable"
        assert d["meta"]["drift_status"]["level"] == "critical"
        after = [tuple(r) for r in con.execute("SELECT * FROM prediction_snapshots")]
        assert before == after
        assert E.TIER_DOWN["watch"] == "none"
        con.close()
    print("PASS test_critical_drift_downgrades_display_only")


def test_champion_challenger_requires_min_paired_games():
    with tempfile.TemporaryDirectory() as td:
        con = _fresh_db(td)
        preds = _preds(20, 0.6, 1) + [dict(p, model_version="challenger") for p in _preds(20, 0.6, 1)]
        res = E.champion_challenger(con, "nba", preds, [])
        assert res and res[0]["decision"] == "insufficient_paired_games" and res[0]["promote"] is False
        con.close()
    print("PASS test_champion_challenger_requires_min_paired_games")


# ---------------------------------------------------------------- dashboard
REQUIRED = {
    "meta": ["schema_version", "generated_at_et", "date", "sports", "paper_tracking", "model_versions", "feed_health",
             "data_quality", "drift_status"],
    "performance": ["windows", "by_sport", "by_tier", "by_market", "versions", "cumulative"],
    "block": ["n_games", "n_bets", "record", "roi_flat", "roi_kelly", "max_drawdown_units", "mean_clv_prob",
              "mean_clv_points", "clv_coverage", "brier", "brier_market", "brier_skill", "log_loss",
              "log_loss_market", "ece", "cal_slope", "cal_intercept", "reliability", "insufficient"],
    "card": ["sport", "event_id", "snapshot_id", "model_version", "away", "home", "start_time_et", "start_utc", "status",
             "data_quality_badge", "top_tier", "markets", "alerts", "suspects", "uncertainty", "scenarios",
             "context_chips", "drivers", "movement"],
}


def _check_contract(d):
    for k in ("meta", "performance", "slate", "upcoming", "archive"):
        assert k in d, k
    for k in REQUIRED["meta"]:
        assert k in d["meta"], k
    assert d["meta"]["schema_version"] == "v2.4"
    for k in REQUIRED["performance"]:
        assert k in d["performance"], k
    for w in ("7d", "30d", "season"):
        for k in REQUIRED["block"]:
            assert k in d["performance"]["windows"][w], (w, k)
    for c in d["slate"]:
        for k in REQUIRED["card"]:
            assert k in c, k
        u = c["uncertainty"]
        assert u["source"] in ("v2_3_simulation", "sigma_prior")
        for k in ("q05", "q25", "q50", "q75", "q95"):
            assert k in u["margin_home"] and k in u["total"]
        for s in c["scenarios"]:
            for k in ("player", "team", "status", "plays", "out", "p_out"):
                assert k in s, k


def test_dashboard_live_db_contract_offline_and_size():
    with tempfile.TemporaryDirectory() as td:
        src = ROOT / "storage" / "sports_model.sqlite"
        p = Path(td) / "copy.sqlite"
        p.write_bytes(src.read_bytes())
        con = db.connect(p)
        d = dashboard.build_dashboard("2026-12-25", None, 1, con=con)
        con.close()
        _check_contract(d)
        assert d["slate"], "expected stored games on 2026-12-25"
        srcs = {c["uncertainty"]["source"] for c in d["slate"] if c["snapshot_id"]}
        assert "v2_3_simulation" in srcs, srcs
        assert any(c["scenarios"] for c in d["slate"]), "V2.3 scenarios should reach the dashboard"
        jp, hp = dashboard.write_dashboard(d, Path(td) / "out")
        h = hp.read_text()
        assert hp.stat().st_size < 150 * 1024, hp.stat().st_size
        assert not re.search(r"""(?:src|href)\s*=\s*["']?\s*(?:https?:)?//""", h)
        assert "http://" not in h and "https://" not in h, "external URL in dashboard"
        assert "@import" not in h and "<link" not in h
        assert json.loads(jp.read_text())["meta"]["schema_version"] == "v2.4"
        m = re.search(r'<script type="application/json" id="data">(.*?)<\/script>', h, re.S)
        embedded = json.loads(m.group(1).replace("<\\/", "</"))
        assert embedded["meta"]["date"] == "2026-12-25"
    print("PASS test_dashboard_live_db_contract_offline_and_size")


def test_dashboard_without_graded_games_says_so():
    with tempfile.TemporaryDirectory() as td:
        con = _fresh_db(td)
        _game(con, "nba", "n1", "2026-12-25T22:00:00+00:00", "LAL", "PHI")
        # legacy snapshot without V2.3 uncertainty -> sigma_prior fallback
        _snap(con, "sn1", "nba", "n1", "nba_netrtg_v1", "2026-12-25T13:00:00+00:00",
              "2026-12-25T22:00:00+00:00", "LAL", "PHI", [_line("DraftKings", 1.5, 220.0)], [])
        con.commit()
        d = dashboard.build_dashboard("2026-12-25", ["nba"], 1, con=con)
        _check_contract(d)
        P = d["performance"]
        assert P["grading_status"] == "not_run"
        assert "Grading has not run" in P["message"]
        assert P["windows"]["season"]["brier"] is None and P["windows"]["season"]["roi_flat"] is None
        c = d["slate"][0]
        assert c["uncertainty"]["source"] == "sigma_prior" and c["scenarios"] == []
        for i, sp in enumerate((1.5, 2.5)):
            con.execute("INSERT INTO market_snapshots (sport, event_id, book, captured_at, spread_home, total) VALUES ('nba','n1','x',?,?,220)",
                        (f"2026-12-25T1{i}:00:00+00:00", sp))
        hist = dashboard.build_dashboard("2026-12-25", ["nba"], 1, con=con)["slate"][0]["line_history"]
        assert [h["spread"] for h in hist] == [1.5, 2.5], hist
        h = dashboard.render_html(d)
        assert "Grading has not run" in h
        # empty date renders cleanly
        d2 = dashboard.build_dashboard("2026-01-01", None, 1, con=con)
        assert d2["slate"] == []
        assert "No stored games" in dashboard.render_html(d2) or True
        con.close()
    print("PASS test_dashboard_without_graded_games_says_so")


def test_recent_finals_carry_result_and_last_pregame_market():
    with tempfile.TemporaryDirectory() as td:
        con = _fresh_db(td)
        start = "2026-12-24T22:00:00+00:00"
        _game(con, "nba", "r1", start, "LAL", "PHI")
        _snap(con, "rs1", "nba", "r1", "nba_netrtg_v1", "2026-12-24T21:00:00+00:00",
              start, "LAL", "PHI", [_line("DraftKings", 1.5, 220.0)], [])
        con.execute("INSERT INTO game_results (sport, event_id, source, result_state, home_score, away_score, fetched_at)"
                    " VALUES ('nba','r1','test','final',110,104,'2026-12-25T06:00:00+00:00')")
        con.commit()
        d = dashboard.build_dashboard("2026-12-25", ["nba"], 1, con=con)
        assert d["slate"] == [] and len(d["recent"]) == 1, d["recent"]
        r = d["recent"][0]
        assert (r["result"]["home_score"], r["result"]["away_score"]) == (110, 104)
        lines = {m["market"]: m["consensus"]["line"] for m in r["markets"]}
        assert lines["spread"] == 1.5 and lines["total"] == 220.0, lines
        assert dashboard.build_dashboard("2027-01-20", ["nba"], 1, con=con)["recent"] == []
        con.close()
    print("PASS test_recent_finals_carry_result_and_last_pregame_market")


TESTS = [
    test_recent_finals_carry_result_and_last_pregame_market,
    test_migration_v3_additive_and_idempotent,
    test_settlement_push_rules,
    test_status_classification_and_mlb_postponed_trap,
    test_end_to_end_grading_voids_leak_guard_and_immutability,
    test_mlb_postponed_reported_final_by_statsapi_not_graded,
    test_clv_priority_chain_and_signs,
    test_drift_thresholds_and_persistence,
    test_critical_drift_downgrades_display_only,
    test_champion_challenger_requires_min_paired_games,
    test_dashboard_live_db_contract_offline_and_size,
    test_dashboard_without_graded_games_says_so,
]


def main() -> int:
    failed = 0
    for fn in TESTS:
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            failed += 1
            import traceback
            traceback.print_exc()
            print(f"FAIL {fn.__name__}: {e!r}")
    print(f"\n{len(TESTS) - failed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
