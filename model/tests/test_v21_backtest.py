"""Comprehensive V2.1 Historical Validation Test Suite (V2_DIRECTIVE.md §19)."""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone

import numpy as np

from backtest.guards import (
    LeakageError,
    WalkForwardGuard,
    assert_chronological_splits,
    assert_completed_games_only,
    assert_independent_reference_book,
    assert_no_closing_line_as_input,
    validate_record_as_of,
)
from backtest.historical_data import clean_action_network_game, clean_espn_core_odds
from backtest.metrics import (
    american_to_decimal,
    brier_score,
    brier_skill_score,
    compute_clv,
    ece_and_reliability,
    equity_and_drawdown,
    holm_correction,
    log_loss,
    log_loss_skill,
    paired_cluster_bootstrap,
    roi_by_buckets,
    scoring_errors,
    settle_bet_profit,
)
from backtest.runner import run_nfl_backtest


def test_metrics_scoring_and_calibration():
    probs = [0.8, 0.2, 0.7, 0.3, 0.6, 0.4, 0.9, 0.1] * 10
    ys = [1, 0, 1, 0, 1, 0, 1, 0] * 10
    bs = brier_score(probs, ys)
    ll = log_loss(probs, ys)
    assert 0.0 < bs < 0.10, f"unexpected brier: {bs}"
    assert 0.0 < ll < 0.40, f"unexpected log_loss: {ll}"
    assert brier_skill_score(bs, 0.25) > 0.5
    assert log_loss_skill(ll, math.log(2.0)) > 0.4

    cal = ece_and_reliability(probs, ys, n_bins=10, n_min=10)
    assert cal["n"] == 80
    assert 0.0 <= cal["ece"] <= 1.0
    assert cal["cal_slope"] is not None and cal["cal_slope"] > 0

    sc = scoring_errors([3.0, -2.0], [4.0, -1.0], [45.0, 48.0], [44.0, 50.0], margin_sds=[13.0, 13.0], total_sds=[10.0, 10.0])
    assert abs(sc["margin_mae"] - 1.0) < 1e-6
    assert abs(sc["total_mae"] - 1.5) < 1e-6
    assert sc["margin_cov_95"] == 1.0
    print("PASS test_metrics_scoring_and_calibration")


def test_push_settlement_clv_and_drawdown():
    d = american_to_decimal(-110)
    assert abs(d - (1.0 + 100.0 / 110.0)) < 1e-9
    assert abs(settle_bet_profit("win", d) - (100.0 / 110.0)) < 1e-9
    assert settle_bet_profit("push", d) == 0.0
    assert settle_bet_profit("loss", d) == -1.0

    # Push-aware CLV check
    clv = compute_clv(d, p_close_cond=0.55, p_bet_novig_cond=0.52, p_close_push=0.05)
    assert clv["clv_prob"] > 0.02
    assert abs(clv["clv_market_to_market"] - 0.03) < 1e-9
    expected_ev = (0.95 * 0.55) * (d - 1.0) - (0.95 * 0.45)
    assert abs(clv["clv_ev"] - expected_ev) < 1e-9

    # Equity curve & drawdown with pushes
    rets = [0.9091, 0.0, -1.0, -1.0, 0.9091]
    dates = ["2026-01-01", "2026-01-02", "2026-01-03", "2026-01-04", "2026-01-08"]
    eq = equity_and_drawdown(rets, dates=dates, flat_units=True)
    assert abs(eq["max_drawdown"] - 2.0) < 1e-4
    assert eq["max_dd_duration_bets"] == 3
    assert eq["max_dd_duration_days"] >= 5
    assert eq["recovered"] is False

    # ROI buckets min-sample flag
    bets = [
        {"outcome": "win", "profit": 0.9091, "date": "2026-01-01", "tier": "watch"},
        {"outcome": "push", "profit": 0.0, "date": "2026-01-01", "tier": "watch"},
        {"outcome": "loss", "profit": -1.0, "date": "2026-01-02", "tier": "watch"},
    ]
    bkt = roi_by_buckets(bets, lambda b: b["tier"], min_sample=100, n_boot=500, seed=7)
    assert bkt["watch"]["n"] == 3
    assert bkt["watch"]["record"] == "1-1-1"
    assert bkt["watch"]["sufficient_sample"] is False
    print("PASS test_push_settlement_clv_and_drawdown")


def test_paired_cluster_bootstrap_and_holm():
    rng = np.random.default_rng(123)
    # Strong negative Delta_LL (model clearly better than ref) across 40 slates
    diffs = rng.normal(loc=-0.04, scale=0.05, size=200)
    clusters = [f"2026-01-{(i // 5) + 1:02d}" for i in range(200)]
    b1 = paired_cluster_bootstrap(diffs, clusters, n_boot=2000, seed=42, alternative="less")
    b2 = paired_cluster_bootstrap(diffs, clusters, n_boot=2000, seed=42, alternative="less")
    assert b1 == b2, "bootstrap must be deterministic for fixed seed"
    assert b1["n_clusters"] == 40
    assert b1["ci_high"] < 0.0
    assert b1["p_value"] < 0.01

    adj = holm_correction([0.005, 0.02, 0.04])
    assert abs(adj[0] - 0.015) < 1e-6
    assert abs(adj[1] - 0.04) < 1e-6
    assert abs(adj[2] - 0.04) < 1e-6
    print("PASS test_paired_cluster_bootstrap_and_holm")


