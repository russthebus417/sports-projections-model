"""Integration tests for V2.3 joint simulation, scenario mixtures, uncertainty Kelly,
SQLite schema-v2 persistence, and V2.4 dashboard contract compatibility."""
from __future__ import annotations

import json
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from data.quality import DataQuality
from data.types import Game, MarketLine, TeamSide
from markets import kelly
from markets.discrepancy import find_discrepancies
from models.base import GameContext, Projection
from models.simulator import attach_simulation, extract_questionable_stars
from storage import db


def _make_game(sport: str, event_id: str, away: str, home: str, spread_home: float, total: float, ml_h: int, ml_a: int) -> Game:
    now = datetime.now(timezone.utc)
    ln = MarketLine(
        book="draftkings",
        spread_home=spread_home,
        spread_home_price=-110,
        spread_away_price=-110,
        total=total,
        over_price=-110,
        under_price=-110,
        ml_home=ml_h,
        ml_away=ml_a,
        captured_utc=now.isoformat(),
    )
    ln2 = MarketLine(
        book="fanduel",
        spread_home=spread_home,
        spread_home_price=-108,
        spread_away_price=-112,
        total=total,
        over_price=-108,
        under_price=-112,
        ml_home=ml_h,
        ml_away=ml_a,
        captured_utc=now.isoformat(),
    )
    return Game(
        sport=sport,
        event_id=event_id,
        start_utc=now,
        away=TeamSide(team_id=away, abbr=away, name=away),
        home=TeamSide(team_id=home, abbr=home, name=home),
        lines=[ln, ln2, MarketLine(book='betmgm', spread_home=spread_home, spread_home_price=-110, spread_away_price=-110, total=total, over_price=-110, under_price=-110, ml_home=ml_h, ml_away=ml_a, captured_utc=now.isoformat())],
    )


def test_joint_sim_pipeline_all_four_sports_and_runtime():
    specs = [
        ("nfl", "nfl_1", "BUF", "DEN", -3.0, 45.5, -155, +135, 3.5, 46.0, 24.75, 21.25),
        ("nba", "nba_1", "OKC", "MIN", -4.5, 224.5, -180, +155, 5.2, 226.0, 115.6, 110.4),
        ("nhl", "nhl_1", "PIT", "CAR", -1.5, 6.0, -175, +150, 0.7, 6.1, 3.4, 2.7),
        ("mlb", "mlb_1", "NYY", "BOS", -1.5, 8.5, -140, +120, 0.6, 8.6, 4.6, 4.0),
    ]
    for sp, eid, aw, hm, sh, tot, mlh, mla, pm, pt, ph, pa in specs:
        g = _make_game(sp, eid, aw, hm, sh, tot, mlh, mla)
        p = Projection(
            sport=sp, event_id=eid, model_name=f"{sp}_v23",
            proj_margin_home=pm, proj_total=pt, proj_home_score=ph, proj_away_score=pa,
            home_win_prob=0.60, confidence=0.85,
        )
        t0 = time.perf_counter()
        sim = attach_simulation(g, p, GameContext(), n_sims=25_000)
        ms = (time.perf_counter() - t0) * 1000.0
        assert sim is not None and sim.n_sims == 25_000
        assert ms < 40.0, f"{sp} sim too slow: {ms:.1f}ms"
        # V2.4 dashboard handoff contract checks
        u = p.uncertainty
        assert u["source"] == "v2_3_simulation"
        for block in (u["margin_home"], u["total"]):
            for k in ("q05", "q25", "q50", "q75", "q95", "p10", "p25", "p50", "p75", "p90"):
                assert k in block, f"missing {k} in {sp}"
            assert block["q05"] <= block["p10"] <= block["p25"] <= block["p50"] <= block["p75"] <= block["p90"] <= block["q95"]
        assert isinstance(u["home_win_prob_ci80"], list) and len(u["home_win_prob_ci80"]) == 2
        assert u["v_total"] >= u["v_aleatoric"] >= 0.0
        assert abs(u["v_total"] - (u["v_aleatoric"] + u["v_epistemic"] + u["v_data_quality"])) < 1e-4
        # Discrepancy integration
        ds = find_discrepancies(g, p, apply_caps=True)
        for d in ds:
            assert d.sim_prob is not None
            assert d.v_total is not None and d.v_total > 0
            assert 0.0 <= d.kelly_shrinkage <= 1.0
    print("PASS test_joint_sim_pipeline_all_four_sports_and_runtime")


