"""V2.5 Wave 2 Multi-Season Walk-Forward Validation, ML Challengers & Untouched Final Test.

Strict discipline (V25_DIRECTIVE.md Priorities 7-10 & v25_quant_wave2_spec.md):
  1. Strictly chronological, zero-overlap splits (train -> tune -> calib -> consumed_dev_val -> untouched_test).
  2. Freeze ALL hyperparameters, stacking weights, and challenger parameters on train/tune/calib
     and record freeze_timestamp_utc BEFORE evaluating untouched_test ONCE.
  3. NFL 2025 W16-18 + playoffs is explicitly labeled 'historical_holdout_not_prospective'
     (never called an untouched prospective test); 2026 W16-18 + playoffs is forward-only.
  4. NBA injury-archive join fixed via norm_team('nba', ...) + game_id with 240-min redistribution;
     explicitly measures before vs after injury-join Brier and asserts n_matched_injury_games > 0.
  5. NHL calibrated simulator (60-min regulation conversion, Poisson alpha=1e5, rho_ha=-0.10,
     e2=0.22, e3=0.02) evaluated via Randomized-PIT 50%/80% coverage.
  6. Pure-NumPy market-independent ML challengers (C1 L2 Logistic, C2 L2 Ridge, C3a Interaction Ridge,
     C3b GBM-Lite) tuned via 3-fold expanding inner CV with 1-day embargo and gated via B=10,000
     paired cluster-by-date bootstrap (w_C = 0 shadow-only if any gate fails).
  7. Per-market probability estimation variance Var(p_hat_k), h_agree=1.0, EV_cons > 0 gate,
     watch tier stake = 0.0, and order-invariant proportional day/game cap scaling.
"""
from __future__ import annotations

import json
import math
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

import config
from backtest.historical_data import (
    fetch_action_network_dates,
    fetch_action_network_games_by_date,
    load_multiseason_mlb,
    load_multiseason_nba,
    load_multiseason_nfl,
    load_multiseason_nhl,
    match_mlb_an_odds,
    norm_team,
)
from backtest.metrics import (
    american_to_decimal,
    brier_score,
    brier_skill_score,
    compute_clv,
    ece_and_reliability,
    equity_and_drawdown,
    log_loss,
    log_loss_skill,
    paired_cluster_bootstrap,
    scoring_errors,
    settle_bet_profit,
)
from data import advanced
from markets.odds import devig_power
from models.adjustments import injury_miss_prob
from models.challengers import (
    GBMLiteRegressor,
    L2LogisticChallenger,
    L2RidgeChallenger,
    evaluate_promotion_gate,
    tune_l2_logistic_cv,
    tune_l2_ridge_cv,
)
from models.distributions import (
    conditional_win_prob,
    game_pmfs,
    market_anchor_logit,
    settle_moneyline as pmf_settle_ml,
    settle_spread as pmf_settle_spread,
    settle_total as pmf_settle_total,
    shrinkage,
)
from models.elo import EloRatingEngine
from models.ensemble import combine_ensemble, fit_stacking_weights
from models.simulator import (
    GameInput,
    apply_exposure_caps,
    conservative_ev_push,
    market_estimation_variance,
    randomized_pit_coverage,
    simulate_game,
    uncertainty_kelly,
)
from storage import db


REPORT_PATH = config.OUTPUT_DIR / "backtest_v25_report.json"


# ---------------------------------------------------------------------------
# Shared Helpers: Market Odds Extraction, Settlement & Fair Proportional Portfolio
# ---------------------------------------------------------------------------
def _devig_pair(p1: float | None, p2: float | None) -> tuple[float, float] | None:
    if p1 is None or p2 is None or p1 == 0 or p2 == 0:
        return None
    try:
        q1 = 1.0 / american_to_decimal(float(p1))
        q2 = 1.0 / american_to_decimal(float(p2))
        res = devig_power([q1, q2])
        if isinstance(res, dict):
            probs = res.get("probs") or res.get("fair_probs")
            return float(probs[0]), float(probs[1])
        return float(res[0]), float(res[1])
    except Exception:
        return None


def _tier_for(sport: str, market: str, ev: float, prob_edge: float) -> str:
    if ev <= 0 or prob_edge <= 0:
        return "none"
    max_edge = 0.15 if market == "moneyline" else 0.12
    if prob_edge > max_edge or ev > 0.25:
        return "suspect"
    if ev >= 0.05 and prob_edge >= 0.03:
        return "strong"
    if ev >= 0.03 and prob_edge >= 0.02:
        return "actionable"
    if ev >= 0.015 and prob_edge >= 0.01:
        return "watch"
    return "none"


def _simulate_v25_portfolio(
    bets: list[dict[str, Any]],
    *,
    per_bet_cap: float = 0.01,
    per_game_cap: float = 0.015,
    per_day_cap: float = 0.05,
    kelly_mult: float = 0.25,
    reverse_input_check: bool = False,
) -> dict[str, Any]:
    """Order-invariant proportional Uncertainty-Kelly portfolio (watch stake = 0, EV_cons > 0)."""
    def _run(items: list[dict[str, Any]]) -> dict[str, Any]:
        by_date: dict[str, list[dict[str, Any]]] = {}
        for b in items:
            by_date.setdefault(str(b["date"]), []).append(b)
        bankroll = 1.0
        stakes, rets, dates = [], [], []
        n_watch_zeroed = 0
        n_ev_cons_zeroed = 0
        for d in sorted(by_date.keys()):
            day_bets = by_date[d]
            raw_fracs = []
            for b in day_bets:
                tier = b.get("tier", "none")
                if tier in ("watch", "suspect", "none"):
                    if tier == "watch":
                        n_watch_zeroed += 1
                    raw_fracs.append(0.0)
                    continue
                if float(b.get("ev_conservative", -1.0)) <= 0.0:
                    n_ev_cons_zeroed += 1
                    raw_fracs.append(0.0)
                    continue
                uk = uncertainty_kelly(
                    p_win=float(b["p_win"]),
                    p_push=float(b["p_push"]),
                    p_loss=float(b["p_loss"]),
                    decimal_odds=american_to_decimal(float(b["american_odds"])),
                    var_p=float(b["var_p"]),
                    c=1.0,
                    h_agree=1.0,  # No double-penalization!
                    kappa=kelly_mult,
                    cap_bet=per_bet_cap,
                    suspect=False,
                )
                raw_fracs.append(uk.stake)
            gids = [str(b["game_id"]) for b in day_bets]
            capped = apply_exposure_caps(raw_fracs, gids, cap_game=per_game_cap, cap_day=per_day_cap)
            day_pnl = 0.0
            for b, frac in zip(day_bets, capped):
                if frac <= 1e-12:
                    continue
                st = bankroll * frac
                day_pnl += st * float(b["profit"])
                stakes.append(st)
                rets.append(float(b["profit"]))
                dates.append(d)
            bankroll = max(1e-6, bankroll + day_pnl)
        eq = equity_and_drawdown(rets, dates=dates, stakes=stakes, start_bankroll=1.0, flat_units=False)
        eq["n_staked_bets"] = len(stakes)
        eq["n_watch_zeroed"] = n_watch_zeroed
        eq["n_ev_cons_zeroed"] = n_ev_cons_zeroed
        return eq

    fwd = _run(bets)
    if reverse_input_check:
        rev = _run(list(reversed(bets)))
        fwd["order_invariant_check"] = {
            "roi_fwd": round(float(fwd.get("total_return", 0.0)), 6),
            "roi_rev": round(float(rev.get("total_return", 0.0)), 6),
            "max_abs_diff": round(abs(float(fwd.get("total_return", 0.0)) - float(rev.get("total_return", 0.0))), 10),
            "passed": abs(float(fwd.get("total_return", 0.0)) - float(rev.get("total_return", 0.0))) < 1e-8,
        }
    return fwd


