"""V2.5 Wave 2 Offline Regression & Verification Tests (Priorities 7-12).

Zero external network calls. Verifies:
  1. NBA injury-archive full-name normalization + B2B/rest priors & k=800
  2. NHL full-to-regulation conversion, Poisson/negative-correlation simulator & Randomized-PIT coverage
  3. MLB split & traditional doubleheader gamePk + nearest-start-time odds matching
  4. Strictly chronological zero-overlap multi-season splits (incl. NFL honest holdout label)
  5. Pure-NumPy ML challengers (C1, C2, C3b), nested CV 1-day embargo & strict promotion gate
  6. Per-market estimation variance separation, watch stake=0, EV_cons>0 gate & order-invariant proportional caps
  7. Upgraded offline mobile dashboard (<150KB, zero CDNs, consolidated ranking, separate backtest vs live)
"""
from __future__ import annotations

import re
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from backtest.historical_data import assign_v25_splits, match_mlb_an_odds, norm_team
from backtest.runner import _simulate_kelly_portfolio
from data.types import Game, MarketLine, TeamSide
from markets import kelly
from markets.discrepancy import find_discrepancies
from models.base import Projection
from models.challengers import (
    GBMLiteRegressor,
    L2LogisticChallenger,
    L2RidgeChallenger,
    chronological_inner_folds,
    evaluate_promotion_gate,
    tune_l2_logistic_cv,
    tune_l2_ridge_cv,
)
from models.distributions import load_quant_defaults
from models.simulator import (
    GameInput,
    conservative_ev_push,
    market_estimation_variance,
    nhl_full_to_reg_means,
    randomized_pit_coverage,
    simulate_game,
)
from storage import db
import dashboard as DASH


def test_nba_injury_name_normalization_and_priors() -> None:
    assert norm_team("nba", "Golden State Warriors") == "GSW"
    assert norm_team("nba", "Miami Heat") == "MIA"
    assert norm_team("nba", "LA Clippers") == "LAC"
    assert norm_team("nba", "Los Angeles Lakers") == "LAL"
    assert norm_team("nba", "San Antonio Spurs") == "SAS"
    qd = load_quant_defaults()
    assert qd["weighting"]["shrinkage_k"]["NBA_rating"]["k"] == 800
    rp = qd["weighting"]["nba_rest_priors"]
    assert rp["home_b2b"] == -1.8 and rp["away_b2b"] == -1.5
    print("PASS test_nba_injury_name_normalization_and_priors")


def test_nhl_regulation_conversion_and_randomized_pit() -> None:
    mh_r, ma_r = nhl_full_to_reg_means(3.3, 2.9, e2=0.22, e3=0.02)
    assert mh_r + ma_r < 6.2 - 0.15, f"Expected regulation total below full-game 6.2, got {mh_r + ma_r}"
    # Simulate 200 synthetic games from calibrated NHL simulator and check Randomized PIT ~ 50%/80%
    rng = np.random.default_rng(123)
    draws_m, draws_t, act_m, act_t = [], [], [], []
    for i in range(200):
        sr = simulate_game(GameInput(
            sport="NHL", game_id=f"nhl_pit_{i}", proj_margin_home=0.2, proj_total=6.1,
            n_sims=2000, is_full_game_total=True,
        ))
        assert abs(sr.total.mean() - 6.1) < 0.12, f"NHL double-counted total: {sr.total.mean()}"
        assert sr.meta["rho_ha"] == -0.10
        idx = int(rng.integers(0, len(sr.margin)))
        draws_m.append(sr.margin)
        draws_t.append(sr.total)
        act_m.append(float(sr.margin[idx]))
        act_t.append(float(sr.total[idx]))
    pit_m = randomized_pit_coverage(act_m, draws_m, seed=7)
    pit_t = randomized_pit_coverage(act_t, draws_t, seed=8)
    assert 0.42 <= pit_m["levels"]["50%"]["randomized_pit_coverage"] <= 0.58
    assert 0.73 <= pit_m["levels"]["80%"]["randomized_pit_coverage"] <= 0.87
    assert 0.42 <= pit_t["levels"]["50%"]["randomized_pit_coverage"] <= 0.58
    assert 0.73 <= pit_t["levels"]["80%"]["randomized_pit_coverage"] <= 0.87
    print("PASS test_nhl_regulation_conversion_and_randomized_pit")