def test_questionable_star_scenario_mixtures_and_v24_schema():
    g = _make_game("nba", "nba_star", "PHI", "LAL", -2.5, 226.5, -135, +115)
    ctx = GameContext(injuries={
        "LAL": [{"player": "LeBron James", "position": "SF", "status": "Questionable"}],
        "PHI": [{"player": "Joel Embiid", "position": "C", "status": "Doubtful"}],
    })
    p = Projection(
        sport="nba", event_id="nba_star", model_name="nba_v23",
        proj_margin_home=2.5, proj_total=226.5, proj_home_score=114.5, proj_away_score=112.0,
        home_win_prob=0.57,
        adjustments={
            "home_injury_details": [{
                "player": "LeBron James", "status": "Questionable", "miss_prob": 0.50,
                "base_impact": 4.8, "baked_mult": 1.0, "applied_pts": 2.4,
            }],
            "away_injury_details": [{
                "player": "Joel Embiid", "status": "Doubtful", "miss_prob": 0.75,
                "base_impact": 5.2, "baked_mult": 1.0, "applied_pts": 3.9,
            }],
        },
    )
    stars = extract_questionable_stars(g, p, ctx)
    assert len(stars) == 2
    attach_simulation(g, p, ctx, n_sims=25_000)
    assert len(p.scenarios) == 2
    for sc in p.scenarios:
        # Exact V2.4 dashboard contract fields
        for k in ("player", "team", "status", "plays", "out", "p_out", "base", "star_plays", "star_out", "mixture"):
            assert k in sc, f"missing scenario key {k}"
        for sub in (sc["plays"], sc["out"]):
            for sk in ("proj_margin_home", "proj_total", "home_win_prob", "best_edge"):
                assert sk in sub
    # Home star playing should increase home margin vs out
    lal_sc = [s for s in p.scenarios if s["team"] == "LAL"][0]
    assert lal_sc["plays"]["proj_margin_home"] > lal_sc["out"]["proj_margin_home"]
    assert lal_sc["plays"]["home_win_prob"] > lal_sc["out"]["home_win_prob"]
    # Away star playing should decrease home margin vs out
    phi_sc = [s for s in p.scenarios if s["team"] == "PHI"][0]
    assert phi_sc["plays"]["proj_margin_home"] < phi_sc["out"]["proj_margin_home"]
    # Between-scenario variance must feed into v_epistemic
    assert p.uncertainty["v_epistemic"] > 0.0
    assert p.simulation["scenario_mixture"]["mixture"]["var_between_win_prob"] > 0.0
    print("PASS test_questionable_star_scenario_mixtures_and_v24_schema")


def test_uncertainty_adjusted_kelly_shrinkage():
    # Higher estimation variance strictly reduces stake; suspect always 0
    k_low = kelly.uncertainty_stake_fraction(0.55, 0.0, 0.45, -110, var_p=0.0001)
    k_mid = kelly.uncertainty_stake_fraction(0.55, 0.0, 0.45, -110, var_p=0.0010)
    k_hi = kelly.uncertainty_stake_fraction(0.55, 0.0, 0.45, -110, var_p=0.0050)
    k_sus = kelly.uncertainty_stake_fraction(0.55, 0.0, 0.45, -110, var_p=0.0001, suspect=True)
    assert k_low.shrink_factor > k_mid.shrink_factor > k_hi.shrink_factor > 0.0
    assert k_low.stake >= k_mid.stake > k_hi.stake > 0.0
    assert k_sus.stake == 0.0

    # End-to-end in find_discrepancies: degraded data quality reduces stake vs clean data
    g = _make_game("nfl", "nfl_dq", "BUF", "DEN", -3.0, 45.5, -110, -110)
    p_clean = Projection(
        sport="nfl", event_id="nfl_dq", model_name="nfl_v23",
        proj_margin_home=7.0, proj_total=45.5, home_win_prob=0.70,
        data_quality=DataQuality().to_dict(),
    )
    dq_bad = DataQuality()
    dq_bad.mark_missing("league_injuries", 0.55)
    dq_bad.mark_fallback("ratings_stale", 0.65)
    p_bad = Projection(
        sport="nfl", event_id="nfl_dq", model_name="nfl_v23",
        proj_margin_home=7.0, proj_total=45.5, home_win_prob=0.70,
        data_quality=dq_bad.to_dict(),
    )
    d_clean = [d for d in find_discrepancies(g, p_clean) if d.market == "spread" and d.side == "DEN"]
    d_bad = [d for d in find_discrepancies(g, p_bad) if d.market == "spread" and d.side == "DEN"]
    assert d_clean and d_bad
    assert d_bad[0].v_data_quality > d_clean[0].v_data_quality
    assert d_bad[0].kelly_shrinkage < d_clean[0].kelly_shrinkage
    assert d_bad[0].stake_fraction <= d_clean[0].stake_fraction and d_bad[0].kelly_shrinkage < d_clean[0].kelly_shrinkage
    print("PASS test_uncertainty_adjusted_kelly_shrinkage")


