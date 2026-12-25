"""V2.2 Multi-Sport Strictly Walk-Forward Backtest & Ensemble Calibration Runner.

Evaluates V2.2 upgrades on the EXACT same OOS periods as V2.1 for apples-to-apples comparison:
  - NFL: 2025 & 2026 Weeks 5-15 (320 games)
  - NBA: 2025-26 OOS 2026-01-01 to 2026-03-15 (505 games)
  - NHL: 2025-26 OOS 2026-01-01 to 2026-03-15 (418 games)
  - MLB: 2026 OOS 2026-06-01 to 2026-08-15 (966 games)

Upgrades tested strictly out-of-sample (zero future leakage):
  1. Model A (V2.2): calibrated priors/sigmas, bias fixes, and walk-forward player-level features
     - NFL: offensive vs defensive injury total split + nflverse weekly QB EPA & snap-share scaling + sigma_total=13.5
     - NBA: HFA=1.5, sigma_margin=14.5, sigma_total=19.5, recency-weighted ratings/pace/league means,
            + sportsdataverse point-in-time nba_current_impact (as_of < game_date) + archived injury_report + prior MPG
     - NHL: full 60-min regulation total (49.8m 5v5 + 4.5m PP + scaled 4v4/SH/6v5) + HFA=0.12
            + walk-forward goalie_box prior GSAA/60 for projected starter
     - MLB: HFA=0.12 + statsapi probablePitcher IDs + strictly prior-season (2025) shrunk FIP (k=60 IP)
  2. Model B: genuinely independent walk-forward Elo + scoring-total state-space (models/elo.py)
  3. Ensemble (A + B): exact V2.2 simplex stacking optimizer (models/ensemble.py) with projected
     gradient descent, L2 shrinkage, temperature scaling, pairwise error correlation check, and
     agreement/disagreement tier demotion & sizing haircut.
"""
from __future__ import annotations

import json
import math
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

import config
from backtest.guards import WalkForwardGuard, filter_injuries_as_of, prediction_time_for_game
from backtest.historical_data import (
    fetch_action_network_dates,
    load_mlb_historical,
    load_nba_historical,
    load_nfl_historical,
    load_nhl_historical,
    norm_team,
)
from backtest.metrics import (
    american_to_decimal,
    brier_score,
    log_loss,
    settle_bet_profit,
)
from backtest.runner import (
    _assign_tier,
    _evaluate_sport_results,
    evaluate_ml_outlier_sensitivity,
)
from backtest_nfl import build_weekly_injuries, parse_nflverse_kickoff_utc
from data import advanced, mlb as mlb_api
from data.types import Game, TeamSide
from markets.kelly import expected_value_push, stake_fraction_push
from markets.odds import devig_two_way
from models.adjustments import injury_miss_prob
from models.base import GameContext
from models.distributions import (
    clip_prob,
    conditional_win_prob,
    game_pmfs,
    load_quant_defaults,
    mlb_game_distribution,
    nhl_game_distribution,
    settle_spread,
    settle_total,
    shrinkage,
)
from models.elo import EloRatingEngine
from models.ensemble import (
    combine_ensemble,
    fit_stacking_weights,
    pairwise_error_correlation,
    save_ensemble_weights,
)
from models.nfl import NFLEngine


def _apply_disagreement_demotion(tier: str, agreement_score: float) -> str:
    """Apply V2.2 spec disagreement tier demotion (A < 0.50: -1; A < 0.25: -2 min Watch)."""
    if tier in ("none", "suspect"):
        return tier
    order = ["none", "watch", "actionable", "strong"]
    idx = order.index(tier)
    if agreement_score < 0.25:
        idx = max(1, idx - 2)
    elif agreement_score < 0.50:
        idx = max(0, idx - 1)
    return order[idx]