def _eval_split_records(records: list[dict[str, Any]], *, n_boot: int = 5000, seed: int = 42) -> dict[str, Any]:
    """Summarize ML, spread, total Brier/LL vs close proxy + scoring errors + portfolio."""
    if not records:
        return {"n_games": 0}
    out: dict[str, Any] = {
        "n_games": len(records),
        "n_with_odds": sum(1 for r in records if r.get("has_odds")),
    }
    for mkt in ("ml", "spread", "total"):
        sub = [r for r in records if r.get(f"p_{mkt}") is not None and not r.get(f"push_{mkt}", False)]
        if not sub:
            out[mkt] = {"n": 0}
            continue
        pm = np.array([r[f"p_{mkt}"] for r in sub], float)
        y = np.array([r[f"y_{mkt}"] for r in sub], float)
        bs_m = brier_score(pm, y)
        ll_m = log_loss(pm, y)
        cal = ece_and_reliability(pm, y)
        m_dict: dict[str, Any] = {
            "n": len(sub),
            "brier": round(bs_m, 5),
            "log_loss": round(ll_m, 5),
            "ece": round(float(cal["ece"]), 5),
            "cal_slope": round(float(cal["calibration_slope"]), 4) if cal.get("calibration_slope") is not None else None,
        }
        sub_c = [r for r in sub if r.get(f"pc_{mkt}") is not None]
        if len(sub_c) >= 10:
            pmc = np.array([r[f"p_{mkt}"] for r in sub_c], float)
            pc = np.array([r[f"pc_{mkt}"] for r in sub_c], float)
            yc = np.array([r[f"y_{mkt}"] for r in sub_c], float)
            dc = [r["date"] for r in sub_c]
            bs_mc = brier_score(pmc, yc)
            bs_cc = brier_score(pc, yc)
            ll_mc = log_loss(pmc, yc)
            ll_cc = log_loss(pc, yc)
            boot = paired_cluster_bootstrap((pmc - yc) ** 2 - (pc - yc) ** 2, dc, n_boot=n_boot, seed=seed, alternative="less")
            m_dict.update({
                "n_vs_close": len(sub_c),
                "brier_vs_close_model": round(bs_mc, 5),
                "brier_close_proxy": round(bs_cc, 5),
                "delta_brier_vs_close": round(bs_mc - bs_cc, 5),
                "ll_vs_close_model": round(ll_mc, 5),
                "ll_close_proxy": round(ll_cc, 5),
                "delta_ll_vs_close": round(ll_mc - ll_cc, 5),
                "bss_vs_close": round(brier_skill_score(bs_mc, bs_cc), 5),
                "p_brier_beat_close": round(float(boot["p_value"]), 4),
            })
        out[mkt] = m_dict

    act_m = [r["act_margin"] for r in records]
    pred_m = [r["bm"] for r in records]
    act_t = [r["act_total"] for r in records]
    pred_t = [r["bt"] for r in records]
    out["scoring"] = scoring_errors(pred_m, act_m, pred_t, act_t)

    all_bets = [b for r in records for b in (r.get("bets") or [])]
    if all_bets:
        non_watch = [b for b in all_bets if b["tier"] in ("actionable", "strong")]
        watch_b = [b for b in all_bets if b["tier"] == "watch"]
        out["portfolio"] = {
            "n_total_signals": len(all_bets),
            "n_watch_signals": len(watch_b),
            "n_actionable_strong": len(non_watch),
            "flat_roi_actionable_strong_pct": round(100.0 * float(np.mean([b["profit"] for b in non_watch])), 2) if non_watch else 0.0,
            "flat_roi_watch_pct": round(100.0 * float(np.mean([b["profit"] for b in watch_b])), 2) if watch_b else 0.0,
            "uncertainty_kelly_proportional": _simulate_v25_portfolio(all_bets, reverse_input_check=True),
        }
    return out


def _build_bets_for_game(
    sport: str,
    gid: str,
    gdate: str,
    bm: float,
    bt: float,
    p_ml_h: float,
    p_sp_h: float | None,
    p_sp_push: float,
    p_tot_o: float | None,
    p_tot_push: float,
    ve_ml: float,
    ve_sp: float,
    ve_tot: float,
    odds: dict[str, Any],
    act_m: float,
    act_t: float,
) -> list[dict[str, Any]]:
    """Build per-market Uncertainty-Kelly bet records (separate Var(p_hat_k) per market!)."""
    bets: list[dict[str, Any]] = []
    # ML
    ml_h, ml_a = odds.get("ml_home"), odds.get("ml_away")
    dv_ml = _devig_pair(ml_h, ml_a)
    if dv_ml is not None:
        pc_h, pc_a = dv_ml
        mev_ml = market_estimation_variance(sport, "moneyline", bm, bt, v_epi=ve_ml)
        for is_h, p_raw, pc, price in ((True, p_ml_h, pc_h, ml_h), (False, 1.0 - p_ml_h, pc_a, ml_a)):
            p_blend = float(market_anchor_logit(p_raw, pc, sport, "moneyline")[0])
            dec = american_to_decimal(float(price))
            ev = p_blend * (dec - 1.0) - (1.0 - p_blend)
            pe = p_blend - pc
            tier = _tier_for(sport, "moneyline", ev, pe)
            if tier in ("watch", "actionable", "strong"):
                cev = conservative_ev_push(p_blend, 0.0, 1.0 - p_blend, dec, mev_ml["var_p"], z=1.0)
                if act_m == 0:
                    outcome = "push"
                else:
                    won = (act_m > 0) if is_h else (act_m < 0)
                    outcome = "win" if won else "loss"
                bets.append({
                    "date": gdate, "game_id": gid, "market": "moneyline", "side": "home" if is_h else "away",
                    "tier": tier, "p_win": p_blend, "p_push": 0.0, "p_loss": 1.0 - p_blend,
                    "american_odds": float(price), "ev": ev, "ev_conservative": cev["ev_conservative"],
                    "var_p": mev_ml["var_p"], "profit": settle_bet_profit(outcome, dec),
                })

    # Spread
    sp_line = odds.get("spread_home")
    sp_ho, sp_ao = odds.get("spread_home_odds"), odds.get("spread_away_odds")
    dv_sp = _devig_pair(sp_ho, sp_ao)
    if sp_line is not None and dv_sp is not None and p_sp_h is not None:
        pc_h, pc_a = dv_sp
        mev_sp = market_estimation_variance(sport, "spread", bm, bt, line=float(sp_line), v_epi=ve_sp)
        for is_h, p_raw, pc, price in ((True, p_sp_h, pc_h, sp_ho), (False, 1.0 - p_sp_h, pc_a, sp_ao)):
            p_blend = float(market_anchor_logit(p_raw, pc, sport, "spread")[0])
            p_w = p_blend * (1.0 - p_sp_push)
            p_l = (1.0 - p_blend) * (1.0 - p_sp_push)
            dec = american_to_decimal(float(price))
            ev = p_w * (dec - 1.0) - p_l
            pe = p_blend - pc
            tier = _tier_for(sport, "spread", ev, pe)
            if tier in ("watch", "actionable", "strong"):
                cev = conservative_ev_push(p_w, p_sp_push, p_l, dec, mev_sp["var_p"], z=1.0)
                diff = act_m + float(sp_line)
                if abs(diff) < 1e-9:
                    outcome = "push"
                else:
                    won = (diff > 0) if is_h else (diff < 0)
                    outcome = "win" if won else "loss"
                bets.append({
                    "date": gdate, "game_id": gid, "market": "spread", "side": "home" if is_h else "away",
                    "tier": tier, "p_win": p_w, "p_push": p_sp_push, "p_loss": p_l,
                    "american_odds": float(price), "ev": ev, "ev_conservative": cev["ev_conservative"],
                    "var_p": mev_sp["var_p"], "profit": settle_bet_profit(outcome, dec),
                })

    # Total
    t_line = odds.get("total")
    t_oo, t_uo = odds.get("over_odds"), odds.get("under_odds")
    dv_t = _devig_pair(t_oo, t_uo)
    if t_line is not None and dv_t is not None and p_tot_o is not None:
        pc_o, pc_u = dv_t
        mev_t = market_estimation_variance(sport, "total", bm, bt, line=float(t_line), v_epi=ve_tot)
        for is_o, p_raw, pc, price in ((True, p_tot_o, pc_o, t_oo), (False, 1.0 - p_tot_o, pc_u, t_uo)):
            p_blend = float(market_anchor_logit(p_raw, pc, sport, "total")[0])
            p_w = p_blend * (1.0 - p_tot_push)
            p_l = (1.0 - p_blend) * (1.0 - p_tot_push)
            dec = american_to_decimal(float(price))
            ev = p_w * (dec - 1.0) - p_l
            pe = p_blend - pc
            tier = _tier_for(sport, "total", ev, pe)
            if tier in ("watch", "actionable", "strong"):
                cev = conservative_ev_push(p_w, p_tot_push, p_l, dec, mev_t["var_p"], z=1.0)
                diff = act_t - float(t_line)
                if abs(diff) < 1e-9:
                    outcome = "push"
                else:
                    won = (diff > 0) if is_o else (diff < 0)
                    outcome = "win" if won else "loss"
                bets.append({
                    "date": gdate, "game_id": gid, "market": "total", "side": "over" if is_o else "under",
                    "tier": tier, "p_win": p_w, "p_push": p_tot_push, "p_loss": p_l,
                    "american_odds": float(price), "ev": ev, "ev_conservative": cev["ev_conservative"],
                    "var_p": mev_t["var_p"], "profit": settle_bet_profit(outcome, dec),
                })
    return bets