def test_sqlite_schema_v2_quantile_and_scenario_persistence():
    assert db.SCHEMA_VERSION >= 2, "V2.3 stored uncertainty under schema v2; V2.4 migration v3 is additive"
    with tempfile.TemporaryDirectory() as td:
        con = db.connect(Path(td) / "test_v23.db")
        g = _make_game("nba", "nba_db", "MIA", "BOS", -5.5, 224.0, -210, +175)
        ctx = GameContext(injuries={"BOS": [{"player": "Jayson Tatum", "position": "SF", "status": "Questionable"}]})
        p = Projection(
            sport="nba", event_id="nba_db", model_name="nba_v23",
            proj_margin_home=6.0, proj_total=224.0, home_win_prob=0.68,
            adjustments={"home_injury_details": [{"player": "Jayson Tatum", "status": "Questionable", "miss_prob": 0.50, "base_impact": 5.0, "baked_mult": 1.0, "applied_pts": 2.5}]},
        )
        attach_simulation(g, p, ctx, n_sims=25_000)
        alerts = find_discrepancies(g, p)
        db.upsert_game(con, g)
        db.save_projection(con, p)
        db.save_prediction_snapshot(con, g, ctx, p, alerts)
        con.commit()

        # Verify projections table has quantiles & scenarios in adjustments_json
        row = con.execute("SELECT adjustments_json, data_quality_json FROM projections WHERE event_id='nba_db'").fetchone()
        adj = json.loads(row["adjustments_json"])
        assert adj["v23_uncertainty"]["source"] == "v2_3_simulation"
        assert "p10" in adj["v23_uncertainty"]["margin_home"] and "q95" in adj["v23_uncertainty"]["margin_home"]
        assert len(adj["v23_scenarios"]) == 1 and adj["v23_scenarios"][0]["player"] == "Jayson Tatum"
        assert row["data_quality_json"] is not None

        # Verify prediction_snapshots.projection_json matches V2.4 dashboard contract
        snap = con.execute("SELECT projection_json FROM prediction_snapshots WHERE event_id='nba_db'").fetchone()
        pj = json.loads(snap["projection_json"])
        assert pj["uncertainty"]["source"] == "v2_3_simulation"
        assert len(pj["scenarios"]) == 1
        assert pj["scenarios"][0]["plays"]["proj_margin_home"] > pj["scenarios"][0]["out"]["proj_margin_home"]
        con.close()
    print("PASS test_sqlite_schema_v2_quantile_and_scenario_persistence")


def test_v23_backtest_report_integrity():
    rp = Path(__file__).resolve().parent.parent / "output" / "backtest_v23_report.json"
    assert rp.exists(), "backtest_v23_report.json must exist"
    rep = json.loads(rp.read_text(encoding="utf-8"))
    assert rep["total_oos_games"] == 2209
    assert rep["total_leak_violations"] == 0
    assert rep["total_leak_checks_passed"] >= 1000
    for sp in ("nfl", "nba", "nhl", "mlb"):
        s = rep["sports"][sp]
        assert s["avg_sim_ms_per_game"] < 15.0
        cov = s["interval_coverage"]
        assert 0.40 <= cov["margin_50_nominal_0.50"] <= 0.75
        assert 0.70 <= cov["margin_80_nominal_0.80"] <= 0.95
    print("PASS test_v23_backtest_report_integrity")


if __name__ == "__main__":
    fns = [
        test_joint_sim_pipeline_all_four_sports_and_runtime,
        test_questionable_star_scenario_mixtures_and_v24_schema,
        test_uncertainty_adjusted_kelly_shrinkage,
        test_sqlite_schema_v2_quantile_and_scenario_persistence,
        test_v23_backtest_report_integrity,
    ]
    for fn in fns:
        fn()
    print(f"\n{len(fns)} passed, 0 failed")
    print("ALL V2.3 INTEGRATION TESTS PASSED")