def test_mlb_doubleheader_gamepk_matching() -> None:
    # Split DH (S) + Traditional DH (Y with +5m placeholder TBD on game 2)
    mlb_df = pd.DataFrame([
        {"game_id": "823613", "game_date": "2026-06-24", "away_abbr": "CHC", "home_abbr": "NYM",
         "scheduled_start_utc": "2026-06-24T17:10:00Z", "double_header": "S", "game_number": 1, "start_time_tbd": False},
        {"game_id": "823611", "game_date": "2026-06-24", "away_abbr": "CHC", "home_abbr": "NYM",
         "scheduled_start_utc": "2026-06-24T23:10:00Z", "double_header": "S", "game_number": 2, "start_time_tbd": False},
        {"game_id": "823491", "game_date": "2026-09-25", "away_abbr": "BAL", "home_abbr": "NYY",
         "scheduled_start_utc": "2026-09-25T20:05:00Z", "double_header": "Y", "game_number": 1, "start_time_tbd": False},
        {"game_id": "823489", "game_date": "2026-09-25", "away_abbr": "BAL", "home_abbr": "NYY",
         "scheduled_start_utc": "2026-09-25T20:10:00Z", "double_header": "Y", "game_number": 2, "start_time_tbd": True},
    ])
    an_by_date = {
        "2026-06-24": [
            {"away_abbr": "CHC", "home_abbr": "NYM", "start_time": "2026-06-24T17:10:00Z", "ml_home": -120},
            {"away_abbr": "CHC", "home_abbr": "NYM", "start_time": "2026-06-24T23:10:00Z", "ml_home": +105},
        ],
        "2026-09-25": [
            {"away_abbr": "BAL", "home_abbr": "NYY", "start_time": "2026-09-25T20:05:00Z", "ml_home": -150},
            {"away_abbr": "BAL", "home_abbr": "NYY", "start_time": "2026-09-25T23:30:00Z", "ml_home": -115},
        ],
    }
    m = match_mlb_an_odds(mlb_df, an_by_date)
    assert len(m) == 4
    assert m["823613"]["ml_home"] == -120 and m["823611"]["ml_home"] == +105
    assert m["823491"]["ml_home"] == -150 and m["823489"]["ml_home"] == -115
    print("PASS test_mlb_doubleheader_gamepk_matching")


def test_v25_chronological_splits_zero_overlap() -> None:
    nba_df = pd.DataFrame([
        {"game_date": "2022-11-01"}, {"game_date": "2024-11-01"},
        {"game_date": "2025-11-15"}, {"game_date": "2026-02-01"}, {"game_date": "2026-04-01"},
    ])
    s_nba = assign_v25_splits(nba_df, "nba")
    assert list(s_nba["split"]) == ["train", "tune", "calib", "consumed_dev_val", "untouched_test"]
    assert list(s_nba["consumed_dev_val"]) == [False, False, False, True, False]

    nfl_df = pd.DataFrame([
        {"game_date": "2020-10-01", "season": 2020, "week": 4, "game_type": "REG"},
        {"game_date": "2023-10-01", "season": 2023, "week": 4, "game_type": "REG"},
        {"game_date": "2024-10-01", "season": 2024, "week": 4, "game_type": "REG"},
        {"game_date": "2025-11-01", "season": 2025, "week": 9, "game_type": "REG"},
        {"game_date": "2025-12-28", "season": 2025, "week": 17, "game_type": "REG"},
        {"game_date": "2026-12-27", "season": 2026, "week": 16, "game_type": "REG"},
    ])
    s_nfl = assign_v25_splits(nfl_df, "nfl")
    assert list(s_nfl["split"]) == [
        "train", "tune", "calib", "consumed_dev_val", "historical_holdout_not_prospective", "untouched_test"
    ]
    print("PASS test_v25_chronological_splits_zero_overlap")


def test_pure_numpy_challengers_nested_cv_and_gate() -> None:
    rng = np.random.default_rng(42)
    n = 240
    X = rng.normal(0, 1, size=(n, 4))
    y_m = 1.8 * X[:, 0] - 1.2 * X[:, 1] + 0.5 * X[:, 2] + rng.normal(0, 2.5, n)
    y_b = (y_m > 0).astype(float)
    dates = [f"2025-{(i // 28) + 1:02d}-{(i % 28) + 1:02d}" for i in range(n)]

    # Verify strict 1-day embargo in chronological inner CV
    folds = chronological_inner_folds(dates, n_folds=3, embargo_days=1)
    assert len(folds) == 3
    for tr_i, va_i in folds:
        max_tr = max(dates[k] for k in tr_i)
        min_va = min(dates[k] for k in va_i)
        assert max_tr < min_va, f"Embargo violated: {max_tr} >= {min_va}"

    cv1 = tune_l2_logistic_cv(X, y_b, dates)
    cv2 = tune_l2_ridge_cv(X, y_m, dates)
    c1 = L2LogisticChallenger(lam=cv1["best_lam"]).fit(X[:160], y_b[:160])
    c2 = L2RidgeChallenger(lam=cv2["best_lam"]).fit(X[:160], y_m[:160])
    assert c1.n_iter_ <= 50 and c2.df_eff_ > 1.0 and c2.sigma_resid_ > 0.5

    gbm = GBMLiteRegressor(max_rounds=30, min_leaf=15, patience=5)
    gbm.fit(X[:120], y_m[:120] - c2.predict(X[:120]), X[120:160], y_m[120:160] - c2.predict(X[120:160]))
    assert 0 <= gbm.best_rounds_ <= 30

    # Promotion gate must reject redundant challenger (corr > 0.95) with w_C == 0.0
    pA = np.clip(0.5 + 0.12 * X[160:, 0], 0.05, 0.95)
    pB = np.clip(0.5 + 0.11 * X[160:, 0], 0.05, 0.95)
    gate_red = evaluate_promotion_gate(y_b[160:], dates[160:], pA, pB, pA, n_boot=500)
    assert gate_red["promoted"] is False and gate_red["w_C"] == 0.0
    assert gate_red["gates"]["error_corr"] is False
    print("PASS test_pure_numpy_challengers_nested_cv_and_gate")