def test_leak_guards_reject_future_and_closing_data():
    t_pred = datetime(2026, 1, 15, 18, 0, tzinfo=timezone.utc)
    # Valid record passes
    assert validate_record_as_of(t_pred - timedelta(hours=2), t_pred - timedelta(minutes=10), t_pred)

    # Future source_ts rejected
    try:
        validate_record_as_of(t_pred + timedelta(minutes=5), t_pred - timedelta(minutes=10), t_pred)
        raise AssertionError("Expected LeakageError for future source_ts")
    except LeakageError:
        pass

    # Future retrieval_ts rejected
    try:
        validate_record_as_of(t_pred - timedelta(hours=2), t_pred + timedelta(minutes=1), t_pred)
        raise AssertionError("Expected LeakageError for future retrieval_ts")
    except LeakageError:
        pass

    # Incomplete/future training game rejected
    try:
        assert_completed_games_only([t_pred - timedelta(days=1), t_pred + timedelta(minutes=30)], t_pred)
        raise AssertionError("Expected LeakageError for incomplete training game")
    except LeakageError:
        pass

    # Closing line in model inputs rejected
    try:
        assert_no_closing_line_as_input({"epa_prior": 0.1, "espn_core_close_proxy": -3.5})
        raise AssertionError("Expected LeakageError for closing line input")
    except LeakageError:
        pass

    # Non-chronological splits rejected
    try:
        assert_chronological_splits(["2026-01-01", "2026-01-15"], ["2026-01-10", "2026-01-20"])
        raise AssertionError("Expected LeakageError for overlapping train/val splits")
    except LeakageError:
        pass

    # Same book in eval & reference rejected
    try:
        assert_independent_reference_book("draftkings", ["fanduel", "DraftKings"])
        raise AssertionError("Expected LeakageError for self-referential book")
    except LeakageError:
        pass

    guard = WalkForwardGuard("test")
    guard.check_record(t_pred - timedelta(hours=1), t_pred - timedelta(minutes=5), t_pred)
    assert guard.summary()["leak_free"] is True and guard.summary()["leak_checks_passed"] == 1
    print("PASS test_leak_guards_reject_future_and_closing_data")


def test_historical_odds_cleaning_rules():
    # ESPN Core: drop Live Odds, reject juice-as-spread (-110), reject MLB non-1.5 run line
    espn_items = [
        {
            "provider": {"name": "ESPN Bet - Live Odds"},
            "spread": -18.5, "overUnder": 248.5,
            "homeTeamOdds": {"moneyLine": -900}, "awayTeamOdds": {"moneyLine": 600},
        },
        {
            "provider": {"name": "DraftKings"},
            "spread": -1.5, "overUnder": 8.5,
            "homeTeamOdds": {
                "moneyLine": -135,
                "close": {"pointSpread": {"american": "+0"}, "spread": {"american": -110}, "moneyLine": {"american": -140}},
            },
            "awayTeamOdds": {
                "moneyLine": 115,
                "close": {"moneyLine": {"american": 120}},
            },
            "close": {"total": {"american": 8.5}, "over": {"american": -115}, "under": {"american": -105}},
        },
    ]
    cleaned = clean_espn_core_odds(espn_items, "mlb")
    assert cleaned is not None
    assert cleaned["provider"] == "DraftKings"
    assert cleaned["spread_home"] == -1.5  # fell back from bogus "+0" close to valid -1.5
    assert cleaned["ml_home"] == -140.0
    assert cleaned["is_closing_proxy"] is True

    # Action Network: ignore book 30 ('Open') and is_live == True
    an_game = {
        "home_team_id": 1, "away_team_id": 2, "start_time": "2026-02-01T00:00:00Z",
        "teams": [{"id": 1, "abbr": "BOS"}, {"id": 2, "abbr": "NY"}],
        "markets": {
            "30": {"event": {"moneyline": [{"side": "home", "odds": -500, "is_live": False}]}},
            "15": {"event": {
                "moneyline": [
                    {"side": "home", "odds": -180, "is_live": False},
                    {"side": "away", "odds": 155, "is_live": False},
                    {"side": "home", "odds": -999, "is_live": True},
                ],
                "spread": [
                    {"side": "home", "value": -4.5, "odds": -110, "is_live": False},
                    {"side": "away", "value": 4.5, "odds": -110, "is_live": False},
                ],
                "total": [
                    {"side": "over", "value": 225.5, "odds": -110, "is_live": False},
                    {"side": "under", "value": 225.5, "odds": -110, "is_live": False},
                ],
            }},
        },
    }
    an_c = clean_action_network_game(an_game, "nba")
    assert an_c is not None
    assert an_c["home_abbr"] == "BOS" and an_c["away_abbr"] == "NYK"
    assert an_c["ml_home"] == -180.0
    assert "30" not in an_c["per_book"]
    print("PASS test_historical_odds_cleaning_rules")


def test_end_to_end_nfl_slice():
    rep = run_nfl_backtest(seasons=(2026,), start_week=6, end_week=7, n_boot=500)
    assert rep["sport"] == "nfl"
    assert rep["n_games_total"] >= 20
    assert rep["guard_audit"]["leak_free"] is True
    assert rep["markets"]["ml"]["n_settled"] >= 20
    assert rep["markets"]["spread"]["n_settled"] >= 20
    assert rep["markets"]["total"]["n_settled"] >= 20
    # Verify JSON-serializable
    s = json.dumps(rep)
    assert len(s) > 500
    print(f"PASS test_end_to_end_nfl_slice [games={rep['n_games_total']}, ml_brier={rep['markets']['ml']['brier_model']}]")


if __name__ == "__main__":
    test_metrics_scoring_and_calibration()
    test_push_settlement_clv_and_drawdown()
    test_paired_cluster_bootstrap_and_holm()
    test_leak_guards_reject_future_and_closing_data()
    test_historical_odds_cleaning_rules()
    test_end_to_end_nfl_slice()
    print("ALL V2.1 BACKTEST TESTS PASSED")