def _run_challengers_for_sport(
    sport: str,
    rows: list[dict[str, Any]],
    test_split_name: str = "untouched_test",
) -> dict[str, Any]:
    """Run C1 (L2 Logistic), C2 (L2 Ridge), C3a (Interaction Ridge), C3b (GBM-Lite) with nested CV + strict promotion gate."""
    tr = [r for r in rows if r["split"] in ("train", "tune") and r.get("features") is not None]
    cal = [r for r in rows if r["split"] == "calib" and r.get("features") is not None]
    te = [r for r in rows if r["split"] == test_split_name and r.get("features") is not None]
    if len(tr) < 100 or len(cal) < 30 or len(te) < 20:
        return {"skipped": True, "n_train": len(tr), "n_cal": len(cal), "n_test": len(te)}

    X_tr = np.array([r["features"] for r in tr], float)
    y_b_tr = np.array([r["y_ml"] for r in tr], float)
    y_m_tr = np.array([r["act_margin"] for r in tr], float)
    r_oof_tr = np.array([r["act_margin"] - r["mA"] for r in tr], float)
    d_tr = [r["date"] for r in tr]

    X_cal = np.array([r["features"] for r in cal], float)
    y_b_cal = np.array([r["y_ml"] for r in cal], float)
    pA_cal = np.array([r["pA_ml"] for r in cal], float)
    pB_cal = np.array([r["pB_ml"] for r in cal], float)
    mA_cal = np.array([r["mA"] for r in cal], float)

    X_te = np.array([r["features"] for r in te], float)
    y_b_te = np.array([r["y_ml"] for r in te], float)
    d_te = [r["date"] for r in te]
    pA_te = np.array([r["pA_ml"] for r in te], float)
    pB_te = np.array([r["pB_ml"] for r in te], float)
    mA_te = np.array([r["mA"] for r in te], float)

    # C1: L2 Logistic Regression (nested 3-fold expanding CV with 1-day embargo)
    cv_c1 = tune_l2_logistic_cv(X_tr, y_b_tr, d_tr, embargo_days=1)
    c1 = L2LogisticChallenger(lam=cv_c1["best_lam"]).fit(X_tr, y_b_tr)
    pC1_cal = c1.predict_proba(X_cal)
    pC1_te = c1.predict_proba(X_te)
    gate_c1 = evaluate_promotion_gate(
        y_b_te, d_te, pA_te, pB_te, pC1_te,
        p_A_cal=pA_cal, p_B_cal=pB_cal, p_C_cal=pC1_cal, y_cal=y_b_cal,
        n_boot=10_000, seed=42,
    )
    gate_c1["best_lam"] = cv_c1["best_lam"]
    gate_c1["n_cv_folds"] = cv_c1["n_folds"]

    # C2: L2 Ridge Regression for margin -> ML probability via sport Normal/PMF conversion
    cv_c2 = tune_l2_ridge_cv(X_tr, y_m_tr, d_tr, embargo_days=1)
    c2 = L2RidgeChallenger(lam=cv_c2["best_lam"]).fit(X_tr, y_m_tr)
    sig_c2 = max(c2.sigma_resid_, 1.0)
    mC2_cal = c2.predict(X_cal)
    mC2_te = c2.predict(X_te)
    pC2_cal = np.array([0.5 * (1.0 + math.erf(m / (sig_c2 * math.sqrt(2.0)))) for m in mC2_cal])
    pC2_te = np.array([0.5 * (1.0 + math.erf(m / (sig_c2 * math.sqrt(2.0)))) for m in mC2_te])
    gate_c2 = evaluate_promotion_gate(
        y_b_te, d_te, pA_te, pB_te, pC2_te,
        p_A_cal=pA_cal, p_B_cal=pB_cal, p_C_cal=pC2_cal, y_cal=y_b_cal,
        n_boot=10_000, seed=43,
    )
    gate_c2["best_lam"] = cv_c2["best_lam"]
    gate_c2["sigma_resid"] = round(sig_c2, 4)

    # C3a: OOF Fundamental Residual Interaction Ridge
    def _inter(X: np.ndarray) -> np.ndarray:
        # Pairwise interactions of first 3 primary features (rating_diff, elo_diff, rest/b2b) + |mA - mB|
        c01 = (X[:, 0] * X[:, 1])[:, None]
        c02 = (X[:, 0] * X[:, 2])[:, None] if X.shape[1] > 2 else np.zeros((X.shape[0], 1))
        c12 = (X[:, 1] * X[:, 2])[:, None] if X.shape[1] > 2 else np.zeros((X.shape[0], 1))
        return np.hstack([X, c01, c02, c12])

    Xi_tr, Xi_cal, Xi_te = _inter(X_tr), _inter(X_cal), _inter(X_te)
    cv_c3a = tune_l2_ridge_cv(Xi_tr, r_oof_tr, d_tr, embargo_days=1)
    c3a = L2RidgeChallenger(lam=cv_c3a["best_lam"]).fit(Xi_tr, r_oof_tr)
    sig_r = max(float(np.std(r_oof_tr)), 1.0)
    mC3a_cal = mA_cal + c3a.predict(Xi_cal)
    mC3a_te = mA_te + c3a.predict(Xi_te)
    pC3a_cal = np.array([0.5 * (1.0 + math.erf(m / (sig_r * math.sqrt(2.0)))) for m in mC3a_cal])
    pC3a_te = np.array([0.5 * (1.0 + math.erf(m / (sig_r * math.sqrt(2.0)))) for m in mC3a_te])
    gate_c3a = evaluate_promotion_gate(
        y_b_te, d_te, pA_te, pB_te, pC3a_te,
        p_A_cal=pA_cal, p_B_cal=pB_cal, p_C_cal=pC3a_cal, y_cal=y_b_cal,
        n_boot=10_000, seed=44,
    )
    gate_c3a["best_lam"] = cv_c3a["best_lam"]

    # C3b: Pure-NumPy GBM-Lite Depth-2 Booster on OOF residuals (early stopped on chronological last 20% of train+tune)
    sp_cut = int(0.8 * len(X_tr))
    gbm = GBMLiteRegressor(max_rounds=80, lr=0.05, max_depth=2, lam_leaf=10.0, min_leaf=25, patience=10)
    gbm.fit(X_tr[:sp_cut], r_oof_tr[:sp_cut], X_tr[sp_cut:], r_oof_tr[sp_cut:])
    mC3b_cal = mA_cal + gbm.predict(X_cal)
    mC3b_te = mA_te + gbm.predict(X_te)
    pC3b_cal = np.array([0.5 * (1.0 + math.erf(m / (sig_r * math.sqrt(2.0)))) for m in mC3b_cal])
    pC3b_te = np.array([0.5 * (1.0 + math.erf(m / (sig_r * math.sqrt(2.0)))) for m in mC3b_te])
    gate_c3b = evaluate_promotion_gate(
        y_b_te, d_te, pA_te, pB_te, pC3b_te,
        p_A_cal=pA_cal, p_B_cal=pB_cal, p_C_cal=pC3b_cal, y_cal=y_b_cal,
        n_boot=10_000, seed=45,
    )
    gate_c3b["best_rounds"] = gbm.best_rounds_

    return {
        "n_train_tune": len(tr),
        "n_calib": len(cal),
        "n_test": len(te),
        "test_split": test_split_name,
        "C1_l2_logistic": gate_c1,
        "C2_l2_ridge": gate_c2,
        "C3a_residual_ridge": gate_c3a,
        "C3b_gbm_lite": gate_c3b,
    }


# ---------------------------------------------------------------------------
# 1. NBA Multi-Season Walk-Forward (with Fixed Injury-Archive Join + k/B2B Tuning)
# ---------------------------------------------------------------------------
def _load_nba_injury_index_2026() -> tuple[dict[tuple[str, str], list[tuple[int, str]]], dict[int, list[tuple[str, float, float, float]]], dict[str, list[tuple[int, float]]]]:
    """Load 2025-26 NBA injury archive with FIXED team-name normalization + player impact/minutes."""
    imp_by_pid: dict[int, list[tuple[str, float, float, float]]] = {}
    imp_df = advanced.nba_current_impact(2026)
    if imp_df is not None and not imp_df.empty:
        imp_df = imp_df.sort_values("as_of")
        for _, r in imp_df.iterrows():
            if pd.notna(r.get("player_id")) and pd.notna(r.get("as_of")):
                imp_by_pid.setdefault(int(r["player_id"]), []).append((
                    str(r["as_of"])[:10],
                    float(r.get("current_impact") or 0.0),
                    float(r.get("o_current_impact") or 0.0),
                    float(r.get("d_current_impact") or 0.0),
                ))

    inj_by_date_team: dict[tuple[str, str], list[tuple[int, str]]] = {}
    inj_df = advanced.nba_injury_report_archive(2026)
    if inj_df is not None and not inj_df.empty:
        sub = inj_df[inj_df["current_status"].isin(["Out", "Doubtful", "Questionable", "Probable"]) & inj_df["person_id"].notna()].copy()
        sub["gdate"] = sub["game_date"].astype(str).str[:10]
        sub["rdt"] = sub["report_datetime"].astype(str)
        # Take latest report per (gdate, team, person_id)
        sub = sub.sort_values("rdt").drop_duplicates(subset=["gdate", "team", "person_id"], keep="last")
        for _, row in sub.iterrows():
            ab = norm_team("nba", str(row["team"]))
            inj_by_date_team.setdefault((str(row["gdate"]), ab), []).append((
                int(row["person_id"]), str(row["current_status"])
            ))

    plogs_by_date: dict[str, list[tuple[int, float]]] = {}
    plogs = advanced.nba_player_game_logs(2026)
    if plogs is not None and not plogs.empty:
        plogs["gdate"] = plogs["game_date"].astype(str).str[:10]
        for gd, grp in plogs.groupby("gdate"):
            plogs_by_date[str(gd)] = [
                (int(r["player_id"]), float(r["min"]))
                for _, r in grp.iterrows()
                if pd.notna(r.get("player_id")) and pd.notna(r.get("min"))
            ]
    return inj_by_date_team, imp_by_pid, plogs_by_date