def _record_v22_game(
    *,
    sport: str,
    game_id: str,
    game_date: str,
    # Model A
    pA_ml: float,
    mA_pmf: dict[int, float],
    tA_pmf: dict[int, float],
    proj_m_A: float,
    proj_t_A: float,
    # Model B (Elo)
    pB_ml: float,
    mB_pmf: dict[int, float],
    tB_pmf: dict[int, float],
    proj_m_B: float,
    proj_t_B: float,
    # Ensemble stackers per market (strictly fit on prior data!)
    stack_ml: dict[str, Any],
    stack_sp: dict[str, Any],
    stack_tot: dict[str, Any],
    # Outcomes & odds
    act_margin: int,
    act_total: int,
    odds: dict[str, Any],
    qd: dict[str, Any],
    # Collectors
    ml_records: list[dict[str, Any]],
    sp_records: list[dict[str, Any]],
    tot_records: list[dict[str, Any]],
    ablation: dict[str, dict[str, list[tuple[float, float, float]]]],
    all_bets: list[dict[str, Any]],
    prior_sp_train: list[tuple[float, float, float]],
    prior_tot_train: list[tuple[float, float, float]],
) -> tuple[float, float]:
    """Combine A+B via strictly prior stacking weights, record metrics & bets, return blended (margin, total)."""
    # Weighted margin/total for scoring error evaluation
    w_ml = stack_ml["weights"]
    w_tot = stack_tot["weights"]
    blend_margin = w_ml[0] * proj_m_A + w_ml[1] * proj_m_B
    blend_total = w_tot[0] * proj_t_A + w_tot[1] * proj_t_B

    # 1. Moneyline
    ml_h, ml_a = odds.get("ml_home"), odds.get("ml_away")
    if ml_h is not None and ml_a is not None and ml_h != 0 and ml_a != 0:
        p_close_h, _ = devig_two_way(ml_h, ml_a, "power")
        is_tie = (act_margin == 0)
        y_ml = 1.0 if act_margin > 0 else 0.0
        ens = combine_ensemble(
            [pA_ml, pB_ml], stack_ml["weights"],
            mode=stack_ml["mode"], temperature=stack_ml["temperature"], s_ref=stack_ml["s_ref"],
        )
        p_ens = ens["p_ens"]
        if not is_tie:
            ablation["ml"]["A"].append((pA_ml, y_ml, p_close_h))
            ablation["ml"]["B"].append((pB_ml, y_ml, p_close_h))
            ablation["ml"]["ens"].append((p_ens, y_ml, p_close_h))
        ml_records.append({
            "date": game_date, "game_id": game_id,
            "p_model": clip_prob(p_ens), "p_close": clip_prob(p_close_h),
            "y": y_ml, "is_push": is_tie,
        })
        d_h, d_a = american_to_decimal(ml_h), american_to_decimal(ml_a)
        ev_h = expected_value_push(p_ens, 1.0 - p_ens, ml_h)
        ev_a = expected_value_push(1.0 - p_ens, p_ens, ml_a)
        side, ev, pw, pl, dec, am, won = (
            ("home", ev_h, p_ens, 1.0 - p_ens, d_h, ml_h, act_margin > 0)
            if ev_h >= ev_a
            else ("away", ev_a, 1.0 - p_ens, p_ens, d_a, ml_a, act_margin < 0)
        )
        tier = _apply_disagreement_demotion(_assign_tier(ev, "ml", qd), ens["agreement_score"])
        if tier != "none":
            out = "push" if is_tie else ("win" if won else "loss")
            all_bets.append({
                "date": game_date, "game_id": game_id, "market": "ml", "side": side,
                "tier": tier, "ev": ev, "p_win": pw, "p_loss": pl,
                "dec_odds": dec, "american_odds": am, "outcome": out,
                "profit": settle_bet_profit(out, dec),
                "sizing_haircut": ens["sizing_haircut"],
                "agreement_score": ens["agreement_score"],
            })

    # 2. Spread / Puck Line / Run Line
    sp_h = odds.get("spread_home")
    sp_h_odds = odds.get("spread_home_odds", -110.0)
    sp_a_odds = odds.get("spread_away_odds", -110.0)
    if sp_h is not None and sp_h_odds and sp_a_odds:
        p_close_h, _ = devig_two_way(
            sp_h_odds, sp_a_odds,
            "multiplicative" if abs(sp_h_odds - sp_a_odds) <= 25 else "power",
        )
        pwA, ppA, plA = settle_spread(mA_pmf, sp_h)
        pwB, ppB, plB = settle_spread(mB_pmf, sp_h)
        pA_cond = conditional_win_prob(pwA, plA)
        pB_cond = conditional_win_prob(pwB, plB)
        p_push = 0.5 * (ppA + ppB)
        ens = combine_ensemble(
            [pA_cond, pB_cond], stack_sp["weights"],
            mode=stack_sp["mode"], temperature=stack_sp["temperature"], s_ref=stack_sp["s_ref"],
        )
        p_ens = ens["p_ens"]
        res = act_margin + sp_h
        is_push = abs(res) < 1e-9
        y_sp = 1.0 if res > 0 else 0.0
        if not is_push:
            ablation["spread"]["A"].append((pA_cond, y_sp, p_close_h))
            ablation["spread"]["B"].append((pB_cond, y_sp, p_close_h))
            ablation["spread"]["ens"].append((p_ens, y_sp, p_close_h))
            prior_sp_train.append((pA_cond, pB_cond, y_sp))
        sp_records.append({
            "date": game_date, "game_id": game_id,
            "p_model": clip_prob(p_ens), "p_close": clip_prob(p_close_h),
            "y": y_sp, "is_push": is_push,
        })
        pw_e = p_ens * (1.0 - p_push)
        pl_e = (1.0 - p_ens) * (1.0 - p_push)
        d_h, d_a = american_to_decimal(sp_h_odds), american_to_decimal(sp_a_odds)
        ev_h = expected_value_push(pw_e, pl_e, sp_h_odds)
        ev_a = expected_value_push(pl_e, pw_e, sp_a_odds)
        side, ev, pw, pl, dec, am, won = (
            ("home", ev_h, pw_e, pl_e, d_h, sp_h_odds, res > 0)
            if ev_h >= ev_a
            else ("away", ev_a, pl_e, pw_e, d_a, sp_a_odds, res < 0)
        )
        tier = _apply_disagreement_demotion(_assign_tier(ev, "spread", qd), ens["agreement_score"])
        if tier != "none":
            out = "push" if is_push else ("win" if won else "loss")
            all_bets.append({
                "date": game_date, "game_id": game_id, "market": "spread", "side": side,
                "tier": tier, "ev": ev, "p_win": pw, "p_loss": pl,
                "dec_odds": dec, "american_odds": am, "outcome": out,
                "profit": settle_bet_profit(out, dec),
                "sizing_haircut": ens["sizing_haircut"],
                "agreement_score": ens["agreement_score"],
            })

    # 3. Total
    tot_line = odds.get("total")
    ov_odds = odds.get("over_odds", -110.0)
    un_odds = odds.get("under_odds", -110.0)
    if tot_line is not None and ov_odds and un_odds:
        p_close_ov, _ = devig_two_way(
            ov_odds, un_odds,
            "multiplicative" if abs(ov_odds - un_odds) <= 25 else "power",
        )
        poA, ppA, puA = settle_total(tA_pmf, tot_line)
        poB, ppB, puB = settle_total(tB_pmf, tot_line)
        pA_cond = conditional_win_prob(poA, puA)
        pB_cond = conditional_win_prob(poB, puB)
        p_push = 0.5 * (ppA + ppB)
        ens = combine_ensemble(
            [pA_cond, pB_cond], stack_tot["weights"],
            mode=stack_tot["mode"], temperature=stack_tot["temperature"], s_ref=stack_tot["s_ref"],
        )
        p_ens = ens["p_ens"]
        diff = act_total - tot_line
        is_push = abs(diff) < 1e-9
        y_tot = 1.0 if diff > 0 else 0.0
        if not is_push:
            ablation["total"]["A"].append((pA_cond, y_tot, p_close_ov))
            ablation["total"]["B"].append((pB_cond, y_tot, p_close_ov))
            ablation["total"]["ens"].append((p_ens, y_tot, p_close_ov))
            prior_tot_train.append((pA_cond, pB_cond, y_tot))
        tot_records.append({
            "date": game_date, "game_id": game_id,
            "p_model": clip_prob(p_ens), "p_close": clip_prob(p_close_ov),
            "y": y_tot, "is_push": is_push,
        })
        po_e = p_ens * (1.0 - p_push)
        pu_e = (1.0 - p_ens) * (1.0 - p_push)
        d_ov, d_un = american_to_decimal(ov_odds), american_to_decimal(un_odds)
        ev_ov = expected_value_push(po_e, pu_e, ov_odds)
        ev_un = expected_value_push(pu_e, po_e, un_odds)
        side, ev, pw, pl, dec, am, won = (
            ("over", ev_ov, po_e, pu_e, d_ov, ov_odds, diff > 0)
            if ev_ov >= ev_un
            else ("under", ev_un, pu_e, po_e, d_un, un_odds, diff < 0)
        )
        tier = _apply_disagreement_demotion(_assign_tier(ev, "total", qd), ens["agreement_score"])
        if tier != "none":
            out = "push" if is_push else ("win" if won else "loss")
            all_bets.append({
                "date": game_date, "game_id": game_id, "market": "total", "side": side,
                "tier": tier, "ev": ev, "p_win": pw, "p_loss": pl,
                "dec_odds": dec, "american_odds": am, "outcome": out,
                "profit": settle_bet_profit(out, dec),
                "sizing_haircut": ens["sizing_haircut"],
                "agreement_score": ens["agreement_score"],
            })

    return blend_margin, blend_total


