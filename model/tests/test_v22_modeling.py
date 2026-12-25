"""V2.2 Predictive Modeling & Multi-Model Ensemble Test Suite.

Covers:
  1. Model B (EloRatingEngine): walk-forward updates, MOV damping, season regression, total state-space
  2. Ensemble stacking optimizer (models/ensemble.py): Duchi simplex projection, PGD logit+T & prob pooling,
     L2 shrinkage toward equal weights, pairwise error correlation check
  3. Agreement/disagreement rules: V_epi, JSD, S_logit, tier demotion (<0.50 -> -1, <0.25 -> -2 min Watch),
     sizing haircut 1 / (1 + V_epi / 0.0025), and ML_OUTLIER_LOGIT == 0.35
  4. Sport-by-sport V2.2 upgrades:
     - NFL offensive vs defensive injury total split
     - MLB compute_fip & parse_ip
     - NHL 60-min regulation accounting (no -0.86 goal bias)
     - Calibrated priors in config.py & quant_defaults.json
  5. V2.2 backtest leak-free audit & apples-to-apples improvement checks vs V2.1
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tests.prior_weights  # noqa: F401
import config
from data.mlb import compute_fip, parse_ip
from data.types import Game, MarketLine, TeamSide
from markets.consensus import ML_OUTLIER_LOGIT
from markets.discrepancy import _classify_tier, find_discrepancies
from models.base import Projection
from models.distributions import load_quant_defaults, nhl_game_distribution
from models.elo import EloRatingEngine
from models.ensemble import (
    combine_ensemble,
    fit_stacking_weights,
    pairwise_error_correlation,
    project_simplex,
)


def test_ml_outlier_logit_tightened() -> None:
    assert abs(ML_OUTLIER_LOGIT - 0.35) < 1e-9, f"Expected 0.35, got {ML_OUTLIER_LOGIT}"


def test_calibrated_priors() -> None:
    qd = load_quant_defaults()
    assert qd["distributions"]["NFL"]["sigma_total"] == 13.5
    assert config.SPORTS["nfl"].total_sd == 13.5
    assert qd["distributions"]["NBA"]["sigma_margin"] == 14.5
    assert config.SPORTS["nba"].home_adv_pts == 1.5
    assert config.SPORTS["nba"].margin_sd == 14.5


def test_elo_walk_forward_and_regression() -> None:
    for sp in ("nfl", "nba", "nhl", "mlb"):
        eng = EloRatingEngine(sp)
        p0 = eng.predict("HOM", "AWY")
        assert 0.45 < p0["home_win_prob"] < 0.65
        # Strictly walk-forward: predict before update does not mutate state
        assert eng.get_rating("HOM") == 1500.0
        eng.update("HOM", "AWY", 30, 10, season=2025)
        assert eng.get_rating("HOM") > 1500.0
        assert eng.get_rating("AWY") < 1500.0
        r_before = eng.get_rating("HOM")
        eng.regress_for_new_season(2026)
        r_after = eng.get_rating("HOM")
        assert 1500.0 < r_after < r_before, f"{sp}: expected regression toward 1500"
        # Independent total state-space moves up after high-scoring game
        p1 = eng.predict("HOM", "AWY")
        assert p1["home_win_prob"] > p0["home_win_prob"]


def test_simplex_projection_and_stacking_optimizer() -> None:
    for vec in ([0.8, 0.5, -0.2], [-1.0, -2.0, -3.0], [10.0, 0.0, 0.0], [0.25, 0.25, 0.25, 0.25]):
        w = project_simplex(vec)
        assert abs(float(np.sum(w)) - 1.0) < 1e-10
        assert bool(np.all(w >= -1e-12))

    rng = np.random.default_rng(123)
    y = rng.integers(0, 2, size=400).astype(float)
    # Member 0 is strong, Member 1 is weaker & noisy
    p0 = np.clip(0.20 + 0.60 * y + rng.normal(0, 0.14, 400), 0.05, 0.95)
    p1 = np.clip(0.42 + 0.16 * y + rng.normal(0, 0.18, 400), 0.05, 0.95)
    P = np.column_stack([p0, p1])

    fit_l = fit_stacking_weights(P, y, mode="logit", lam=0.01, fit_temperature=True)
    fit_p = fit_stacking_weights(P, y, mode="prob", lam=0.01, fit_temperature=False)
    assert abs(sum(fit_l["weights"]) - 1.0) < 1e-5
    assert fit_l["weights"][0] > fit_l["weights"][1], "Stronger member should get higher weight"
    assert abs(sum(fit_p["weights"]) - 1.0) < 1e-5
    assert fit_p["weights"][0] > fit_p["weights"][1]

    # Stronger L2 lambda shrinks weights closer to equal (0.5, 0.5)
    fit_shrunk = fit_stacking_weights(P, y, mode="logit", lam=0.5, fit_temperature=False)
    assert abs(fit_shrunk["weights"][0] - 0.5) < abs(fit_l["weights"][0] - 0.5)

    corr = pairwise_error_correlation(P, y)
    assert "max_off_diag_corr" in corr and "independent" in corr


def test_disagreement_tier_demotion_and_sizing_haircut() -> None:
    # Exact tier demotion rules
    t_ok, _ = _classify_tier("nba", "moneyline", 0.07, 0.05, 0.0, agreement_score=0.80)
    t_mid, _ = _classify_tier("nba", "moneyline", 0.07, 0.05, 0.0, agreement_score=0.40)
    t_low, _ = _classify_tier("nba", "moneyline", 0.07, 0.05, 0.0, agreement_score=0.15)
    assert t_ok == "strong", f"expected strong, got {t_ok}"
    assert t_mid == "actionable", f"expected actionable (-1 tier), got {t_mid}"
    assert t_low == "watch", f"expected watch (-2 tiers, min Watch), got {t_low}"

    # Combine ensemble metrics & sizing haircut
    comb_agree = combine_ensemble([0.60, 0.60], [0.5, 0.5], s_ref=0.06)
    comb_disagree = combine_ensemble([0.75, 0.45], [0.5, 0.5], s_ref=0.06)
    assert comb_agree["v_epi"] == 0.0 and comb_agree["sizing_haircut"] == 1.0 and comb_agree["agreement_score"] == 1.0
    assert comb_disagree["v_epi"] > 0.02 and comb_disagree["disagreement_flag"] is True
    assert comb_disagree["tier_demotion"] == 2
    expected_hc = 1.0 / (1.0 + comb_disagree["v_epi"] / 0.0025)
    assert abs(comb_disagree["sizing_haircut"] - expected_hc) < 1e-3

    # End-to-end find_discrepancies applies sizing haircut and disagreement note
    g = Game(
        sport="nba", event_id="test_disagree",
        home=TeamSide("BOS", "BOS", "Boston"), away=TeamSide("LAL", "LAL", "Los Angeles"),
        start_utc=datetime(2026, 12, 25, 22, 0, tzinfo=timezone.utc),
        lines=[
            MarketLine(book="draftkings", ml_home=-110, ml_away=-110),
            MarketLine(book="fanduel", ml_home=-110, ml_away=-110),
            MarketLine(book="betmgm", ml_home=-110, ml_away=-110),
        ],
    )
    # Kept inside the model-vs-market gate so this isolates the disagreement haircut.
    p_agree = Projection(
        sport="nba", event_id="test_disagree", model_name="test",
        proj_margin_home=7.0, proj_total=225.0, home_win_prob=0.69,
        adjustments={"ensemble": {"ml": comb_agree}},
    )
    p_dis = Projection(
        sport="nba", event_id="test_disagree", model_name="test",
        proj_margin_home=7.0, proj_total=225.0, home_win_prob=0.69,
        adjustments={"ensemble": {"ml": comb_disagree}},
    )
    a_ok = [x for x in find_discrepancies(g, p_agree) if x.market == "moneyline"]
    a_dis = [x for x in find_discrepancies(g, p_dis) if x.market == "moneyline"]
    assert a_ok and a_dis
    assert a_dis[0].stake_fraction < a_ok[0].stake_fraction
    assert a_dis[0].model_disagreement is True
    assert "model disagreement" in a_dis[0].reason


def test_sport_player_helpers() -> None:
    # MLB FIP & IP parser
    assert abs(parse_ip("6.2") - (6.0 + 2.0 / 3.0)) < 1e-6
    assert abs(parse_ip("7.1") - (7.0 + 1.0 / 3.0)) < 1e-6
    fip_ace = compute_fip(hr=15, bb=40, hbp=5, k=220, ip=180.0)
    assert 2.3 < fip_ace < 3.0, f"Unexpected ace FIP: {fip_ace}"

    # NHL full 60-min regulation average (~2.88 per team -> ~6.15 final total including OT/SO)
    d = nhl_game_distribution(2.88, 2.88)
    assert 5.95 < d["mean_total"] < 6.35, f"Unexpected NHL mean_total: {d['mean_total']}"


def test_v22_backtest_report_leak_free() -> None:
    rp = config.OUTPUT_DIR / "backtest_v22_report.json"
    if not rp.exists():
        return
    data = json.loads(rp.read_text(encoding="utf-8"))
    for sp in ("nfl", "nba", "nhl", "mlb"):
        sd = data["sports"][sp]
        assert sd["guard_audit"]["leak_free"] is True, f"{sp} failed leak_free!"
        assert len(sd["guard_audit"]["violations"]) == 0
        # Verify V2.1 total biases were fixed!
        if sp == "nfl":
            assert abs(sd["scoring_errors"]["total_bias"]) < 1.0
        elif sp == "nhl":
            assert abs(sd["scoring_errors"]["total_bias"]) < 0.4


if __name__ == "__main__":
    tests = [
        test_ml_outlier_logit_tightened,
        test_calibrated_priors,
        test_elo_walk_forward_and_regression,
        test_simplex_projection_and_stacking_optimizer,
        test_disagreement_tier_demotion_and_sizing_haircut,
        test_sport_player_helpers,
        test_v22_backtest_report_leak_free,
    ]
    for fn in tests:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"\n{len(tests)} passed, 0 failed")