def _run_nba_pass(
    df: pd.DataFrame,
    an_odds: dict[tuple[str, str, str], dict[str, Any]],
    *,
    k_poss: float = 800.0,
    home_b2b: float = -1.8,
    away_b2b: float = -1.5,
    three_in_4: float = -0.7,
    use_injuries: bool = True,
    inj_bundle: tuple | None = None,
    w_ml: list[float] | None = None,
    w_tot: list[float] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Single chronological walk-forward pass across all NBA seasons (2021-22 -> 2026-27)."""
    inj_by_dt, imp_by_pid, plogs_by_date = inj_bundle if inj_bundle else ({}, {}, {})
    elo = EloRatingEngine("nba")
    team_hist: dict[str, list[dict[str, Any]]] = {}
    player_cum_min: dict[int, list[float]] = {}  # pid -> [games, total_min]
    plog_dates = sorted(plogs_by_date.keys())
    plog_ptr = 0
    cur_season = None
    matched_inj_games = 0
    rows: list[dict[str, Any]] = []

    def _lookup_imp(pid: int, gdate: str) -> tuple[float, float, float]:
        best = (0.0, 0.0, 0.0)
        for as_of, imp, o_imp, d_imp in imp_by_pid.get(pid, []):
            if as_of < gdate:
                best = (imp, o_imp, d_imp)
            else:
                break
        return best

    def _team_inj_240(gdate: str, ab: str) -> tuple[float, float, bool]:
        items = inj_by_dt.get((gdate, ab), [])
        if not items:
            return 0.0, 0.0, False
        off_pen, def_pen = 0.0, 0.0
        missing_min = 0.0
        for pid, status in items:
            mp = injury_miss_prob(status)
            if mp <= 0:
                continue
            pm = player_cum_min.get(pid)
            if not pm or pm[0] < 3 or pm[1] <= 0:
                continue
            mpg = min(40.0, pm[1] / pm[0])
            imp, o_imp, d_imp = _lookup_imp(pid, gdate)
            # 240-min rotation redistribution: net delta above replacement (replacement ~ -1.5 per 48)
            min_w = mpg / 48.0
            o_delta = max(0.0, o_imp + 0.75) * min_w * mp * 0.75
            d_delta = max(0.0, d_imp + 0.75) * min_w * mp * 0.75
            off_pen += o_delta
            def_pen += d_delta
            missing_min += mpg * mp
        # Cap total missing-rotation redistribution at 240 min scale
        if missing_min > 0:
            scale = min(1.0, 96.0 / max(missing_min, 96.0))
            off_pen = min(9.0, off_pen * scale)
            def_pen = min(7.0, def_pen * scale)
            return off_pen, def_pen, True
        return 0.0, 0.0, False

    def _rest_feats(ab: str, gd_obj: date) -> tuple[int, int, int]:
        hist = team_hist.get(ab, [])
        if not hist:
            return 2, 0, 0
        last_d = hist[-1]["date_obj"]
        rest = max(0, (gd_obj - last_d).days - 1)
        b2b = 1 if rest == 0 else 0
        g_last3 = sum(1 for x in hist[-4:] if 1 <= (gd_obj - x["date_obj"]).days <= 3)
        t34 = 1 if g_last3 >= 2 else 0
        return min(rest, 3), b2b, t34

    for _, r in df.iterrows():
        yr = int(r["season_end"])
        if cur_season is not None and yr != cur_season:
            elo.regress_for_new_season(yr)
            team_hist.clear()
        cur_season = yr

        gdate = str(r["game_date"])[:10]
        gd_obj = date.fromisoformat(gdate)
        while plog_ptr < len(plog_dates) and plog_dates[plog_ptr] < gdate:
            for pid, mins in plogs_by_date[plog_dates[plog_ptr]]:
                st = player_cum_min.setdefault(pid, [0.0, 0.0])
                st[0] += 1.0
                st[1] += mins
            plog_ptr += 1

        h_ab, a_ab = str(r["abbr_home"]), str(r["abbr_away"])
        hs, as_ = float(r["pts_home"]), float(r["pts_away"])
        act_m, act_t = hs - as_, hs + as_
        gid = str(r["game_id"])

        hh = team_hist.get(h_ab, [])
        ah = team_hist.get(a_ab, [])

        # Predict ONLY if both teams have >= 5 games in current season (or Elo has history)
        if len(hh) >= 4 and len(ah) >= 4:
            # Season shrunk ORtg / DRtg / Pace (using k_poss!)
            h_poss = sum(x["pace"] for x in hh)
            a_poss = sum(x["pace"] for x in ah)
            h_ortg_raw = 100.0 * sum(x["pts_for"] for x in hh) / max(h_poss, 1.0)
            h_drtg_raw = 100.0 * sum(x["pts_ag"] for x in hh) / max(h_poss, 1.0)
            a_ortg_raw = 100.0 * sum(x["pts_for"] for x in ah) / max(a_poss, 1.0)
            a_drtg_raw = 100.0 * sum(x["pts_ag"] for x in ah) / max(a_poss, 1.0)

            h_ortg = shrinkage(h_ortg_raw, h_poss, 114.0, k_poss)
            h_drtg = shrinkage(h_drtg_raw, h_poss, 114.0, k_poss)
            a_ortg = shrinkage(a_ortg_raw, a_poss, 114.0, k_poss)
            a_drtg = shrinkage(a_drtg_raw, a_poss, 114.0, k_poss)
            h_pace = shrinkage(float(np.mean([x["pace"] for x in hh])), len(hh) * 100.0, 99.5, 600.0)
            a_pace = shrinkage(float(np.mean([x["pace"] for x in ah])), len(ah) * 100.0, 99.5, 600.0)

            # 75/25 full-season / recency blend (half-life 15 games)
            def _rec_net(hist: list[dict[str, Any]], pace_s: float) -> float:
                ws = [0.5 ** (i / 15.0) for i in range(len(hist))]
                ms = [x["margin"] - (2.0 if x["home"] else -2.0) for x in reversed(hist)]
                rm = sum(w * m for w, m in zip(ws, ms)) / sum(ws)
                return rm * 100.0 / max(pace_s, 85.0)

            h_net = 0.75 * (h_ortg - h_drtg) + 0.25 * _rec_net(hh, h_pace)
            a_net = 0.75 * (a_ortg - a_drtg) + 0.25 * _rec_net(ah, a_pace)

            h_rest, h_b2b, h_34 = _rest_feats(h_ab, gd_obj)
            a_rest, a_b2b, a_34 = _rest_feats(a_ab, gd_obj)
            rest_adj = (
                (home_b2b if h_b2b else 0.0)
                - (away_b2b if a_b2b else 0.0)
                + (three_in_4 if (h_34 and not h_b2b) else 0.0)
                - (three_in_4 if (a_34 and not a_b2b) else 0.0)
                + 0.20 * max(-2, min(2, h_rest - a_rest))
            )

            inj_adj_m, inj_adj_t = 0.0, 0.0
            if use_injuries and yr == 2026:
                ho, hd, hm = _team_inj_240(gdate, h_ab)
                ao, ad, am = _team_inj_240(gdate, a_ab)
                if hm or am:
                    matched_inj_games += 1
                    inj_adj_m = -(ho + hd) + (ao + ad)
                    inj_adj_t = (-ho + hd) + (-ao + ad)

            exp_pace = 0.5 * (h_pace + a_pace)
            mA = (h_net - a_net) * (exp_pace / 100.0) + 2.0 + rest_adj + inj_adj_m
            tA = (0.5 * (h_ortg + a_drtg) + 0.5 * (a_ortg + h_drtg)) * (exp_pace / 100.0) + inj_adj_t

            # Model B: Independent Elo
            ep = elo.predict(h_ab, a_ab)
            mB = float(ep["proj_margin"])
            tB = float(ep["proj_total"])
            pB_ml = float(ep["home_win_prob"])

            sig_m = 14.5
            sig_t = 19.5
            pA_ml = 0.5 * (1.0 + math.erf(mA / (sig_m * math.sqrt(2.0))))

            wml = w_ml or [0.65, 0.35]
            wtot = w_tot or [0.55, 0.45]
            ens_ml = combine_ensemble([pA_ml, pB_ml], wml, mode="logit", temperature=1.0)
            bm = wml[0] * mA + wml[1] * mB
            bt = wtot[0] * tA + wtot[1] * tB
            p_ml = float(ens_ml["p_ens"])

            odds = an_odds.get((gdate, a_ab, h_ab), {})
            has_odds = bool(odds and odds.get("ml_home") is not None)
            dv_ml = _devig_pair(odds.get("ml_home"), odds.get("ml_away")) if has_odds else None
            sp_line = odds.get("spread_home") if has_odds else None
            t_line = odds.get("total") if has_odds else None

            p_sp, push_sp, pc_sp, y_sp, ve_sp = None, 0.0, None, None, 0.0
            if sp_line is not None:
                pA_sp = 0.5 * (1.0 + math.erf((mA + float(sp_line)) / (sig_m * math.sqrt(2.0))))
                pB_sp = 0.5 * (1.0 + math.erf((mB + float(sp_line)) / (sig_m * math.sqrt(2.0))))
                ens_sp = combine_ensemble([pA_sp, pB_sp], wml, mode="logit", temperature=1.0)
                p_sp = float(ens_sp["p_ens"])
                ve_sp = float(ens_sp["v_epi"])
                dv_s = _devig_pair(odds.get("spread_home_odds"), odds.get("spread_away_odds"))
                pc_sp = dv_s[0] if dv_s else None
                push_sp = 1.0 if abs(act_m + float(sp_line)) < 1e-9 else 0.0
                y_sp = 1.0 if (act_m + float(sp_line)) > 0 else 0.0

            p_tot, push_tot, pc_tot, y_tot, ve_tot = None, 0.0, None, None, 0.0
            if t_line is not None:
                pA_t = 0.5 * (1.0 + math.erf((tA - float(t_line)) / (sig_t * math.sqrt(2.0))))
                pB_t = 0.5 * (1.0 + math.erf((tB - float(t_line)) / (sig_t * math.sqrt(2.0))))
                ens_t = combine_ensemble([pA_t, pB_t], wtot, mode="logit", temperature=1.0)
                p_tot = float(ens_t["p_ens"])
                ve_tot = float(ens_t["v_epi"])
                dv_t = _devig_pair(odds.get("over_odds"), odds.get("under_odds"))
                pc_tot = dv_t[0] if dv_t else None
                push_tot = 1.0 if abs(act_t - float(t_line)) < 1e-9 else 0.0
                y_tot = 1.0 if (act_t - float(t_line)) > 0 else 0.0

            bets = _build_bets_for_game(
                "nba", gid, gdate, bm, bt, p_ml, p_sp, 0.0, p_tot, 0.0,
                float(ens_ml["v_epi"]), ve_sp, ve_tot, odds, act_m, act_t,
            ) if has_odds else []

            rows.append({
                "game_id": gid, "date": gdate, "split": str(r["split"]),
                "is_playoff": bool(r.get("is_playoff", False)),
                "mA": mA, "mB": mB, "bm": bm, "bt": bt,
                "pA_ml": pA_ml, "pB_ml": pB_ml, "p_ml": p_ml,
                "pc_ml": dv_ml[0] if dv_ml else None,
                "y_ml": 1.0 if act_m > 0 else 0.0, "push_ml": False,
                "p_spread": p_sp, "pc_spread": pc_sp, "y_spread": y_sp, "push_spread": bool(push_sp),
                "p_total": p_tot, "pc_total": pc_tot, "y_total": y_tot, "push_total": bool(push_tot),
                "act_margin": act_m, "act_total": act_t, "has_odds": has_odds,
                "bets": bets,
                "features": [
                    h_net - a_net, mB, float(h_b2b), float(a_b2b), float(h_rest - a_rest),
                    float(h_34 - a_34), h_pace - a_pace, h_ortg - a_drtg, a_ortg - h_drtg,
                    inj_adj_m, abs(mA - mB),
                ],
            })

        # Update walk-forward state STRICTLY AFTER prediction
        elo.update(h_ab, a_ab, hs, as_)
        pace_g = float(r["pace"])
        team_hist.setdefault(h_ab, []).append({"date_obj": gd_obj, "home": True, "pts_for": hs, "pts_ag": as_, "margin": act_m, "pace": pace_g})
        team_hist.setdefault(a_ab, []).append({"date_obj": gd_obj, "home": False, "pts_for": as_, "pts_ag": hs, "margin": -act_m, "pace": pace_g})

    return rows, matched_inj_games


def run_nba_v25() -> dict[str, Any]:
    df = load_multiseason_nba()
    # Fetch AN odds only for dates >= 2023-10-01 (when AN NBA coverage starts)
    an_dates = sorted(df[df["game_date"] >= "2023-10-01"]["game_date"].unique().tolist())
    an_odds = fetch_action_network_dates("nba", an_dates, max_workers=8)
    inj_bundle = _load_nba_injury_index_2026()

    # Step 1: Tune k_poss STRICTLY on train+tune (< 2025-10-01)
    k_results = {}
    pre_df = df[df["split"].isin(["train", "tune"])].copy()
    for k_cand in (500.0, 800.0, 1100.0, 1500.0):
        pr, _ = _run_nba_pass(pre_df, an_odds, k_poss=k_cand, use_injuries=False)
        tune_r = [r for r in pr if r["split"] == "tune"]
        k_results[int(k_cand)] = round(brier_score([r["pA_ml"] for r in tune_r], [r["y_ml"] for r in tune_r]), 5)
    best_k = float(min(k_results, key=k_results.get))  # type: ignore[arg-type]

    # Step 2: Fit stacking weights STRICTLY on calib (2025-10-21 -> 2025-12-31)
    cal_pass, _ = _run_nba_pass(df[df["split"].isin(["train", "tune", "calib"])].copy(), an_odds, k_poss=best_k, use_injuries=True, inj_bundle=inj_bundle)
    cal_r = [r for r in cal_pass if r["split"] == "calib"]
    fit_ml = fit_stacking_weights(np.column_stack([[r["pA_ml"] for r in cal_r], [r["pB_ml"] for r in cal_r]]), [r["y_ml"] for r in cal_r], mode="logit", fit_temperature=False)
    w_ml = list(fit_ml["weights"])
    w_tot = [0.55, 0.45]

    # Step 3: Before vs After Injury-Join Diagnostic on consumed_dev_val (2026-01-01 -> 2026-03-15)
    dev_sub = df[df["game_date"] <= "2026-03-15"].copy()
    rows_no_inj, n_inj_0 = _run_nba_pass(dev_sub, an_odds, k_poss=best_k, use_injuries=False, w_ml=w_ml, w_tot=w_tot)
    rows_with_inj, n_inj_fix = _run_nba_pass(dev_sub, an_odds, k_poss=best_k, use_injuries=True, inj_bundle=inj_bundle, w_ml=w_ml, w_tot=w_tot)
    dev_no = [r for r in rows_no_inj if r["split"] == "consumed_dev_val"]
    dev_yes = [r for r in rows_with_inj if r["split"] == "consumed_dev_val"]
    assert n_inj_fix > 0, "NBA injury-archive join matched 0 games!"

    # Step 4: FROZEN full run scoring untouched_test ONCE!
    freeze_ts = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    all_rows, total_inj_matched = _run_nba_pass(df, an_odds, k_poss=best_k, use_injuries=True, inj_bundle=inj_bundle, w_ml=w_ml, w_tot=w_tot)
    untouched = [r for r in all_rows if r["split"] == "untouched_test"]
    untouched_reg = [r for r in untouched if not r["is_playoff"]]
    untouched_po = [r for r in untouched if r["is_playoff"]]
    challengers = _run_challengers_for_sport("nba", all_rows, test_split_name="untouched_test")

    return {
        "sport": "nba",
        "freeze_timestamp_utc": freeze_ts,
        "frozen_params": {"best_k_poss": best_k, "k_tune_brier": k_results, "w_ml_calib": [round(x, 4) for x in w_ml], "home_b2b": -1.8, "away_b2b": -1.5},
        "injury_join_ablation_dev": {
            "n_dev_games": len(dev_yes),
            "n_matched_injury_games": n_inj_fix,
            "ml_brier_before_injury_join": round(brier_score([r["p_ml"] for r in dev_no], [r["y_ml"] for r in dev_no]), 5),
            "ml_brier_after_injury_join": round(brier_score([r["p_ml"] for r in dev_yes], [r["y_ml"] for r in dev_yes]), 5),
            "delta_brier": round(
                brier_score([r["p_ml"] for r in dev_yes], [r["y_ml"] for r in dev_yes])
                - brier_score([r["p_ml"] for r in dev_no], [r["y_ml"] for r in dev_no]), 5
            ),
            "as_of_verified": False,
        },
        "consumed_dev_val": _eval_split_records(dev_yes),
        "untouched_test": _eval_split_records(untouched),
        "untouched_test_regular_season": _eval_split_records(untouched_reg),
        "untouched_test_playoffs": _eval_split_records(untouched_po),
        "challengers": challengers,
    }


# ---------------------------------------------------------------------------
# 2. NHL Multi-Season Walk-Forward (with Calibrated Simulator & Randomized PIT)
# ---------------------------------------------------------------------------
def run_nhl_v25() -> dict[str, Any]:
    df = load_multiseason_nhl()
    an_dates = sorted(df[df["game_date"] >= "2024-10-01"]["game_date"].unique().tolist())
    an_odds = fetch_action_network_dates("nhl", an_dates, max_workers=8)

    elo = EloRatingEngine("nhl")
    team_hist: dict[str, list[dict[str, Any]]] = {}
    cur_season = None
    raw_rows: list[dict[str, Any]] = []

    for _, r in df.iterrows():
        yr = int(r["season_end"])
        if cur_season is not None and yr != cur_season:
            elo.regress_for_new_season(yr)
            team_hist.clear()
        cur_season = yr

        gdate = str(r["game_date"])[:10]
        gd_obj = date.fromisoformat(gdate)
        h_ab, a_ab = str(r["home_abbr"]), str(r["away_abbr"])
        hs, as_ = float(r["home_score"]), float(r["away_score"])
        act_m, act_t = hs - as_, hs + as_
        gid = str(r["game_id"])
        hh = team_hist.get(h_ab, [])
        ah = team_hist.get(a_ab, [])

        if len(hh) >= 4 and len(ah) >= 4:
            # Shrunk goals for/against per game (k=15 games)
            h_gf = shrinkage(float(np.mean([x["gf"] for x in hh])), len(hh), 3.05, 15.0)
            h_ga = shrinkage(float(np.mean([x["ga"] for x in hh])), len(hh), 3.05, 15.0)
            a_gf = shrinkage(float(np.mean([x["gf"] for x in ah])), len(ah), 3.05, 15.0)
            a_ga = shrinkage(float(np.mean([x["ga"] for x in ah])), len(ah), 3.05, 15.0)

            h_rest = min(3, max(0, (gd_obj - hh[-1]["date_obj"]).days - 1))
            a_rest = min(3, max(0, (gd_obj - ah[-1]["date_obj"]).days - 1))
            h_b2b = 1 if h_rest == 0 else 0
            a_b2b = 1 if a_rest == 0 else 0
            rest_m = -0.14 * h_b2b + 0.14 * a_b2b

            mu_h_full = max(1.5, 0.5 * (h_gf + a_ga) + 0.14 + 0.5 * rest_m)
            mu_a_full = max(1.5, 0.5 * (a_gf + h_ga) - 0.14 - 0.5 * rest_m)
            mA = mu_h_full - mu_a_full
            tA = mu_h_full + mu_a_full

            ep = elo.predict(h_ab, a_ab)
            mB = float(ep["proj_margin"])
            tB = float(ep["proj_total"])
            pB_ml = float(ep["home_win_prob"])

            # Analytical ML prob for Model A
            pA_ml = 0.5 * (1.0 + math.erf(mA / (2.55 * math.sqrt(2.0))))

            raw_rows.append({
                "game_id": gid, "date": gdate, "split": str(r["split"]),
                "is_playoff": bool(r.get("is_playoff", False)),
                "h_ab": h_ab, "a_ab": a_ab, "mA": mA, "tA": tA, "mB": mB, "tB": tB,
                "pA_ml": pA_ml, "pB_ml": pB_ml, "act_margin": act_m, "act_total": act_t,
                "y_ml": 1.0 if act_m > 0 else 0.0,
                "features": [
                    h_gf - a_gf, a_ga - h_ga, mB, float(h_b2b), float(a_b2b),
                    float(h_rest - a_rest), h_gf + a_gf, h_ga + a_ga, abs(mA - mB),
                ],
            })

        elo.update(h_ab, a_ab, hs, as_)
        team_hist.setdefault(h_ab, []).append({"date_obj": gd_obj, "gf": hs, "ga": as_})
        team_hist.setdefault(a_ab, []).append({"date_obj": gd_obj, "gf": as_, "ga": hs})

    # Fit stacking weights strictly on calib
    cal_r = [r for r in raw_rows if r["split"] == "calib"]
    fit_ml = fit_stacking_weights(np.column_stack([[r["pA_ml"] for r in cal_r], [r["pB_ml"] for r in cal_r]]), [r["y_ml"] for r in cal_r], mode="logit", fit_temperature=False)
    w_ml = list(fit_ml["weights"])
    w_tot = [0.55, 0.45]
    freeze_ts = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

    # Run calibrated V2.5 NHL joint simulator (Poisson alpha=1e5, rho=-0.10, regulation conversion) on dev & untouched_test
    sim_margins_dev, sim_totals_dev, act_m_dev, act_t_dev = [], [], [], []
    sim_margins_te, sim_totals_te, act_m_te, act_t_te = [], [], [], []

    for r in raw_rows:
        bm = w_ml[0] * r["mA"] + w_ml[1] * r["mB"]
        bt = w_tot[0] * r["tA"] + w_tot[1] * r["tB"]
        r["bm"] = bm
        r["bt"] = bt
        ens_ml = combine_ensemble([r["pA_ml"], r["pB_ml"]], w_ml, mode="logit", temperature=1.0)

        need_sim = r["split"] in ("consumed_dev_val", "untouched_test")
        odds = an_odds.get((r["date"], r["a_ab"], r["h_ab"]), {})
        has_odds = bool(odds and odds.get("ml_home") is not None)
        r["has_odds"] = has_odds
        dv_ml = _devig_pair(odds.get("ml_home"), odds.get("ml_away")) if has_odds else None
        r["pc_ml"] = dv_ml[0] if dv_ml else None
        r["push_ml"] = False

        if need_sim:
            sr = simulate_game(GameInput(
                sport="NHL", game_id=r["game_id"], proj_margin_home=bm, proj_total=bt,
                n_sims=4000, playoff=r["is_playoff"], is_full_game_total=True,
            ))
            p_ml = float(np.mean(sr.margin > 0))
            if r["split"] == "consumed_dev_val":
                sim_margins_dev.append(sr.margin)
                sim_totals_dev.append(sr.total)
                act_m_dev.append(r["act_margin"])
                act_t_dev.append(r["act_total"])
            else:
                sim_margins_te.append(sr.margin)
                sim_totals_te.append(sr.total)
                act_m_te.append(r["act_margin"])
                act_t_te.append(r["act_total"])
        else:
            sr = None
            p_ml = float(ens_ml["p_ens"])
        r["p_ml"] = p_ml

        # Spread (puck line) & Total
        sp_line = odds.get("spread_home") if has_odds else None
        t_line = odds.get("total") if has_odds else None
        p_sp, push_sp, pc_sp, y_sp = None, 0.0, None, None
        if sp_line is not None and sr is not None:
            p_sp = float(np.mean((sr.margin + float(sp_line)) > 0))
            dv_s = _devig_pair(odds.get("spread_home_odds"), odds.get("spread_away_odds"))
            pc_sp = dv_s[0] if dv_s else None
            push_sp = 1.0 if abs(r["act_margin"] + float(sp_line)) < 1e-9 else 0.0
            y_sp = 1.0 if (r["act_margin"] + float(sp_line)) > 0 else 0.0
        r.update({"p_spread": p_sp, "pc_spread": pc_sp, "y_spread": y_sp, "push_spread": bool(push_sp)})

        p_tot, push_tot, pc_tot, y_tot = None, 0.0, None, None
        if t_line is not None and sr is not None:
            p_over = float(np.mean(sr.total > float(t_line)))
            p_push_t = float(np.mean(sr.total == float(t_line)))
            p_tot = p_over / max(1e-6, 1.0 - p_push_t)
            dv_t = _devig_pair(odds.get("over_odds"), odds.get("under_odds"))
            pc_tot = dv_t[0] if dv_t else None
            push_tot = 1.0 if abs(r["act_total"] - float(t_line)) < 1e-9 else 0.0
            y_tot = 1.0 if (r["act_total"] - float(t_line)) > 0 else 0.0
        else:
            p_push_t = 0.0
        r.update({"p_total": p_tot, "pc_total": pc_tot, "y_total": y_tot, "push_total": bool(push_tot)})

        r["bets"] = _build_bets_for_game(
            "nhl", r["game_id"], r["date"], bm, bt, p_ml, p_sp, 0.0, p_tot, p_push_t,
            float(ens_ml["v_epi"]), float(ens_ml["v_epi"]) * 0.7, float(ens_ml["v_epi"]) * 0.5,
            odds, r["act_margin"], r["act_total"],
        ) if (has_odds and need_sim) else []

    dev_rows = [r for r in raw_rows if r["split"] == "consumed_dev_val"]
    untouched = [r for r in raw_rows if r["split"] == "untouched_test"]
    untouched_reg = [r for r in untouched if not r["is_playoff"]]
    untouched_po = [r for r in untouched if r["is_playoff"]]
    challengers = _run_challengers_for_sport("nhl", raw_rows, test_split_name="untouched_test")

    return {
        "sport": "nhl",
        "freeze_timestamp_utc": freeze_ts,
        "frozen_params": {
            "w_ml_calib": [round(x, 4) for x in w_ml],
            "nb_dispersion_alpha": 100000,
            "rho_ha": -0.10,
            "empty_net_1_to_2": 0.22,
            "empty_net_1_to_3": 0.02,
            "convert_full_total_to_reg": True,
        },
        "randomized_pit_dev": {
            "margin": randomized_pit_coverage(act_m_dev, sim_margins_dev),
            "total": randomized_pit_coverage(act_t_dev, sim_totals_dev),
        },
        "randomized_pit_untouched_test": {
            "margin": randomized_pit_coverage(act_m_te, sim_margins_te),
            "total": randomized_pit_coverage(act_t_te, sim_totals_te),
        },
        "consumed_dev_val": _eval_split_records(dev_rows),
        "untouched_test": _eval_split_records(untouched),
        "untouched_test_regular_season": _eval_split_records(untouched_reg),
        "untouched_test_playoffs": _eval_split_records(untouched_po),
        "challengers": challengers,
    }


# ---------------------------------------------------------------------------
# 3. MLB Multi-Season Walk-Forward (gamePk + Doubleheader Nearest-Start-Time Join)
# ---------------------------------------------------------------------------
def run_mlb_v25() -> dict[str, Any]:
    df = load_multiseason_mlb()
    an_dates = sorted(df[df["game_date"] >= "2024-03-01"]["game_date"].unique().tolist())
    an_by_date = fetch_action_network_games_by_date("mlb", an_dates, max_workers=8)
    odds_by_pk = match_mlb_an_odds(df, an_by_date)
    n_dh_games = int((df["double_header"] != "N").sum())
    n_dh_matched = sum(1 for _, r in df[df["double_header"] != "N"].iterrows() if str(r["game_id"]) in odds_by_pk)

    elo = EloRatingEngine("mlb")
    team_hist: dict[str, list[dict[str, Any]]] = {}
    cur_season = None
    raw_rows: list[dict[str, Any]] = []

    for _, r in df.iterrows():
        yr = int(r["season"])
        if cur_season is not None and yr != cur_season:
            elo.regress_for_new_season(yr)
            team_hist.clear()
        cur_season = yr

        gdate = str(r["game_date"])[:10]
        h_ab, a_ab = str(r["home_abbr"]), str(r["away_abbr"])
        hs, as_ = float(r["home_score"]), float(r["away_score"])
        act_m, act_t = hs - as_, hs + as_
        gid = str(r["game_id"])
        hh = team_hist.get(h_ab, [])
        ah = team_hist.get(a_ab, [])

        if len(hh) >= 5 and len(ah) >= 5:
            h_rf = shrinkage(float(np.mean([x["rf"] for x in hh])), len(hh), 4.45, 30.0)
            h_ra = shrinkage(float(np.mean([x["ra"] for x in hh])), len(hh), 4.45, 30.0)
            a_rf = shrinkage(float(np.mean([x["rf"] for x in ah])), len(ah), 4.45, 30.0)
            a_ra = shrinkage(float(np.mean([x["ra"] for x in ah])), len(ah), 4.45, 30.0)

            mu_h = max(2.2, 0.5 * (h_rf + a_ra) + 0.16)
            mu_a = max(2.2, 0.5 * (a_rf + h_ra) - 0.16)
            mA = mu_h - mu_a
            tA = mu_h + mu_a

            ep = elo.predict(h_ab, a_ab)
            mB = float(ep["proj_margin"])
            tB = float(ep["proj_total"])
            pB_ml = float(ep["home_win_prob"])
            pA_ml = 0.5 * (1.0 + math.erf(mA / (3.15 * math.sqrt(2.0))))

            raw_rows.append({
                "game_id": gid, "date": gdate, "split": str(r["split"]),
                "is_playoff": bool(r.get("is_playoff", False)),
                "mA": mA, "tA": tA, "mB": mB, "tB": tB, "pA_ml": pA_ml, "pB_ml": pB_ml,
                "act_margin": act_m, "act_total": act_t, "y_ml": 1.0 if act_m > 0 else 0.0,
                "features": [h_rf - a_rf, a_ra - h_ra, mB, h_rf + a_rf, h_ra + a_ra, abs(mA - mB)],
            })

        elo.update(h_ab, a_ab, hs, as_)
        team_hist.setdefault(h_ab, []).append({"rf": hs, "ra": as_})
        team_hist.setdefault(a_ab, []).append({"rf": as_, "ra": hs})

    cal_r = [r for r in raw_rows if r["split"] == "calib"]
    fit_ml = fit_stacking_weights(np.column_stack([[r["pA_ml"] for r in cal_r], [r["pB_ml"] for r in cal_r]]), [r["y_ml"] for r in cal_r], mode="logit", fit_temperature=False)
    w_ml = list(fit_ml["weights"])
    w_tot = [0.55, 0.45]
    freeze_ts = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

    for r in raw_rows:
        bm = w_ml[0] * r["mA"] + w_ml[1] * r["mB"]
        bt = w_tot[0] * r["tA"] + w_tot[1] * r["tB"]
        r["bm"] = bm
        r["bt"] = bt
        ens_ml = combine_ensemble([r["pA_ml"], r["pB_ml"]], w_ml, mode="logit", temperature=1.0)
        odds = odds_by_pk.get(r["game_id"], {})
        has_odds = bool(odds and odds.get("ml_home") is not None)
        r["has_odds"] = has_odds
        dv_ml = _devig_pair(odds.get("ml_home"), odds.get("ml_away")) if has_odds else None
        r["pc_ml"] = dv_ml[0] if dv_ml else None
        r["push_ml"] = False

        need_sim = r["split"] in ("consumed_dev_val", "untouched_test")
        if need_sim:
            sr = simulate_game(GameInput(sport="MLB", game_id=r["game_id"], proj_margin_home=bm, proj_total=bt, n_sims=3000))
            p_ml = float(np.mean(sr.margin > 0))
        else:
            sr = None
            p_ml = float(ens_ml["p_ens"])
        r["p_ml"] = p_ml

        sp_line = odds.get("spread_home") if has_odds else None
        t_line = odds.get("total") if has_odds else None
        p_sp, push_sp, pc_sp, y_sp = None, 0.0, None, None
        if sp_line is not None and sr is not None:
            p_sp = float(np.mean((sr.margin + float(sp_line)) > 0))
            dv_s = _devig_pair(odds.get("spread_home_odds"), odds.get("spread_away_odds"))
            pc_sp = dv_s[0] if dv_s else None
            push_sp = 1.0 if abs(r["act_margin"] + float(sp_line)) < 1e-9 else 0.0
            y_sp = 1.0 if (r["act_margin"] + float(sp_line)) > 0 else 0.0
        r.update({"p_spread": p_sp, "pc_spread": pc_sp, "y_spread": y_sp, "push_spread": bool(push_sp)})

        p_tot, push_tot, pc_tot, y_tot, p_push_t = None, 0.0, None, None, 0.0
        if t_line is not None and sr is not None:
            p_over = float(np.mean(sr.total > float(t_line)))
            p_push_t = float(np.mean(sr.total == float(t_line)))
            p_tot = p_over / max(1e-6, 1.0 - p_push_t)
            dv_t = _devig_pair(odds.get("over_odds"), odds.get("under_odds"))
            pc_tot = dv_t[0] if dv_t else None
            push_tot = 1.0 if abs(r["act_total"] - float(t_line)) < 1e-9 else 0.0
            y_tot = 1.0 if (r["act_total"] - float(t_line)) > 0 else 0.0
        r.update({"p_total": p_tot, "pc_total": pc_tot, "y_total": y_tot, "push_total": bool(push_tot)})

        r["bets"] = _build_bets_for_game(
            "mlb", r["game_id"], r["date"], bm, bt, p_ml, p_sp, 0.0, p_tot, p_push_t,
            float(ens_ml["v_epi"]), float(ens_ml["v_epi"]) * 0.7, float(ens_ml["v_epi"]) * 0.5,
            odds, r["act_margin"], r["act_total"],
        ) if (has_odds and need_sim) else []

    dev_rows = [r for r in raw_rows if r["split"] == "consumed_dev_val"]
    untouched = [r for r in raw_rows if r["split"] == "untouched_test"]
    untouched_reg = [r for r in untouched if not r["is_playoff"]]
    untouched_po = [r for r in untouched if r["is_playoff"]]
    challengers = _run_challengers_for_sport("mlb", raw_rows, test_split_name="untouched_test")

    return {
        "sport": "mlb",
        "freeze_timestamp_utc": freeze_ts,
        "frozen_params": {"w_ml_calib": [round(x, 4) for x in w_ml]},
        "doubleheader_matching": {"total_dh_games_2021_2026": n_dh_games, "matched_an_odds_2024_2026": n_dh_matched},
        "consumed_dev_val": _eval_split_records(dev_rows),
        "untouched_test": _eval_split_records(untouched),
        "untouched_test_regular_season": _eval_split_records(untouched_reg),
        "untouched_test_playoffs": _eval_split_records(untouched_po),
        "challengers": challengers,
    }


# ---------------------------------------------------------------------------
# 4. NFL Multi-Season Walk-Forward (Secondary Holdout Honestly Labeled; Forward-Only Primary)
# ---------------------------------------------------------------------------
def run_nfl_v25() -> dict[str, Any]:
    df = load_multiseason_nfl()
    elo = EloRatingEngine("nfl")
    team_hist: dict[str, list[dict[str, Any]]] = {}
    cur_season = None
    raw_rows: list[dict[str, Any]] = []

    for _, r in df.iterrows():
        yr = int(r["season"])
        if cur_season is not None and yr != cur_season:
            elo.regress_for_new_season(yr)
            team_hist.clear()
        cur_season = yr

        gdate = str(r["game_date"])[:10]
        h_ab, a_ab = str(r["home_abbr"]), str(r["away_abbr"])
        hs, as_ = float(r["home_score"]), float(r["away_score"])
        act_m, act_t = hs - as_, hs + as_
        gid = str(r["game_id"])
        hh = team_hist.get(h_ab, [])
        ah = team_hist.get(a_ab, [])

        if len(hh) >= 2 and len(ah) >= 2:
            # Shrunk scoring efficiency + opponent-adjusted margin proxy + rest/bye + HFA + dome
            h_pf = shrinkage(float(np.mean([x["pf"] for x in hh])), len(hh), 22.5, 6.0)
            h_pa = shrinkage(float(np.mean([x["pa"] for x in hh])), len(hh), 22.5, 6.0)
            a_pf = shrinkage(float(np.mean([x["pf"] for x in ah])), len(ah), 22.5, 6.0)
            a_pa = shrinkage(float(np.mean([x["pa"] for x in ah])), len(ah), 22.5, 6.0)

            h_rest = float(r.get("home_rest") or 7.0)
            a_rest = float(r.get("away_rest") or 7.0)
            neutral = str(r.get("location") or "").lower() == "neutral"
            hfa = 0.0 if neutral else 1.8
            rest_m = 0.18 * max(-4.0, min(4.0, h_rest - a_rest))
            dome = 1.0 if str(r.get("roof") or "").lower() in ("dome", "closed") else 0.0
            div_g = float(r.get("div_game") or 0.0)

            mA = (h_pf - h_pa) - (a_pf - a_pa) + hfa + rest_m
            tA = 0.5 * (h_pf + a_pa) + 0.5 * (a_pf + h_pa) + 1.2 * dome

            ep = elo.predict(h_ab, a_ab, neutral=neutral)
            mB = float(ep["proj_margin"])
            tB = float(ep["proj_total"])
            pB_ml = float(ep["home_win_prob"])
            pA_ml = 0.5 * (1.0 + math.erf(mA / (13.5 * math.sqrt(2.0))))

            # nflverse games.csv spread_line convention: positive = home favored -> home spread = -spread_line
            sp_nflv = r.get("spread_line")
            sp_home = -float(sp_nflv) if pd.notna(sp_nflv) else None
            tot_l = float(r["total_line"]) if pd.notna(r.get("total_line")) else None
            odds = {
                "ml_home": float(r["home_moneyline"]) if pd.notna(r.get("home_moneyline")) else None,
                "ml_away": float(r["away_moneyline"]) if pd.notna(r.get("away_moneyline")) else None,
                "spread_home": sp_home,
                "spread_home_odds": float(r["home_spread_odds"]) if pd.notna(r.get("home_spread_odds")) else -110.0,
                "spread_away_odds": float(r["away_spread_odds"]) if pd.notna(r.get("away_spread_odds")) else -110.0,
                "total": tot_l,
                "over_odds": float(r["over_odds"]) if pd.notna(r.get("over_odds")) else -110.0,
                "under_odds": float(r["under_odds"]) if pd.notna(r.get("under_odds")) else -110.0,
            }
            raw_rows.append({
                "game_id": gid, "date": gdate, "split": str(r["split"]),
                "is_playoff": str(r.get("game_type", "REG")).upper() != "REG",
                "mA": mA, "tA": tA, "mB": mB, "tB": tB, "pA_ml": pA_ml, "pB_ml": pB_ml,
                "act_margin": act_m, "act_total": act_t, "y_ml": 1.0 if act_m > 0 else 0.0,
                "push_ml": (act_m == 0), "odds": odds,
                "features": [
                    (h_pf - h_pa) - (a_pf - a_pa), mB, h_rest - a_rest,
                    hfa, dome, div_g, h_pf + a_pf, h_pa + a_pa, abs(mA - mB),
                ],
            })

        elo.update(h_ab, a_ab, hs, as_)
        team_hist.setdefault(h_ab, []).append({"pf": hs, "pa": as_})
        team_hist.setdefault(a_ab, []).append({"pf": as_, "pa": hs})

    cal_r = [r for r in raw_rows if r["split"] == "calib" and not r["push_ml"]]
    fit_ml = fit_stacking_weights(np.column_stack([[r["pA_ml"] for r in cal_r], [r["pB_ml"] for r in cal_r]]), [r["y_ml"] for r in cal_r], mode="logit", fit_temperature=False)
    w_ml = list(fit_ml["weights"])
    w_tot = [0.50, 0.50]
    freeze_ts = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

    for r in raw_rows:
        bm = w_ml[0] * r["mA"] + w_ml[1] * r["mB"]
        bt = w_tot[0] * r["tA"] + w_tot[1] * r["tB"]
        r["bm"] = bm
        r["bt"] = bt
        ens_ml = combine_ensemble([r["pA_ml"], r["pB_ml"]], w_ml, mode="logit", temperature=1.0)
        p_ml = float(ens_ml["p_ens"])
        r["p_ml"] = p_ml
        odds = r["odds"]
        has_odds = odds.get("ml_home") is not None
        r["has_odds"] = has_odds
        dv_ml = _devig_pair(odds.get("ml_home"), odds.get("ml_away")) if has_odds else None
        r["pc_ml"] = dv_ml[0] if dv_ml else None

        sp_line = odds.get("spread_home")
        t_line = odds.get("total")
        p_sp, push_sp, pc_sp, y_sp, ve_sp = None, 0.0, None, None, 0.0
        if sp_line is not None:
            pA_sp = 0.5 * (1.0 + math.erf((r["mA"] + sp_line) / (13.5 * math.sqrt(2.0))))
            pB_sp = 0.5 * (1.0 + math.erf((r["mB"] + sp_line) / (13.5 * math.sqrt(2.0))))
            ens_sp = combine_ensemble([pA_sp, pB_sp], w_ml, mode="logit", temperature=1.0)
            p_sp = float(ens_sp["p_ens"])
            ve_sp = float(ens_sp["v_epi"])
            dv_s = _devig_pair(odds.get("spread_home_odds"), odds.get("spread_away_odds"))
            pc_sp = dv_s[0] if dv_s else None
            push_sp = 1.0 if abs(r["act_margin"] + sp_line) < 1e-9 else 0.0
            y_sp = 1.0 if (r["act_margin"] + sp_line) > 0 else 0.0
        r.update({"p_spread": p_sp, "pc_spread": pc_sp, "y_spread": y_sp, "push_spread": bool(push_sp)})

        p_tot, push_tot, pc_tot, y_tot, ve_tot = None, 0.0, None, None, 0.0
        if t_line is not None:
            pA_t = 0.5 * (1.0 + math.erf((r["tA"] - t_line) / (13.5 * math.sqrt(2.0))))
            pB_t = 0.5 * (1.0 + math.erf((r["tB"] - t_line) / (13.5 * math.sqrt(2.0))))
            ens_t = combine_ensemble([pA_t, pB_t], w_tot, mode="logit", temperature=1.0)
            p_tot = float(ens_t["p_ens"])
            ve_tot = float(ens_t["v_epi"])
            dv_t = _devig_pair(odds.get("over_odds"), odds.get("under_odds"))
            pc_tot = dv_t[0] if dv_t else None
            push_tot = 1.0 if abs(r["act_total"] - t_line) < 1e-9 else 0.0
            y_tot = 1.0 if (r["act_total"] - t_line) > 0 else 0.0
        r.update({"p_total": p_tot, "pc_total": pc_tot, "y_total": y_tot, "push_total": bool(push_tot)})

        r["bets"] = _build_bets_for_game(
            "nfl", r["game_id"], r["date"], bm, bt, p_ml, p_sp, 0.0, p_tot, 0.0,
            float(ens_ml["v_epi"]), ve_sp, ve_tot, odds, r["act_margin"], r["act_total"],
        ) if has_odds else []

    dev_rows = [r for r in raw_rows if r["split"] == "consumed_dev_val"]
    holdout_2025 = [r for r in raw_rows if r["split"] == "historical_holdout_not_prospective"]
    challengers = _run_challengers_for_sport("nfl", raw_rows, test_split_name="historical_holdout_not_prospective")

    return {
        "sport": "nfl",
        "freeze_timestamp_utc": freeze_ts,
        "frozen_params": {"w_ml_calib": [round(x, 4) for x in w_ml]},
        "prospective_status": "forward_only_2026_weeks_16_18_and_playoffs (only 1 Week 16 game completed as of 2026-12-25)",
        "consumed_dev_val": _eval_split_records(dev_rows),
        "historical_holdout_not_prospective": _eval_split_records(holdout_2025),
        "challengers": challengers,
    }


def register_challengers_in_db(report: dict[str, Any]) -> int:
    """Register V2.5 Wave 2 challengers in SQLite model_registry (shadow vs champion)."""
    con = db.connect()
    db.migrate_schema_v4(con)
    count = 0
    ts = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    for sport, sdata in (report.get("sports") or {}).items():
        ch = sdata.get("challengers") or {}
        if ch.get("skipped"):
            continue
        for cname in ("C1_l2_logistic", "C2_l2_ridge", "C3a_residual_ridge", "C3b_gbm_lite"):
            g = ch.get(cname)
            if not isinstance(g, dict):
                continue
            role = "champion" if g.get("promoted") else "challenger"
            mv = f"v2.5_{cname}"
            con.execute(
                """INSERT INTO model_registry (sport, model_version, role, registered_at, promoted_at, params_version, criteria_json, notes)
                   VALUES (?,?,?,?,?,?,?,?)
                   ON CONFLICT(sport, model_version) DO UPDATE SET
                     role=excluded.role, promoted_at=excluded.promoted_at,
                     criteria_json=excluded.criteria_json, notes=excluded.notes""",
                (
                    sport, mv, role, ts, ts if g.get("promoted") else None,
                    "v2.5-wave2", json.dumps(g, default=str),
                    "Promoted via V2.5 untouched test gate" if g.get("promoted") else f"Shadow-only (w_C=0): {', '.join(g.get('failed_gates') or [])}",
                ),
            )
            count += 1
    con.commit()
    con.close()
    return count


def run_all_v25() -> dict[str, Any]:
    t0 = time.time()
    sports = {
        "nfl": run_nfl_v25(),
        "nba": run_nba_v25(),
        "nhl": run_nhl_v25(),
        "mlb": run_mlb_v25(),
    }
    report = {
        "version": "v2.5-wave2",
        "generated_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "elapsed_sec": round(time.time() - t0, 2),
        "discipline": {
            "strictly_chronological_zero_overlap": True,
            "parameters_frozen_before_untouched_test": True,
            "nfl_primary_test": "forward_only_2026_w16_18_plus_playoffs",
            "nfl_2025_w16_18_label": "historical_holdout_not_prospective",
            "watch_tier_stake": 0.0,
            "proportional_slate_capping_order_invariant": True,
        },
        "sports": sports,
    }
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, indent=2, default=str))
    reg_n = register_challengers_in_db(report)
    report["registered_challengers_db"] = reg_n
    return report


if __name__ == "__main__":
    rep = run_all_v25()
    print(f"Saved {REPORT_PATH} in {rep['elapsed_sec']}s (registered {rep['registered_challengers_db']} challengers)")