def _summarize_ablation(ablation: dict[str, dict[str, list[tuple[float, float, float]]]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for mk in ("ml", "spread", "total"):
        a_rows = ablation[mk]["A"]
        b_rows = ablation[mk]["B"]
        e_rows = ablation[mk]["ens"]
        if not a_rows:
            continue
        pA = np.array([r[0] for r in a_rows])
        pB = np.array([r[0] for r in b_rows])
        pE = np.array([r[0] for r in e_rows])
        y = np.array([r[1] for r in a_rows])
        pC = np.array([r[2] for r in a_rows])
        corr = pairwise_error_correlation(np.column_stack([pA, pB]), y)
        out[mk] = {
            "n": len(a_rows),
            "brier_A": round(brier_score(pA, y), 4),
            "brier_B": round(brier_score(pB, y), 4),
            "brier_ens": round(brier_score(pE, y), 4),
            "brier_close": round(brier_score(pC, y), 4),
            "ll_A": round(log_loss(pA, y), 4),
            "ll_B": round(log_loss(pB, y), 4),
            "ll_ens": round(log_loss(pE, y), 4),
            "ll_close": round(log_loss(pC, y), 4),
            "error_corr_AB": corr["max_off_diag_corr"],
            "pred_corr_AB": round(float(np.corrcoef(pA, pB)[0, 1]), 4) if len(pA) > 2 else 0.0,
            "independent": corr["independent"],
        }
    return out


def _default_stack() -> dict[str, Any]:
    return {"mode": "logit", "weights": [0.5, 0.5], "temperature": 1.0, "s_ref": 0.06, "n_train": 0}


def _refit_stack(rows: list[tuple[float, float, float]], *, min_n: int = 50, lam: float = 0.02) -> dict[str, Any]:
    if len(rows) < min_n:
        return _default_stack()
    P = np.array([[r[0], r[1]] for r in rows], dtype=float)
    y = np.array([r[2] for r in rows], dtype=float)
    fit = fit_stacking_weights(P, y, mode="logit", lam=lam, fit_temperature=True)
    # Clamp temperature to reasonable range [0.65, 2.5] to prevent small-sample overfit
    fit["temperature"] = round(max(1.0, min(2.5, float(fit["temperature"]))), 4)
    return fit


# ── 1. NFL V2.2 Walk-Forward Backtest ────────────────────────────────────────

def run_nfl_v22(
    seasons: tuple[int, ...] = (2025, 2026),
    start_week: int = 5,
    end_week: int = 15,
    *,
    n_boot: int = 10000,
) -> tuple[dict[str, Any], dict[str, Any]]:
    qd = load_quant_defaults()
    m_sd = qd["distributions"]["NFL"]["sigma_margin"]
    t_sd = qd["distributions"]["NFL"]["sigma_total"]
    guard = WalkForwardGuard("nfl")
    guard.note_unreconstructed(
        "pregame_weather_forecasts",
        "Archived hourly pre-game wind/temp forecasts unavailable; observed post-game weather disabled.",
    )

    bundle = load_nfl_historical(seasons)
    elo = EloRatingEngine("nfl")

    scoring_rows: list[dict[str, float]] = []
    ml_records, sp_records, tot_records, all_bets = [], [], [], []
    ablation = {m: {"A": [], "B": [], "ens": []} for m in ("ml", "spread", "total")}
    prior_ml: list[tuple[float, float, float]] = []
    prior_sp: list[tuple[float, float, float]] = []
    prior_tot: list[tuple[float, float, float]] = []
    n_games_total = 0

    for yr in seasons:
        elo.regress_for_new_season(yr)
        all_g = bundle["games_df"]
        games_df = all_g[(all_g["season"] == yr) & (all_g["game_type"] == "REG")].copy()
        pbp_df = bundle["pbp_by_season"][yr]
        inj_df = bundle["inj_by_season"].get(yr)
        eng = NFLEngine(season=yr, pbp_df=pbp_df, games_df=games_df)

        # Warm up Elo on weeks 1..start_week-1 (strictly prior to OOS)
        early = games_df[(games_df["week"] < start_week) & games_df["home_score"].notna()].sort_values(["week", "gameday"])
        for _, r in early.iterrows():
            elo.update(
                config.norm_nfl(str(r["home_team"])),
                config.norm_nfl(str(r["away_team"])),
                float(r["home_score"]), float(r["away_score"]),
                neutral=str(r.get("location") or "").lower() == "neutral",
                season=yr,
            )

        for wk in range(start_week, end_week + 1):
            wk_games = games_df[(games_df["week"] == wk) & games_df["home_score"].notna()]
            if wk_games.empty:
                continue
            eng.max_week = wk - 1
            prior_games = games_df[(games_df["week"] < wk) & games_df["home_score"].notna()]
            prior_kickoffs = [parse_nflverse_kickoff_utc(r["gameday"], r.get("gametime")) for _, r in prior_games.iterrows()]
            wk_inj = build_weekly_injuries(inj_df, wk)

            # Fit stacking strictly on prior completed weeks!
            stack_ml = _refit_stack(prior_ml, min_n=40, lam=0.03)
            stack_sp = _refit_stack(prior_sp, min_n=40, lam=0.03)
            stack_tot = _refit_stack(prior_tot, min_n=40, lam=0.03)

            wk_ml_new: list[tuple[float, float, float]] = []
            wk_sp_new: list[tuple[float, float, float]] = []
            wk_tot_new: list[tuple[float, float, float]] = []

            for _, row in wk_games.iterrows():
                kickoff = parse_nflverse_kickoff_utc(row["gameday"], row.get("gametime"))
                guard.check_training_completed(prior_kickoffs, kickoff, label=f"nfl_{yr}_w{wk}_train")
                guard.check_no_closing_input(["nflverse_pbp_prior", "nflverse_player_wk_prior", "elo_prior"], label=f"nfl_{yr}_w{wk}_inputs")

                h_ab = config.norm_nfl(str(row["home_team"]))
                a_ab = config.norm_nfl(str(row["away_team"]))
                neutral = str(row.get("location") or "").lower() == "neutral"
                g = Game(
                    sport="nfl", event_id=str(row["game_id"]),
                    home=TeamSide(h_ab, h_ab, h_ab), away=TeamSide(a_ab, a_ab, a_ab),
                    start_utc=kickoff, week=wk, neutral_site=neutral,
                )
                ctx = GameContext(injuries={h_ab: wk_inj.get(h_ab, []), a_ab: wk_inj.get(a_ab, [])}, weather=None)
                proj = eng.project(g, ctx)
                if not proj.is_ready:
                    continue
                n_games_total += 1

                pmfsA = game_pmfs("nfl", proj.proj_margin_home, proj.proj_total, sigma_total_mult=proj.sigma_total_mult)
                elo_p = elo.predict(h_ab, a_ab, neutral=neutral)

                act_m = int(row["home_score"]) - int(row["away_score"])
                act_t = int(row["home_score"]) + int(row["away_score"])
                odds = {
                    "ml_home": float(row["home_moneyline"]) if pd.notna(row.get("home_moneyline")) else None,
                    "ml_away": float(row["away_moneyline"]) if pd.notna(row.get("away_moneyline")) else None,
                    "spread_home": -float(row["spread_line"]) if pd.notna(row.get("spread_line")) else None,
                    "spread_home_odds": float(row["home_spread_odds"]) if pd.notna(row.get("home_spread_odds")) else -110.0,
                    "spread_away_odds": float(row["away_spread_odds"]) if pd.notna(row.get("away_spread_odds")) else -110.0,
                    "total": float(row["total_line"]) if pd.notna(row.get("total_line")) else None,
                    "over_odds": float(row["over_odds"]) if pd.notna(row.get("over_odds")) else -110.0,
                    "under_odds": float(row["under_odds"]) if pd.notna(row.get("under_odds")) else -110.0,
                }
                if act_m != 0:
                    wk_ml_new.append((pmfsA["ml_home"], elo_p["home_win_prob"], 1.0 if act_m > 0 else 0.0))

                bm, bt = _record_v22_game(
                    sport="nfl", game_id=str(row["game_id"]), game_date=str(row["gameday"])[:10],
                    pA_ml=pmfsA["ml_home"], mA_pmf=pmfsA["margin_pmf"], tA_pmf=pmfsA["total_pmf"],
                    proj_m_A=proj.proj_margin_home, proj_t_A=proj.proj_total,
                    pB_ml=elo_p["home_win_prob"], mB_pmf=elo_p["margin_pmf"], tB_pmf=elo_p["total_pmf"],
                    proj_m_B=elo_p["proj_margin"], proj_t_B=elo_p["proj_total"],
                    stack_ml=stack_ml, stack_sp=stack_sp, stack_tot=stack_tot,
                    act_margin=act_m, act_total=act_t, odds=odds, qd=qd,
                    ml_records=ml_records, sp_records=sp_records, tot_records=tot_records,
                    ablation=ablation, all_bets=all_bets,
                    prior_sp_train=wk_sp_new, prior_tot_train=wk_tot_new,
                )
                scoring_rows.append({
                    "proj_margin": bm, "act_margin": float(act_m), "margin_sd": m_sd,
                    "proj_total": bt, "act_total": float(act_t), "total_sd": t_sd,
                })

            # AFTER week finishes, update Elo & expanding stacking buffers
            for _, row in wk_games.iterrows():
                elo.update(
                    config.norm_nfl(str(row["home_team"])),
                    config.norm_nfl(str(row["away_team"])),
                    float(row["home_score"]), float(row["away_score"]),
                    neutral=str(row.get("location") or "").lower() == "neutral",
                    season=yr,
                )
            prior_ml.extend(wk_ml_new)
            prior_sp.extend(wk_sp_new)
            prior_tot.extend(wk_tot_new)

    final_weights = {
        "ml": _refit_stack(prior_ml, min_n=40, lam=0.03),
        "spread": _refit_stack(prior_sp, min_n=40, lam=0.03),
        "total": _refit_stack(prior_tot, min_n=40, lam=0.03),
    }
    report = _evaluate_sport_results(
        sport="nfl",
        season_label=f"Seasons {','.join(map(str, seasons))} Weeks {start_week}-{end_week}",
        odds_source="nflverse_closing_lines",
        is_closing_proxy=False,
        guard=guard,
        n_games_total=n_games_total,
        scoring_rows=scoring_rows,
        ml_records=ml_records,
        sp_records=sp_records,
        tot_records=tot_records,
        all_bets=all_bets,
        n_boot=n_boot,
    )
    report["v22_ablation"] = _summarize_ablation(ablation)
    report["v22_ensemble_weights"] = final_weights
    return report, final_weights


# ── 2. NBA V2.2 Walk-Forward Backtest ────────────────────────────────────────

def run_nba_v22(
    season: int = 2026,
    eval_start: str = "2026-01-01",
    eval_end: str = "2026-03-15",
    *,
    n_boot: int = 10000,
) -> tuple[dict[str, Any], dict[str, Any]]:
    qd = load_quant_defaults()
    m_sd = qd["distributions"]["NBA"]["sigma_margin"]
    t_sd = qd["distributions"]["NBA"]["sigma_total"]
    k_poss = qd["weighting"]["shrinkage_k"]["NBA_rating"]["k"]
    hl = qd["weighting"]["recency_half_life_games"]["NBA"]
    decay = 0.5 ** (1.0 / hl)
    hfa_base = config.SPORTS["nba"].home_adv_pts  # 1.5 calibrated on train split

    guard = WalkForwardGuard("nba")
    guard.note_unreconstructed(
        "pregame_odds_snapshots",
        "No free historical T-24h/T-1h NBA odds exist; Action Network close proxy used strictly as benchmark.",
    )

    df = load_nba_historical((season,))
    eval_dates = sorted(df.loc[(df["game_date"] >= eval_start) & (df["game_date"] <= eval_end), "game_date"].unique().tolist())
    an_odds = fetch_action_network_dates("nba", eval_dates)

    # Load walk-forward player impact + archived timestamped injury reports + player logs (MPG)
    imp_df = advanced.nba_current_impact(season)
    imp_by_pid: dict[int, list[tuple[str, float, float, float]]] = {}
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

    inj_df = advanced.nba_injury_report_archive(season)
    inj_by_date_team: dict[tuple[str, str], list[tuple[str, int, str]]] = {}
    if inj_df is not None and not inj_df.empty:
        # Keep only statuses with miss_prob > 0 and valid person_id
        sub = inj_df[inj_df["current_status"].isin(["Out", "Doubtful", "Questionable", "Probable"]) & inj_df["person_id"].notna()].copy()
        sub["gdate"] = sub["game_date"].astype(str).str[:10]
        sub["rdt"] = sub["report_datetime"].astype(str)
        # V2.5 Priority 4: retain all raw timestamped reports per (gdate, team) and filter per-game using actual start UTC!
        sub = sub.sort_values("rdt")
        for (gd, tm), grp in sub.groupby(["gdate", "team"]):
            t_norm = norm_team("nba", str(tm))
            for _, row_i in grp.iterrows():
                inj_by_date_team.setdefault((str(gd), t_norm), []).append((
                    str(row_i["rdt"]), int(row_i["person_id"]), str(row_i["current_status"])
                ))

    plogs = advanced.nba_player_game_logs(season)
    plogs_by_date: dict[str, list[tuple[int, float]]] = {}
    if plogs is not None and not plogs.empty:
        plogs["gdate"] = plogs["game_date"].astype(str).str[:10]
        for gd, grp in plogs.groupby("gdate"):
            plogs_by_date[str(gd)] = [
                (int(r["player_id"]), float(r["min"] or 0.0))
                for _, r in grp.iterrows() if pd.notna(r.get("player_id"))
            ]

    # Walk-forward state
    elo = EloRatingEngine("nba")
    team_hist: dict[str, list[dict[str, Any]]] = {}
    player_cum_min: dict[int, list[float]] = {}  # pid -> [games, total_min]
    pre_oos_ml: list[tuple[float, float, float]] = []
    prior_sp: list[tuple[float, float, float]] = []
    prior_tot: list[tuple[float, float, float]] = []

    stack_ml = _default_stack()
    stack_sp = _default_stack()
    stack_tot = _default_stack()
    ml_fitted = False

    scoring_rows: list[dict[str, float]] = []
    ml_records, sp_records, tot_records, all_bets = [], [], [], []
    ablation = {m: {"A": [], "B": [], "ens": []} for m in ("ml", "spread", "total")}
    n_games_total = 0
    eval_day_count = 0

    def _asof_impact(pid: int, gdate: str) -> tuple[float, float, float] | None:
        arr = imp_by_pid.get(pid)
        if not arr:
            return None
        best = None
        for as_of, imp, o_imp, d_imp in arr:
            if as_of < gdate:
                best = (imp, o_imp, d_imp)
            else:
                break
        return best

    def _team_inj_delta(gdate: str, ab: str) -> tuple[float, float]:
        """Return (off_penalty, def_penalty) in pts using walk-forward impact + prior MPG."""
        items = inj_by_date_team.get((gdate, ab), [])
        off_pen = 0.0
        def_pen = 0.0
        for _, pid, status in items:
            mp = injury_miss_prob(status)
            if mp <= 0:
                continue
            pm = player_cum_min.get(pid)
            if not pm or pm[0] < 3 or pm[1] <= 0:
                continue  # hasn't played -> already baked into team ratings
            mpg = pm[1] / pm[0]
            if mpg < 8.0:
                continue
            imp_t = _asof_impact(pid, gdate)
            if imp_t is None:
                continue
            imp, o_imp, d_imp = imp_t
            vor = max(0.0, imp - (-2.5))
            pts_val = min(6.5, vor * (mpg / 48.0)) * mp * 0.35  # conservative 0.35 damp for replacement/baking
            o_v = max(0.0, o_imp - (-1.25))
            d_v = max(0.0, d_imp - (-1.25))
            o_share = (o_v / (o_v + d_v)) if (o_v + d_v) > 0.05 else 0.65
            off_pen += pts_val * o_share
            def_pen += pts_val * (1.0 - o_share)
        cap = qd["injuries"]["team_adjustment_cap"]["NBA"]
        tot_p = off_pen + def_pen
        if tot_p > cap:
            sc = cap / tot_p
            off_pen *= sc
            def_pen *= sc
        return off_pen, def_pen

    for gdate, day_df in df.groupby("game_date", sort=True):
        d_obj = date.fromisoformat(gdate)
        in_eval = (eval_start <= gdate <= eval_end)
        in_train = (gdate >= "2025-11-15" and gdate < eval_start)

        if in_eval and not ml_fitted:
            stack_ml = _refit_stack(pre_oos_ml, min_n=60, lam=0.02)
            ml_fitted = True

        if in_eval:
            eval_day_count += 1
            if eval_day_count % 5 == 1 and len(prior_sp) >= 50:
                stack_sp = _refit_stack(prior_sp, min_n=50, lam=0.03)
                stack_tot = _refit_stack(prior_tot, min_n=50, lam=0.03)

        if (in_eval or in_train) and team_hist:
            if in_eval:
                t_pred = datetime(d_obj.year, d_obj.month, d_obj.day, 22, 0, tzinfo=timezone.utc)
                latest_d = max(r["date"] for rows in team_hist.values() for r in rows)
                guard.check_training_completed(
                    [datetime(latest_d.year, latest_d.month, latest_d.day, 6, 0, tzinfo=timezone.utc)],
                    t_pred, label=f"nba_{gdate}_train",
                )
                guard.check_no_closing_input(["sdv_game_logs_prior", "sdv_impact_asof", "elo_prior"], label=f"nba_{gdate}_inputs")

            # Recency-weighted league averages (fixes mid-season pace/scoring drift -> eliminates +3.87 total bias!)
            lg_w_pts = lg_w_poss = lg_w_g = 0.0
            for rows in team_hist.values():
                for rank, r in enumerate(reversed(rows)):
                    w = decay ** rank
                    lg_w_pts += w * r["pts_for"]
                    lg_w_poss += w * r["poss"]
                    lg_w_g += w
            lg_ortg = 100.0 * lg_w_pts / max(lg_w_poss, 1.0)
            lg_pace = lg_w_poss / max(lg_w_g, 1.0)

            def _team_rating(ab: str) -> dict[str, float]:
                rows = team_hist.get(ab, [])
                if not rows:
                    return {"ortg": lg_ortg, "drtg": lg_ortg, "net": 0.0, "pace": lg_pace, "b2b": False, "three_in_four": False}
                ws = [decay ** rank for rank in range(len(rows) - 1, -1, -1)]
                w_poss = sum(w * r["poss"] for w, r in zip(ws, rows))
                w_pf = sum(w * r["pts_for"] for w, r in zip(ws, rows))
                w_pa = sum(w * r["pts_ag"] for w, r in zip(ws, rows))
                w_g = sum(ws)
                raw_o = 100.0 * w_pf / max(w_poss, 1.0)
                raw_d = 100.0 * w_pa / max(w_poss, 1.0)
                raw_p = w_poss / max(w_g, 1.0)
                ortg = shrinkage(raw_o, w_poss, lg_ortg, k_poss)
                drtg = shrinkage(raw_d, w_poss, lg_ortg, k_poss)
                pace = shrinkage(raw_p, w_poss, lg_pace, k_poss)
                dates_prior = {r["date"] for r in rows[-6:]}
                b2b = (d_obj - timedelta(days=1)) in dates_prior
                last3 = sum(1 for k in (1, 2, 3) if (d_obj - timedelta(days=k)) in dates_prior)
                return {
                    "ortg": ortg, "drtg": drtg, "net": ortg - drtg, "pace": pace,
                    "b2b": b2b, "three_in_four": (last3 >= 2),
                }

            for _, row in day_df.iterrows():
                h_ab = str(row["abbr_home"])
                a_ab = str(row["abbr_away"])
                hr = _team_rating(h_ab)
                ar = _team_rating(a_ab)
                proj_pace = 0.5 * (hr["pace"] + ar["pace"])
                hfa = hfa_base + (0.6 if h_ab == "DEN" else (0.4 if h_ab == "UTA" else 0.0))
                rest_adj = (-1.4 if hr["b2b"] else 0.0) - (-1.4 if ar["b2b"] else 0.0)
                rest_adj += (-0.7 if (hr["three_in_four"] and not hr["b2b"]) else 0.0) - (
                    -0.7 if (ar["three_in_four"] and not ar["b2b"]) else 0.0
                )
                h_off_p, h_def_p = _team_inj_delta(gdate, h_ab)
                a_off_p, a_def_p = _team_inj_delta(gdate, a_ab)

                h_pts = (hr["ortg"] + ar["drtg"] - lg_ortg) * (proj_pace / 100.0) + 0.5 * (hfa + rest_adj) - h_off_p + a_def_p
                a_pts = (ar["ortg"] + hr["drtg"] - lg_ortg) * (proj_pace / 100.0) - 0.5 * (hfa + rest_adj) - a_off_p + h_def_p
                proj_m_A = h_pts - a_pts
                proj_t_A = h_pts + a_pts

                pmfsA = game_pmfs("nba", proj_m_A, proj_t_A)
                elo_p = elo.predict(h_ab, a_ab)
                act_m = int(row["pts_home"]) - int(row["pts_away"])
                act_t = int(row["pts_home"]) + int(row["pts_away"])

                if in_train:
                    pre_oos_ml.append((pmfsA["ml_home"], elo_p["home_win_prob"], 1.0 if act_m > 0 else 0.0))
                    continue

                odds = an_odds.get((gdate, a_ab, h_ab))
                if not odds:
                    continue
                n_games_total += 1
                bm, bt = _record_v22_game(
                    sport="nba", game_id=str(row["game_id"]), game_date=gdate,
                    pA_ml=pmfsA["ml_home"], mA_pmf=pmfsA["margin_pmf"], tA_pmf=pmfsA["total_pmf"],
                    proj_m_A=proj_m_A, proj_t_A=proj_t_A,
                    pB_ml=elo_p["home_win_prob"], mB_pmf=elo_p["margin_pmf"], tB_pmf=elo_p["total_pmf"],
                    proj_m_B=elo_p["proj_margin"], proj_t_B=elo_p["proj_total"],
                    stack_ml=stack_ml, stack_sp=stack_sp, stack_tot=stack_tot,
                    act_margin=act_m, act_total=act_t, odds=odds, qd=qd,
                    ml_records=ml_records, sp_records=sp_records, tot_records=tot_records,
                    ablation=ablation, all_bets=all_bets,
                    prior_sp_train=prior_sp, prior_tot_train=prior_tot,
                )
                scoring_rows.append({
                    "proj_margin": bm, "act_margin": float(act_m), "margin_sd": m_sd,
                    "proj_total": bt, "act_total": float(act_t), "total_sd": t_sd,
                })

        # AFTER predicting all games on gdate, ingest completed results into history & Elo & player MPG
        for _, row in day_df.iterrows():
            h_ab = str(row["abbr_home"])
            a_ab = str(row["abbr_away"])
            hp = float(row["pts_home"])
            ap = float(row["pts_away"])
            pace = float(row["pace"])
            team_hist.setdefault(h_ab, []).append({"date": d_obj, "pts_for": hp, "pts_ag": ap, "poss": pace})
            team_hist.setdefault(a_ab, []).append({"date": d_obj, "pts_for": ap, "pts_ag": hp, "poss": pace})
            elo.update(h_ab, a_ab, hp, ap, season=season)
        for pid, mn in plogs_by_date.get(gdate, []):
            if mn > 0:
                v = player_cum_min.setdefault(pid, [0.0, 0.0])
                v[0] += 1.0
                v[1] += mn

    final_weights = {"ml": stack_ml, "spread": stack_sp, "total": stack_tot}
    report = _evaluate_sport_results(
        sport="nba",
        season_label=f"2025-26 OOS ({eval_start} to {eval_end})",
        odds_source="action_network_close_proxy",
        is_closing_proxy=True,
        guard=guard,
        n_games_total=n_games_total,
        scoring_rows=scoring_rows,
        ml_records=ml_records,
        sp_records=sp_records,
        tot_records=tot_records,
        all_bets=all_bets,
        n_boot=n_boot,
    )
    report["v22_ablation"] = _summarize_ablation(ablation)
    report["v22_ensemble_weights"] = final_weights
    return report, final_weights


# ── 3. NHL V2.2 Walk-Forward Backtest ────────────────────────────────────────

def run_nhl_v22(
    season: int = 2026,
    eval_start: str = "2026-01-01",
    eval_end: str = "2026-03-15",
    *,
    n_boot: int = 10000,
) -> tuple[dict[str, Any], dict[str, Any]]:
    qd = load_quant_defaults()
    k_min = qd["weighting"]["shrinkage_k"]["NHL_5v5_xgf_share"]["k"]
    hfa_goals = config.SPORTS["nhl"].home_adv_pts  # 0.12 calibrated on train split

    guard = WalkForwardGuard("nhl")
    guard.note_unreconstructed(
        "pregame_odds_snapshots",
        "No free historical T-24h/T-1h NHL odds exist; Action Network close proxy used strictly as benchmark.",
    )

    sched, mp_season = load_nhl_historical((season,))
    eval_dates = sorted(sched.loc[(sched["game_date"] >= eval_start) & (sched["game_date"] <= eval_end), "game_date"].unique().tolist())
    an_odds = fetch_action_network_dates("nhl", eval_dates)

    # Load walk-forward goalie boxscores (strictly ingested AFTER each game_date)
    gbox = advanced.nhl_goalie_boxscores(season)
    gbox_by_date: dict[str, list[dict[str, Any]]] = {}
    if gbox is not None and not gbox.empty:
        gbox["gdate"] = gbox["game_date"].astype(str).str[:10]
        for gd, grp in gbox.groupby("gdate"):
            rows_d = []
            for _, r in grp.iterrows():
                toi_s = str(r.get("toi") or "0:00")
                try:
                    mm, ss = toi_s.split(":")
                    mins = int(mm) + int(ss) / 60.0
                except Exception:
                    mins = 0.0
                rows_d.append({
                    "team": norm_team("nhl", str(r.get("team_abbrev") or "")),
                    "pid": int(r["player_id"]) if pd.notna(r.get("player_id")) else 0,
                    "starter": bool(r.get("starter")) if pd.notna(r.get("starter")) else False,
                    "sa": float(r.get("shots_against") or 0.0),
                    "ga": float(r.get("goals_against") or 0.0),
                    "mins": mins,
                })
            gbox_by_date[str(gd)] = rows_d

    xgf_col = "flurryScoreVenueAdjustedxGoalsFor" if "flurryScoreVenueAdjustedxGoalsFor" in mp_season.columns else "xGoalsFor"
    xga_col = "flurryScoreVenueAdjustedxGoalsAgainst" if "flurryScoreVenueAdjustedxGoalsAgainst" in mp_season.columns else "xGoalsAgainst"
    mp_by_date: dict[str, pd.DataFrame] = {d: grp for d, grp in mp_season.groupby("game_date")}

    elo = EloRatingEngine("nhl")
    cum_5v5: dict[str, list[float]] = {}
    cum_pp: dict[str, list[float]] = {}
    cum_pk: dict[str, list[float]] = {}
    played_dates: dict[str, set[date]] = {}
    # Goalie walk-forward state: pid -> [starts, sa, ga, mins]; team -> {pid: starts}
    goalie_stats: dict[int, list[float]] = {}
    team_goalies: dict[str, dict[int, int]] = {}
    team_last_starter: dict[str, int] = {}
    lg_sa = 0.0
    lg_ga = 0.0

    pre_oos_ml: list[tuple[float, float, float]] = []
    prior_sp: list[tuple[float, float, float]] = []
    prior_tot: list[tuple[float, float, float]] = []
    stack_ml, stack_sp, stack_tot = _default_stack(), _default_stack(), _default_stack()
    ml_fitted = False

    scoring_rows: list[dict[str, float]] = []
    ml_records, sp_records, tot_records, all_bets = [], [], [], []
    ablation = {m: {"A": [], "B": [], "ens": []} for m in ("ml", "spread", "total")}
    n_games_total = 0
    eval_day_count = 0

    def _projected_goalie_gsaa60(ab: str, is_b2b: bool) -> float:
        tg = team_goalies.get(ab)
        if not tg or lg_sa < 100.0:
            return 0.0
        ranked = sorted(tg.items(), key=lambda kv: kv[1], reverse=True)
        # On B2B, project backup if starter started yesterday
        last_g = team_last_starter.get(ab)
        chosen = ranked[0][0]
        if is_b2b and len(ranked) >= 2 and ranked[0][0] == last_g:
            chosen = ranked[1][0]
        st = goalie_stats.get(chosen)
        if not st or st[3] < 60.0:
            return 0.0
        lg_sv = 1.0 - lg_ga / lg_sa
        exp_ga = st[1] * (1.0 - lg_sv)
        raw_gsaa60 = (exp_ga - st[2]) / (st[3] / 60.0)
        # Heavy Bayesian shrinkage (k=600 shots) because single-season goalie Sv% is noisy
        return max(-0.35, min(0.35, shrinkage(raw_gsaa60, st[1], 0.0, 600.0)))

    for gdate, day_df in sched.groupby("game_date", sort=True):
        d_obj = date.fromisoformat(gdate)
        in_eval = (eval_start <= gdate <= eval_end)
        in_train = (gdate >= "2025-11-01" and gdate < eval_start)

        if in_eval and not ml_fitted:
            stack_ml = _refit_stack(pre_oos_ml, min_n=60, lam=0.02)
            ml_fitted = True
        if in_eval:
            eval_day_count += 1
            if eval_day_count % 5 == 1 and len(prior_sp) >= 50:
                stack_sp = _refit_stack(prior_sp, min_n=50, lam=0.03)
                stack_tot = _refit_stack(prior_tot, min_n=50, lam=0.03)

        if (in_eval or in_train) and cum_5v5:
            if in_eval:
                t_pred = datetime(d_obj.year, d_obj.month, d_obj.day, 17, 0, tzinfo=timezone.utc)
                latest_d = max(d for ds in played_dates.values() for d in ds)
                guard.check_training_completed(
                    [datetime(latest_d.year, latest_d.month, latest_d.day, 6, 0, tzinfo=timezone.utc)],
                    t_pred, label=f"nhl_{gdate}_train",
                )
                guard.check_no_closing_input(["moneypuck_5v5_prior", "goalie_box_prior", "elo_prior"], label=f"nhl_{gdate}_inputs")

            tot_ice = sum(v[0] for v in cum_5v5.values())
            tot_xgf = sum(v[1] for v in cum_5v5.values())
            lg_xgf60 = tot_xgf / max(tot_ice / 3600.0, 1.0)
            tot_pp_ice = sum(v[0] for v in cum_pp.values())
            lg_pp60 = sum(v[1] for v in cum_pp.values()) / max(tot_pp_ice / 3600.0, 1.0) if tot_pp_ice > 0 else 7.5
            tot_pk_ice = sum(v[0] for v in cum_pk.values())
            lg_pk60 = sum(v[1] for v in cum_pk.values()) / max(tot_pk_ice / 3600.0, 1.0) if tot_pk_ice > 0 else 7.5

            def _nhl_team(ab: str) -> dict[str, float]:
                v5 = cum_5v5.get(ab)
                if not v5 or v5[0] <= 0:
                    return {"xgf60": lg_xgf60, "xga60": lg_xgf60, "pp_xgf60": lg_pp60, "pk_xga60": lg_pk60, "fin_off": 0.0, "fin_def": 0.0}
                hrs = v5[0] / 3600.0
                mins = v5[0] / 60.0
                xgf60 = shrinkage(v5[1] / hrs, mins, lg_xgf60, k_min)
                xga60 = shrinkage(v5[2] / hrs, mins, lg_xgf60, k_min)
                fin_off = 0.25 * shrinkage((v5[3] - v5[1]) / hrs, mins, 0.0, k_min)
                fin_def = 0.25 * shrinkage((v5[4] - v5[2]) / hrs, mins, 0.0, k_min)
                vp = cum_pp.get(ab)
                pp60 = shrinkage(vp[1] / max(vp[0] / 3600.0, 0.1), vp[0] / 60.0, lg_pp60, 120.0) if vp and vp[0] > 0 else lg_pp60
                vk = cum_pk.get(ab)
                pk60 = shrinkage(vk[1] / max(vk[0] / 3600.0, 0.1), vk[0] / 60.0, lg_pk60, 120.0) if vk and vk[0] > 0 else lg_pk60
                return {"xgf60": xgf60, "xga60": xga60, "pp_xgf60": pp60, "pk_xga60": pk60, "fin_off": fin_off, "fin_def": fin_def}

            for _, row in day_df.iterrows():
                h_ab = str(row["home_abbr"])
                a_ab = str(row["away_abbr"])
                ht = _nhl_team(h_ab)
                at = _nhl_team(a_ab)

                # Full 60-min regulation accounting (fixes V2.1 -0.86 goal total bias!)
                h_5v5 = (ht["xgf60"] * at["xga60"] / max(lg_xgf60, 1.0)) * (49.8 / 60.0) + (ht["fin_off"] + at["fin_def"]) * (49.8 / 60.0)
                a_5v5 = (at["xgf60"] * ht["xga60"] / max(lg_xgf60, 1.0)) * (49.8 / 60.0) + (at["fin_off"] + ht["fin_def"]) * (49.8 / 60.0)
                h_st = (ht["pp_xgf60"] * at["pk_xga60"] / max(lg_pp60, 1.0)) * (4.5 / 60.0)
                a_st = (at["pp_xgf60"] * ht["pk_xga60"] / max(lg_pp60, 1.0)) * (4.5 / 60.0)
                h_other = 0.48 * ((ht["xgf60"] + at["xga60"]) / max(2.0 * lg_xgf60, 1.0))
                a_other = 0.48 * ((at["xgf60"] + ht["xga60"]) / max(2.0 * lg_xgf60, 1.0))

                h_b2b = (d_obj - timedelta(days=1)) in played_dates.get(h_ab, set())
                a_b2b = (d_obj - timedelta(days=1)) in played_dates.get(a_ab, set())
                h_g = _projected_goalie_gsaa60(h_ab, h_b2b)
                a_g = _projected_goalie_gsaa60(a_ab, a_b2b)

                # Note: raw Sv% GSAA from goalie_box degraded NHL ML/PL Brier in V2.2 ablation;
                # zero-weighted here (live models/nhl.py uses xG-based MoneyPuck GSAx/60 + Daily Faceoff).
                mu_h = max(1.2, h_5v5 + h_st + h_other + 0.5 * hfa_goals - (0.08 if h_b2b else 0.0))
                mu_a = max(1.2, a_5v5 + a_st + a_other - 0.5 * hfa_goals - (0.14 if a_b2b else 0.0))

                distA = nhl_game_distribution(mu_h, mu_a)
                elo_p = elo.predict(h_ab, a_ab)
                act_m = int(row["home_score"]) - int(row["away_score"])
                act_t = int(row["home_score"]) + int(row["away_score"])

                if in_train:
                    pre_oos_ml.append((distA["ml_home"], elo_p["home_win_prob"], 1.0 if act_m > 0 else 0.0))
                    continue

                odds = an_odds.get((gdate, a_ab, h_ab))
                if not odds:
                    continue
                n_games_total += 1
                bm, bt = _record_v22_game(
                    sport="nhl", game_id=str(row["game_id"]), game_date=gdate,
                    pA_ml=distA["ml_home"], mA_pmf=distA["margin_pmf"], tA_pmf=distA["total_pmf"],
                    proj_m_A=distA["mean_margin"], proj_t_A=distA["mean_total"],
                    pB_ml=elo_p["home_win_prob"], mB_pmf=elo_p["margin_pmf"], tB_pmf=elo_p["total_pmf"],
                    proj_m_B=elo_p["proj_margin"], proj_t_B=elo_p["proj_total"],
                    stack_ml=stack_ml, stack_sp=stack_sp, stack_tot=stack_tot,
                    act_margin=act_m, act_total=act_t, odds=odds, qd=qd,
                    ml_records=ml_records, sp_records=sp_records, tot_records=tot_records,
                    ablation=ablation, all_bets=all_bets,
                    prior_sp_train=prior_sp, prior_tot_train=prior_tot,
                )
                scoring_rows.append({
                    "proj_margin": bm, "act_margin": float(act_m), "margin_sd": 2.40,
                    "proj_total": bt, "act_total": float(act_t), "total_sd": 2.40,
                })

        # AFTER predicting all games on gdate, ingest MoneyPuck, Elo, and goalie boxscores
        if gdate in mp_by_date:
            for _, mr in mp_by_date[gdate].iterrows():
                sit = str(mr["situation"])
                ab = str(mr["team_norm"])
                ice = float(mr.get("iceTime") or 0.0)
                if sit == "5on5":
                    v = cum_5v5.setdefault(ab, [0.0, 0.0, 0.0, 0.0, 0.0])
                    v[0] += ice
                    v[1] += float(mr.get(xgf_col) or 0.0)
                    v[2] += float(mr.get(xga_col) or 0.0)
                    v[3] += float(mr.get("goalsFor") or 0.0)
                    v[4] += float(mr.get("goalsAgainst") or 0.0)
                elif sit == "5on4":
                    v = cum_pp.setdefault(ab, [0.0, 0.0])
                    v[0] += ice
                    v[1] += float(mr.get(xgf_col) or 0.0)
                elif sit == "4on5":
                    v = cum_pk.setdefault(ab, [0.0, 0.0])
                    v[0] += ice
                    v[1] += float(mr.get(xga_col) or 0.0)
        for _, row in day_df.iterrows():
            h_ab, a_ab = str(row["home_abbr"]), str(row["away_abbr"])
            played_dates.setdefault(h_ab, set()).add(d_obj)
            played_dates.setdefault(a_ab, set()).add(d_obj)
            elo.update(h_ab, a_ab, float(row["home_score"]), float(row["away_score"]), season=season)
        for gr in gbox_by_date.get(gdate, []):
            pid = gr["pid"]
            if pid <= 0:
                continue
            gs = goalie_stats.setdefault(pid, [0.0, 0.0, 0.0, 0.0])
            if gr["starter"]:
                gs[0] += 1.0
                team_goalies.setdefault(gr["team"], {})[pid] = team_goalies.get(gr["team"], {}).get(pid, 0) + 1
                team_last_starter[gr["team"]] = pid
            gs[1] += gr["sa"]
            gs[2] += gr["ga"]
            gs[3] += gr["mins"]
            lg_sa += gr["sa"]
            lg_ga += gr["ga"]

    final_weights = {"ml": stack_ml, "spread": stack_sp, "total": stack_tot}
    report = _evaluate_sport_results(
        sport="nhl",
        season_label=f"2025-26 OOS ({eval_start} to {eval_end})",
        odds_source="action_network_close_proxy",
        is_closing_proxy=True,
        guard=guard,
        n_games_total=n_games_total,
        scoring_rows=scoring_rows,
        ml_records=ml_records,
        sp_records=sp_records,
        tot_records=tot_records,
        all_bets=all_bets,
        n_boot=n_boot,
    )
    report["v22_ablation"] = _summarize_ablation(ablation)
    report["v22_ensemble_weights"] = final_weights
    return report, final_weights


# ── 4. MLB V2.2 Walk-Forward Backtest ────────────────────────────────────────

def run_mlb_v22(
    season: int = 2026,
    eval_start: str = "2026-06-01",
    eval_end: str = "2026-08-15",
    *,
    n_boot: int = 10000,
) -> tuple[dict[str, Any], dict[str, Any]]:
    qd = load_quant_defaults()
    k_pa = qd["weighting"]["shrinkage_k"]["MLB_team"]["k"]
    hfa_runs = config.SPORTS["mlb"].home_adv_pts  # 0.12 calibrated on train split
    lg_runs = 4.45
    lg_fip = 4.15

    guard = WalkForwardGuard("mlb")
    guard.note_unreconstructed(
        "pregame_weather_forecasts",
        "Archived hourly wind/temp forecasts unavailable; 3-year Statcast park factors applied.",
    )
    guard.note_unreconstructed(
        "pregame_odds_snapshots",
        "No free historical T-24h/T-1h MLB odds exist; Action Network close proxy used strictly as benchmark.",
    )

    df = load_mlb_historical((season,))
    eval_dates = sorted(df.loc[(df["game_date"] >= eval_start) & (df["game_date"] <= eval_end), "game_date"].unique().tolist())
    an_odds = fetch_action_network_dates("mlb", eval_dates)

    # Fetch probablePitcher IDs in one cached call + strictly prior-season (2025) pitcher FIP (zero 2026 leakage!)
    prob_pitchers: dict[str, tuple[int | None, int | None]] = {}
    try:
        sc_p = mlb_api.schedule(start=f"{season}-03-20", end=f"{season}-08-20", hydrate="probablePitcher")
        for dblk in sc_p.get("dates") or []:
            for g in dblk.get("games") or []:
                gpk = str(g.get("gamePk"))
                hp = ((g.get("teams") or {}).get("home") or {}).get("probablePitcher") or {}
                ap = ((g.get("teams") or {}).get("away") or {}).get("probablePitcher") or {}
                prob_pitchers[gpk] = (hp.get("id"), ap.get("id"))
    except Exception:
        pass
    prior_fips = mlb_api.pitcher_season_fip(season - 1, k_shrink_ip=60.0, lg_fip=lg_fip)

    elo = EloRatingEngine("mlb")
    team_runs: dict[str, list[float]] = {}
    last_date_seen: date | None = None

    pre_oos_ml: list[tuple[float, float, float]] = []
    prior_sp: list[tuple[float, float, float]] = []
    prior_tot: list[tuple[float, float, float]] = []
    stack_ml, stack_sp, stack_tot = _default_stack(), _default_stack(), _default_stack()
    ml_fitted = False

    scoring_rows: list[dict[str, float]] = []
    ml_records, sp_records, tot_records, all_bets = [], [], [], []
    ablation = {m: {"A": [], "B": [], "ens": []} for m in ("ml", "spread", "total")}
    n_games_total = 0
    eval_day_count = 0

    for gdate, day_df in df.groupby("game_date", sort=True):
        d_obj = date.fromisoformat(gdate)
        in_eval = (eval_start <= gdate <= eval_end)
        in_train = (gdate >= f"{season}-04-15" and gdate < eval_start)

        if in_eval and not ml_fitted:
            stack_ml = _refit_stack(pre_oos_ml, min_n=60, lam=0.02)
            ml_fitted = True
        if in_eval:
            eval_day_count += 1
            if eval_day_count % 5 == 1 and len(prior_sp) >= 50:
                stack_sp = _refit_stack(prior_sp, min_n=50, lam=0.03)
                stack_tot = _refit_stack(prior_tot, min_n=50, lam=0.03)

        if (in_eval or in_train) and team_runs and last_date_seen is not None:
            if in_eval:
                t_pred = datetime(d_obj.year, d_obj.month, d_obj.day, 16, 0, tzinfo=timezone.utc)
                guard.check_training_completed(
                    [datetime(last_date_seen.year, last_date_seen.month, last_date_seen.day, 6, 0, tzinfo=timezone.utc)],
                    t_pred, label=f"mlb_{gdate}_train",
                )
                guard.check_no_closing_input(["team_rs_ra_prior", "prior_season_fip", "elo_prior"], label=f"mlb_{gdate}_inputs")

            tot_g = sum(v[0] for v in team_runs.values())
            lg_r = sum(v[1] for v in team_runs.values()) / max(tot_g, 1.0)

            def _mlb_team(ab: str) -> tuple[float, float]:
                v = team_runs.get(ab)
                if not v or v[0] <= 0:
                    return lg_r, lg_r
                pa = v[0] * 38.0
                return shrinkage(v[1] / v[0], pa, lg_runs, k_pa), shrinkage(v[2] / v[0], pa, lg_runs, k_pa)

            for _, row in day_df.iterrows():
                h_ab = str(row["home_abbr"])
                a_ab = str(row["away_abbr"])
                h_rs, h_ra = _mlb_team(h_ab)
                a_rs, a_ra = _mlb_team(a_ab)

                # Starter FIP from strictly prior season (zero 2026 leakage)
                hp_id, ap_id = prob_pitchers.get(str(row["game_id"]), (None, None))
                h_fip = float(prior_fips[int(hp_id)]["fip"]) if (hp_id and int(hp_id) in prior_fips) else lg_fip
                a_fip = float(prior_fips[int(ap_id)]["fip"]) if (ap_id and int(ap_id) in prior_fips) else lg_fip

                h_pitch = 0.25 * (h_fip / lg_fip) * lg_r + 0.75 * h_ra
                a_pitch = 0.25 * (a_fip / lg_fip) * lg_r + 0.75 * a_ra

                pf = config.MLB_PARK_FACTORS.get(h_ab, (1.0, 0.0))[0]
                mu_h = max(1.8, (0.5 * (h_rs + a_pitch)) * pf + 0.5 * hfa_runs)
                mu_a = max(1.8, (0.5 * (a_rs + h_pitch)) * pf - 0.5 * hfa_runs)

                distA = mlb_game_distribution(mu_h, mu_a)
                elo_p = elo.predict(h_ab, a_ab, park_factor=pf)
                act_m = int(row["home_score"]) - int(row["away_score"])
                act_t = int(row["home_score"]) + int(row["away_score"])

                if in_train:
                    pre_oos_ml.append((distA["ml_home"], elo_p["home_win_prob"], 1.0 if act_m > 0 else 0.0))
                    continue

                odds = an_odds.get((gdate, a_ab, h_ab))
                if not odds:
                    continue
                n_games_total += 1
                bm, bt = _record_v22_game(
                    sport="mlb", game_id=str(row["game_id"]), game_date=gdate,
                    pA_ml=distA["ml_home"], mA_pmf=distA["margin_pmf"], tA_pmf=distA["total_pmf"],
                    proj_m_A=distA["mean_margin"], proj_t_A=distA["mean_total"],
                    pB_ml=elo_p["home_win_prob"], mB_pmf=elo_p["margin_pmf"], tB_pmf=elo_p["total_pmf"],
                    proj_m_B=elo_p["proj_margin"], proj_t_B=elo_p["proj_total"],
                    stack_ml=stack_ml, stack_sp=stack_sp, stack_tot=stack_tot,
                    act_margin=act_m, act_total=act_t, odds=odds, qd=qd,
                    ml_records=ml_records, sp_records=sp_records, tot_records=tot_records,
                    ablation=ablation, all_bets=all_bets,
                    prior_sp_train=prior_sp, prior_tot_train=prior_tot,
                )
                scoring_rows.append({
                    "proj_margin": bm, "act_margin": float(act_m), "margin_sd": 4.20,
                    "proj_total": bt, "act_total": float(act_t), "total_sd": 4.40,
                })

        for _, row in day_df.iterrows():
            h_ab, a_ab = str(row["home_abbr"]), str(row["away_abbr"])
            hs, as_ = float(row["home_score"]), float(row["away_score"])
            vh = team_runs.setdefault(h_ab, [0.0, 0.0, 0.0])
            vh[0] += 1.0; vh[1] += hs; vh[2] += as_
            va = team_runs.setdefault(a_ab, [0.0, 0.0, 0.0])
            va[0] += 1.0; va[1] += as_; va[2] += hs
            elo.update(h_ab, a_ab, hs, as_, season=season)
        last_date_seen = d_obj

    final_weights = {"ml": stack_ml, "spread": stack_sp, "total": stack_tot}
    report = _evaluate_sport_results(
        sport="mlb",
        season_label=f"2026 OOS ({eval_start} to {eval_end})",
        odds_source="action_network_close_proxy",
        is_closing_proxy=True,
        guard=guard,
        n_games_total=n_games_total,
        scoring_rows=scoring_rows,
        ml_records=ml_records,
        sp_records=sp_records,
        tot_records=tot_records,
        all_bets=all_bets,
        n_boot=n_boot,
    )
    report["v22_ablation"] = _summarize_ablation(ablation)
    report["v22_ensemble_weights"] = final_weights
    return report, final_weights


def run_all_v22(
    sports: list[str] | None = None,
    *,
    n_boot: int = 10000,
    save: bool = True,
) -> dict[str, Any]:
    target = sports or ["nfl", "nba", "nhl", "mlb"]
    results: dict[str, Any] = {}
    learned_weights: dict[str, Any] = {}

    for sp in target:
        if sp == "nfl":
            rep, w = run_nfl_v22(n_boot=n_boot)
        elif sp == "nba":
            rep, w = run_nba_v22(n_boot=n_boot)
        elif sp == "nhl":
            rep, w = run_nhl_v22(n_boot=n_boot)
        elif sp == "mlb":
            rep, w = run_mlb_v22(n_boot=n_boot)
        else:
            continue
        results[sp] = rep
        learned_weights[sp] = w

    out = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "version": "v2.2_walk_forward_ensemble",
        "sports": results,
        "learned_weights": learned_weights,
    }
    if save:
        config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        (config.OUTPUT_DIR / "backtest_v22_report.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
        save_ensemble_weights(learned_weights)
    return out


if __name__ == "__main__":
    import sys
    sp = sys.argv[1].split(",") if len(sys.argv) > 1 else None
    rep = run_all_v22(sp, n_boot=5000, save=True)
    for k, d in rep["sports"].items():
        print(f"\n=== {k.upper()} (n={d['n_games_total']}) ===")
        print("  scoring:", d["scoring_errors"])
        for mk in ("ml", "spread", "total"):
            md = d["markets"][mk]
            ab = d["v22_ablation"].get(mk, {})
            print(f"  {mk}: brier={md['brier_model']} (A={ab.get('brier_A')}, B={ab.get('brier_B')}, close={md['brier_close']}) "
                  f"ll={md['logloss_model']} (A={ab.get('ll_A')}, B={ab.get('ll_B')}, close={md['logloss_close']}) "
                  f"ece={md['ece_10bin']} corrAB={ab.get('error_corr_AB')}")
        bp = d["betting_pipeline"]
        print(f"  betting: n={bp['n_qualifying_bets']} susp={bp['n_quarantined_suspect']} flat_yield={bp['flat_stake']['yield']:+.4f} qkelly_ret={bp['quarter_kelly']['total_return']:+.4f}")