def test_per_market_uncertainty_and_order_invariant_caps() -> None:
    v_ml = market_estimation_variance("nba", "moneyline", 6.0, 226.0, v_epi=0.001)
    v_sp = market_estimation_variance("nba", "spread", 6.0, 226.0, line=-5.5, v_epi=0.0004)
    v_tot = market_estimation_variance("nba", "total", 6.0, 226.0, line=225.5, v_epi=0.0002)
    assert v_ml["var_p"] != v_sp["var_p"] and v_sp["var_p"] != v_tot["var_p"]

    # Conservative EV lowers EV under positive estimation variance
    cev = conservative_ev_push(0.55, 0.0, 0.45, 1.9091, var_p=0.001, z=1.0)
    assert cev["ev_conservative"] < (0.55 * 0.9091 - 0.45)

    # Watch tier must get stake_fraction == 0.0
    g = Game(
        sport="nba", event_id="watch_zero",
        home=TeamSide("BOS", "BOS", "Boston"), away=TeamSide("LAL", "LAL", "Los Angeles"),
        start_utc=datetime(2026, 12, 25, 22, 0, tzinfo=timezone.utc),
        lines=[MarketLine(book=b, ml_home=-110, ml_away=-110) for b in ("draftkings", "fanduel", "betmgm")],
    )
    p = Projection(sport="nba", event_id="watch_zero", model_name="t", proj_margin_home=5.0, proj_total=225.0, home_win_prob=0.68)
    alerts = [a for a in find_discrepancies(g, p) if a.tier == "watch"]
    assert all(a.stake_fraction == 0.0 for a in alerts)

    # Order-invariant proportional day capping in _simulate_kelly_portfolio
    bets = [
        {"date": "2026-10-10", "game_id": f"g{i}", "market": "spread", "tier": "actionable",
         "p_win": 0.58, "p_loss": 0.42, "american_odds": -110, "profit": 0.9091 if i % 2 == 0 else -1.0}
        for i in range(14)
    ]
    p_fwd = _simulate_kelly_portfolio(bets)
    p_rev = _simulate_kelly_portfolio(list(reversed(bets)))
    assert abs(p_fwd["total_return"] - p_rev["total_return"]) < 1e-10, f"Order dependent! {p_fwd} vs {p_rev}"
    print("PASS test_per_market_uncertainty_and_order_invariant_caps")


def test_upgraded_dashboard_size_and_zero_cdn() -> None:
    with tempfile.TemporaryDirectory() as td:
        con = db.connect(Path(td) / "dash_w2.db")
        db.migrate_schema_v4(con)
        d = DASH.build_dashboard("2026-12-25", ["nfl", "nba"], 1, con=con)
        con.close()
        assert "consolidated_discrepancies" in d
        assert "paper_positions_history" in d
        assert "historical_backtest" in d
        assert d["meta"]["dashboard_revision"] == "v2.5-wave2"
        html_str = DASH.render_html(d)
        assert len(html_str.encode("utf-8")) < 150 * 1024
        urls = re.findall(r'https?://[^\s"\x27<>]+', html_str)
        assert len(urls) == 0, f"Found external URLs in offline dashboard: {urls[:3]}"
    print("PASS test_upgraded_dashboard_size_and_zero_cdn")


def main() -> None:
    for fn in (
        test_nba_injury_name_normalization_and_priors,
        test_nhl_regulation_conversion_and_randomized_pit,
        test_mlb_doubleheader_gamepk_matching,
        test_v25_chronological_splits_zero_overlap,
        test_pure_numpy_challengers_nested_cv_and_gate,
        test_per_market_uncertainty_and_order_invariant_caps,
        test_upgraded_dashboard_size_and_zero_cdn,
    ):
        fn()
    print("ALL 7 V2.5 WAVE 2 TESTS PASSED")


if __name__ == "__main__":
    main()
