"""V2.1 Multi-Sport Strictly Walk-Forward Backtest Runner.

Evaluates V2.0 projection engines chronologically out-of-sample across:
  - NFL (2025 & 2026 regular-season weeks 5-15, nflverse PBP + weekly injuries, no observed weather)
  - NBA (2025-26 regular season OOS window, sportsdataverse team_game_logs + Action Network close proxy)
  - NHL (2025-26 regular season OOS window, MoneyPuck 5v5/ST game-by-game + Action Network close proxy)
  - MLB (2026 regular season OOS window, statsapi schedule + Statcast park factors + Action Network close proxy)

Also evaluates ML_OUTLIER_LOGIT sensitivity (0.60 vs 0.35) on historical multi-book Action Network quotes.
"""
from __future__ import annotations

import json
import math
import statistics
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

import config
from backtest.guards import WalkForwardGuard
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
    brier_skill_score,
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
from backtest_nfl import build_weekly_injuries, parse_nflverse_kickoff_utc
from data.types import Game, TeamSide
from markets.kelly import expected_value_push, stake_fraction_push
from markets.odds import devig_two_way
from models.base import GameContext
from models.distributions import (
    clip_prob,
    conditional_win_prob,
    game_pmfs,
    load_quant_defaults,
    logit,
    mlb_game_distribution,
    nba_margin_pmf,
    nhl_game_distribution,
    settle_moneyline,
    settle_spread,
    settle_total,
    shrinkage,
)
from models.nfl import NFLEngine

ET = ZoneInfo(config.LOCAL_TZ)


def _assign_tier(ev: float, market: str, qd: dict[str, Any]) -> str:
    """Assign V2 alert tier: watch | actionable | strong | suspect | none."""
    alerts_cfg = qd["alerts"]
    tiers = alerts_cfg["tiers"]
    s_cap = alerts_cfg.get("sanity_cap", {})
    cap = s_cap.get("moneyline_max_ev", 0.15) if market == "ml" else s_cap.get("spread_total_max_ev", 0.12)
    if ev > cap:
        return "suspect"
    if ev >= tiers["strong"]["min_ev"]:
        return "strong"
    if ev >= tiers["actionable"]["min_ev"]:
        return "actionable"
    if ev >= tiers["watch"]["min_ev"]:
        return "watch"
    return "none"


def _ev_bucket(bet: dict[str, Any]) -> str:
    ev = float(bet["ev"])
    if ev < 0.0:
        return "<0%"
    if ev < 0.015:
        return "0-1.5%"
    if ev < 0.03:
        return "1.5-3%"
    if ev < 0.05:
        return "3-5%"
    if ev < 0.08:
        return "5-8%"
    if ev <= 0.12:
        return "8-12%"
    return ">12%_suspect"


def _simulate_kelly_portfolio(
    bets: list[dict[str, Any]],
    *,
    per_bet_cap: float = 0.01,
    per_game_cap: float = 0.015,
    per_day_cap: float = 0.05,
    kelly_mult: float = 0.25,
) -> dict[str, Any]:
    """Simulate chronological fractional-Kelly bankroll with exact V2 exposure caps."""
    if not bets:
        return equity_and_drawdown([], start_bankroll=1.0, flat_units=False)

    # V2.5 Priority 10: order-invariant proportional game & day cap scaling (replaces greedy alphabetical capping)
    from models.simulator import apply_exposure_caps

    by_date: dict[str, list[dict[str, Any]]] = {}
    for b in bets:
        by_date.setdefault(str(b["date"]), []).append(b)

    bankroll = 1.0
    stakes: list[float] = []
    rets: list[float] = []
    dates: list[str] = []

    for d in sorted(by_date.keys()):
        day_bets = by_date[d]
        raw_fracs = [
            0.0 if b.get("tier") in ("watch", "suspect", "none") else stake_fraction_push(
                b["p_win"], b["p_loss"], b["american_odds"],
                fraction=kelly_mult, max_stake=per_bet_cap,
            )
            for b in day_bets
        ]
        gids = [str(b["game_id"]) for b in day_bets]
        capped_fracs = apply_exposure_caps(raw_fracs, gids, cap_game=per_game_cap, cap_day=per_day_cap)
        day_pnl = 0.0
        for b, frac in zip(day_bets, capped_fracs):
            if frac <= 1e-9:
                continue
            stake = bankroll * frac
            day_pnl += stake * b["profit"]
            stakes.append(stake)
            rets.append(b["profit"])
            dates.append(d)
        bankroll = max(1e-6, bankroll + day_pnl)

    return equity_and_drawdown(rets, dates=dates, stakes=stakes, start_bankroll=1.0, flat_units=False)


def _evaluate_market_records(
    records: list[dict[str, Any]],
    *,
    n_boot: int = 10000,
    seed: int = 42,
) -> dict[str, Any]:
    """Compute proper scoring rules, calibration, and paired bootstrap vs close for one market."""
    non_push = [r for r in records if not r.get("is_push", False)]
    n_total = len(records)
    n_push = n_total - len(non_push)
    if not non_push:
        return {"n_total": n_total, "n_settled": 0, "n_pushes_or_ties": n_push}

    p_m = np.array([r["p_model"] for r in non_push], dtype=float)
    p_c = np.array([r["p_close"] for r in non_push], dtype=float)
    y = np.array([r["y"] for r in non_push], dtype=float)
    clusters = [r["date"] for r in non_push]

    base_rate = float(np.mean(y))
    bs_m = brier_score(p_m, y)
    bs_c = brier_score(p_c, y)
    bs_b = brier_score(np.full_like(y, base_rate), y)
    ll_m = log_loss(p_m, y)
    ll_c = log_loss(p_c, y)

    # Paired per-game differences (negative favors model)
    p_m_c = np.clip(p_m, 1e-6, 1.0 - 1e-6)
    p_c_c = np.clip(p_c, 1e-6, 1.0 - 1e-6)
    d_bs = (p_m - y) ** 2 - (p_c - y) ** 2
    d_ll = -(y * np.log(p_m_c) + (1.0 - y) * np.log(1.0 - p_m_c)) + (
        y * np.log(p_c_c) + (1.0 - y) * np.log(1.0 - p_c_c)
    )
    boot_bs = paired_cluster_bootstrap(d_bs, clusters, n_boot=n_boot, seed=seed, alternative="less")
    boot_ll = paired_cluster_bootstrap(d_ll, clusters, n_boot=n_boot, seed=seed + 1, alternative="less")
    cal = ece_and_reliability(p_m, y, n_bins=10, n_min=30)

    # Directional record (pick side where p_model > p_close)
    dir_w = dir_l = dir_p = 0
    for r in records:
        if abs(r["p_model"] - r["p_close"]) < 1e-9:
            continue
        if r.get("is_push", False):
            dir_p += 1
            continue
        pick_pos = r["p_model"] > r["p_close"]
        won = (r["y"] == 1.0) if pick_pos else (r["y"] == 0.0)
        if won:
            dir_w += 1
        else:
            dir_l += 1

    return {
        "n_total": n_total,
        "n_settled": len(non_push),
        "n_pushes_or_ties": n_push,
        "brier_model": round(bs_m, 4),
        "brier_close": round(bs_c, 4),
        "brier_base": round(bs_b, 4),
        "bss_vs_base": round(brier_skill_score(bs_m, bs_b), 4),
        "bss_vs_close": round(brier_skill_score(bs_m, bs_c), 4),
        "logloss_model": round(ll_m, 4),
        "logloss_close": round(ll_c, 4),
        "lls_vs_close": round(log_loss_skill(ll_m, ll_c), 4),
        "ece_10bin": cal["ece"],
        "mce": cal["mce"],
        "decile_ece": cal["decile_ece"],
        "cal_intercept": cal["cal_intercept"],
        "cal_slope": cal["cal_slope"],
        "directional_record": f"{dir_w}-{dir_l}-{dir_p}",
        "directional_hit_rate": round(dir_w / max(dir_w + dir_l, 1), 4),
        "boot_delta_brier_vs_close": boot_bs,
        "boot_delta_logloss_vs_close": boot_ll,
    }


def _evaluate_sport_results(
    sport: str,
    season_label: str,
    odds_source: str,
    is_closing_proxy: bool,
    guard: WalkForwardGuard,
    n_games_total: int,
    scoring_rows: list[dict[str, float]],
    ml_records: list[dict[str, Any]],
    sp_records: list[dict[str, Any]],
    tot_records: list[dict[str, Any]],
    all_bets: list[dict[str, Any]],
    *,
    n_boot: int = 10000,
    seed: int = 42,
) -> dict[str, Any]:
    """Assemble full V2.1 report block for one sport."""
    markets_eval = {
        "ml": _evaluate_market_records(ml_records, n_boot=n_boot, seed=seed),
        "spread": _evaluate_market_records(sp_records, n_boot=n_boot, seed=seed + 10),
        "total": _evaluate_market_records(tot_records, n_boot=n_boot, seed=seed + 20),
    }

    # Holm correction across the 3 markets for Delta Log-Loss vs close
    ll_pvals = []
    ll_keys = []
    for mk in ("ml", "spread", "total"):
        b = markets_eval[mk].get("boot_delta_logloss_vs_close")
        if b and not math.isnan(b["p_value"]):
            ll_pvals.append(b["p_value"])
            ll_keys.append(mk)
    if ll_pvals:
        adj = holm_correction(ll_pvals)
        for mk, ap in zip(ll_keys, adj):
            markets_eval[mk]["boot_delta_logloss_vs_close"]["p_value_holm"] = ap

    # Scoring errors
    sc_err = scoring_errors(
        [r["proj_margin"] for r in scoring_rows],
        [r["act_margin"] for r in scoring_rows],
        [r["proj_total"] for r in scoring_rows],
        [r["act_total"] for r in scoring_rows],
        margin_sds=[r["margin_sd"] for r in scoring_rows],
        total_sds=[r["total_sd"] for r in scoring_rows],
    )

    # Qualifying non-suspect bets (watch, actionable, strong)
    qual_bets = [b for b in all_bets if b["tier"] in ("watch", "actionable", "strong")]
    suspect_bets = [b for b in all_bets if b["tier"] == "suspect"]

    flat_eq = equity_and_drawdown(
        [b["profit"] for b in qual_bets],
        dates=[b["date"] for b in qual_bets],
        flat_units=True,
    )
    kelly_eq = _simulate_kelly_portfolio(qual_bets)
    boot_roi = paired_cluster_bootstrap(
        [b["profit"] for b in qual_bets],
        [b["date"] for b in qual_bets],
        n_boot=min(n_boot, 5000),
        seed=seed + 30,
        alternative="greater",
    )

    return {
        "sport": sport,
        "period": season_label,
        "odds_source": odds_source,
        "is_closing_proxy": is_closing_proxy,
        "betting_price_caveat": (
            "Simulated bets are priced at closing/closing-proxy lines with full vig "
            "(conservative stress test; no free historical pre-game T-24h/T-1h odds exist)."
        ),
        "n_games_total": n_games_total,
        "guard_audit": guard.summary(),
        "scoring_errors": sc_err,
        "markets": markets_eval,
        "betting_pipeline": {
            "n_qualifying_bets": len(qual_bets),
            "n_quarantined_suspect": len(suspect_bets),
            "flat_stake": flat_eq,
            "quarter_kelly": kelly_eq,
            "boot_flat_roi_gt_0": boot_roi,
            "by_tier": roi_by_buckets(all_bets, lambda b: b["tier"], min_sample=100, n_boot=2000, seed=seed + 40),
            "by_ev_bucket": roi_by_buckets(all_bets, _ev_bucket, min_sample=100, n_boot=2000, seed=seed + 50),
            "by_market": roi_by_buckets(qual_bets, lambda b: b["market"], min_sample=100, n_boot=2000, seed=seed + 60),
        },
    }


def _record_game_markets_and_bets(
    *,
    sport: str,
    game_id: str,
    game_date: str,
    proj_margin: float,
    proj_total: float,
    margin_pmf: dict[int, float],
    total_pmf: dict[int, float],
    home_win_prob: float,
    act_margin: int,
    act_total: int,
    odds: dict[str, Any],
    qd: dict[str, Any],
    ml_records: list[dict[str, Any]],
    sp_records: list[dict[str, Any]],
    tot_records: list[dict[str, Any]],
    all_bets: list[dict[str, Any]],
) -> None:
    """Evaluate ML, Spread/PL/RL, and Total against closing-proxy odds and log simulated bets."""
    # 1. Moneyline
    ml_h = odds.get("ml_home")
    ml_a = odds.get("ml_away")
    if ml_h is not None and ml_a is not None and ml_h != 0 and ml_a != 0:
        p_close_h, p_close_a = devig_two_way(ml_h, ml_a, "power")
        is_tie = (act_margin == 0)
        ml_records.append({
            "date": game_date, "game_id": game_id,
            "p_model": clip_prob(home_win_prob),
            "p_close": clip_prob(p_close_h),
            "y": 1.0 if act_margin > 0 else 0.0,
            "is_push": is_tie,
        })
        # Check higher-EV side
        d_h, d_a = american_to_decimal(ml_h), american_to_decimal(ml_a)
        ev_h = expected_value_push(home_win_prob, 1.0 - home_win_prob, ml_h)
        ev_a = expected_value_push(1.0 - home_win_prob, home_win_prob, ml_a)
        if ev_h >= ev_a:
            tier = _assign_tier(ev_h, "ml", qd)
            if tier != "none":
                out = "push" if is_tie else ("win" if act_margin > 0 else "loss")
                all_bets.append({
                    "date": game_date, "game_id": game_id, "market": "ml", "side": "home",
                    "tier": tier, "ev": ev_h, "p_win": home_win_prob, "p_loss": 1.0 - home_win_prob,
                    "dec_odds": d_h, "american_odds": ml_h, "outcome": out, "profit": settle_bet_profit(out, d_h),
                })
        else:
            tier = _assign_tier(ev_a, "ml", qd)
            if tier != "none":
                out = "push" if is_tie else ("win" if act_margin < 0 else "loss")
                all_bets.append({
                    "date": game_date, "game_id": game_id, "market": "ml", "side": "away",
                    "tier": tier, "ev": ev_a, "p_win": 1.0 - home_win_prob, "p_loss": home_win_prob,
                    "dec_odds": d_a, "american_odds": ml_a, "outcome": out, "profit": settle_bet_profit(out, d_a),
                })

    # 2. Spread / Puck Line / Run Line
    sp_h = odds.get("spread_home")
    sp_h_odds = odds.get("spread_home_odds", -110.0)
    sp_a_odds = odds.get("spread_away_odds", -110.0)
    if sp_h is not None and sp_h_odds and sp_a_odds:
        p_close_h, _ = devig_two_way(sp_h_odds, sp_a_odds, "multiplicative" if abs(sp_h_odds - sp_a_odds) <= 25 else "power")
        pw_h, pp_h, pl_h = settle_spread(margin_pmf, sp_h)
        p_cond_h = conditional_win_prob(pw_h, pl_h)
        res = act_margin + sp_h
        is_push = abs(res) < 1e-9
        sp_records.append({
            "date": game_date, "game_id": game_id,
            "p_model": clip_prob(p_cond_h),
            "p_close": clip_prob(p_close_h),
            "y": 1.0 if res > 0 else 0.0,
            "is_push": is_push,
        })
        d_h, d_a = american_to_decimal(sp_h_odds), american_to_decimal(sp_a_odds)
        ev_h = expected_value_push(pw_h, pl_h, sp_h_odds)
        ev_a = expected_value_push(pl_h, pw_h, sp_a_odds)
        if ev_h >= ev_a:
            tier = _assign_tier(ev_h, "spread", qd)
            if tier != "none":
                out = "push" if is_push else ("win" if res > 0 else "loss")
                all_bets.append({
                    "date": game_date, "game_id": game_id, "market": "spread", "side": "home",
                    "tier": tier, "ev": ev_h, "p_win": pw_h, "p_loss": pl_h,
                    "dec_odds": d_h, "american_odds": sp_h_odds, "outcome": out, "profit": settle_bet_profit(out, d_h),
                })
        else:
            tier = _assign_tier(ev_a, "spread", qd)
            if tier != "none":
                out = "push" if is_push else ("win" if res < 0 else "loss")
                all_bets.append({
                    "date": game_date, "game_id": game_id, "market": "spread", "side": "away",
                    "tier": tier, "ev": ev_a, "p_win": pl_h, "p_loss": pw_h,
                    "dec_odds": d_a, "american_odds": sp_a_odds, "outcome": out, "profit": settle_bet_profit(out, d_a),
                })

    # 3. Total
    tot = odds.get("total")
    ov_odds = odds.get("over_odds", -110.0)
    un_odds = odds.get("under_odds", -110.0)
    if tot is not None and ov_odds and un_odds:
        p_close_ov, _ = devig_two_way(ov_odds, un_odds, "multiplicative" if abs(ov_odds - un_odds) <= 25 else "power")
        pw_ov, pp_ov, pl_ov = settle_total(total_pmf, tot)
        p_cond_ov = conditional_win_prob(pw_ov, pl_ov)
        tres = act_total - tot
        is_push = abs(tres) < 1e-9
        tot_records.append({
            "date": game_date, "game_id": game_id,
            "p_model": clip_prob(p_cond_ov),
            "p_close": clip_prob(p_close_ov),
            "y": 1.0 if tres > 0 else 0.0,
            "is_push": is_push,
        })
        d_ov, d_un = american_to_decimal(ov_odds), american_to_decimal(un_odds)
        ev_ov = expected_value_push(pw_ov, pl_ov, ov_odds)
        ev_un = expected_value_push(pl_ov, pw_ov, un_odds)
        if ev_ov >= ev_un:
            tier = _assign_tier(ev_ov, "total", qd)
            if tier != "none":
                out = "push" if is_push else ("win" if tres > 0 else "loss")
                all_bets.append({
                    "date": game_date, "game_id": game_id, "market": "total", "side": "over",
                    "tier": tier, "ev": ev_ov, "p_win": pw_ov, "p_loss": pl_ov,
                    "dec_odds": d_ov, "american_odds": ov_odds, "outcome": out, "profit": settle_bet_profit(out, d_ov),
                })
        else:
            tier = _assign_tier(ev_un, "total", qd)
            if tier != "none":
                out = "push" if is_push else ("win" if tres < 0 else "loss")
                all_bets.append({
                    "date": game_date, "game_id": game_id, "market": "total", "side": "under",
                    "tier": tier, "ev": ev_un, "p_win": pl_ov, "p_loss": pw_ov,
                    "dec_odds": d_un, "american_odds": un_odds, "outcome": out, "profit": settle_bet_profit(out, d_un),
                })


# ── 1. NFL Walk-Forward Backtest ─────────────────────────────────────────────

def run_nfl_backtest(
    seasons: tuple[int, ...] = (2025, 2026),
    start_week: int = 5,
    end_week: int = 15,
    *,
    n_boot: int = 10000,
) -> dict[str, Any]:
    qd = load_quant_defaults()
    guard = WalkForwardGuard("nfl")
    guard.note_unreconstructed("pregame_weather_forecasts", "Archived hourly weather forecasts unavailable; strict dome/indoor metadata only (use_observed_weather=False).")
    guard.note_unreconstructed("pregame_odds_snapshots", "nflverse games.csv provides closing lines only; used strictly as benchmark/settlement.")

    hist = load_nfl_historical(seasons)
    games_df = hist["games_df"]

    scoring_rows: list[dict[str, float]] = []
    ml_records: list[dict[str, Any]] = []
    sp_records: list[dict[str, Any]] = []
    tot_records: list[dict[str, Any]] = []
    all_bets: list[dict[str, Any]] = []
    n_games_total = 0

    for season in seasons:
        pbp = hist["pbp_by_season"][season]
        inj_df = hist["inj_by_season"][season]
        sg = games_df[(games_df["season"] == season) & (games_df["game_type"] == "REG")].copy()

        for w in range(start_week, end_week + 1):
            wk = sg[(sg["week"] == w) & sg["home_score"].notna() & sg["away_score"].notna()]
            if wk.empty:
                continue

            # Walk-forward guard: verify prior-week training games strictly precede this week's earliest kickoff
            prior_g = sg[(sg["week"] < w) & sg["home_score"].notna()]
            wk_kickoffs = [parse_nflverse_kickoff_utc(r.get("gameday"), r.get("gametime")) for _, r in wk.iterrows()]
            t_pred_wk = min(wk_kickoffs) - timedelta(hours=1)
            prior_ends = [
                parse_nflverse_kickoff_utc(r.get("gameday"), r.get("gametime")) + timedelta(hours=3, minutes=30)
                for _, r in prior_g.iterrows()
                if parse_nflverse_kickoff_utc(r.get("gameday"), r.get("gametime")) + timedelta(hours=3, minutes=30) < t_pred_wk
            ]
            if prior_ends:
                guard.check_training_completed(prior_ends, t_pred_wk, label=f"nfl_{season}_w{w}_train")
            guard.check_no_closing_input(["pbp_epa_prior_weeks", "weekly_injury_report", "static_venue_dome"], label=f"nfl_{season}_w{w}_inputs")

            eng = NFLEngine(season=season, max_week=w - 1, pbp_df=pbp, games_df=games_df)
            wk_inj = build_weekly_injuries(inj_df, w)

            for _, row in wk.iterrows():
                n_games_total += 1
                h_nf = str(row["home_team"]).upper()
                a_nf = str(row["away_team"]).upper()
                h_espn = config.NFLVERSE_TO_ESPN.get(h_nf, h_nf)
                a_espn = config.NFLVERSE_TO_ESPN.get(a_nf, a_nf)
                kickoff_utc = parse_nflverse_kickoff_utc(row.get("gameday"), row.get("gametime"))
                gdate = str(row.get("gameday") or "")[:10]

                g = Game(
                    sport="nfl",
                    event_id=str(row["game_id"]),
                    start_utc=kickoff_utc,
                    status="FINAL",
                    home=TeamSide(team_id=h_espn, abbr=h_espn, name=h_espn),
                    away=TeamSide(team_id=a_espn, abbr=a_espn, name=a_espn),
                    neutral_site=str(row.get("location", "")).lower() == "neutral",
                )
                ctx = GameContext(injuries={
                    h_espn: wk_inj.get(h_espn, []),
                    a_espn: wk_inj.get(a_espn, []),
                })
                roof = str(row.get("roof") or "").lower()
                if roof in ("dome", "closed"):
                    ctx.weather = {"dome": True, "wind_mph": 0.0, "temp_f": 70.0, "precip_mm": 0.0, "snow_cm": 0.0}

                proj = eng.project(g, ctx)
                pmfs = game_pmfs("nfl", proj.proj_margin_home, proj.proj_total, sigma_margin_mult=proj.sigma_margin_mult, sigma_total_mult=proj.sigma_total_mult)
                m_pmf, t_pmf = pmfs["margin_pmf"], pmfs["total_pmf"]
                act_m = int(row["home_score"]) - int(row["away_score"])
                act_t = int(row["home_score"]) + int(row["away_score"])

                scoring_rows.append({
                    "proj_margin": proj.proj_margin_home, "act_margin": float(act_m), "margin_sd": qd["distributions"]["NFL"]["sigma_margin"] * proj.sigma_margin_mult,
                    "proj_total": proj.proj_total, "act_total": float(act_t), "total_sd": qd["distributions"]["NFL"]["sigma_total"] * proj.sigma_total_mult,
                })

                sp_val = float(row["spread_line"]) if pd.notna(row.get("spread_line")) else None
                tot_val = float(row["total_line"]) if pd.notna(row.get("total_line")) else None
                odds = {
                    "ml_home": float(row["home_moneyline"]) if pd.notna(row.get("home_moneyline")) else None,
                    "ml_away": float(row["away_moneyline"]) if pd.notna(row.get("away_moneyline")) else None,
                    "spread_home": -sp_val if sp_val is not None else None,
                    "spread_home_odds": float(row["home_spread_odds"]) if pd.notna(row.get("home_spread_odds")) else -110.0,
                    "spread_away_odds": float(row["away_spread_odds"]) if pd.notna(row.get("away_spread_odds")) else -110.0,
                    "total": tot_val,
                    "over_odds": float(row["over_odds"]) if pd.notna(row.get("over_odds")) else -110.0,
                    "under_odds": float(row["under_odds"]) if pd.notna(row.get("under_odds")) else -110.0,
                }
                _record_game_markets_and_bets(
                    sport="nfl", game_id=str(row["game_id"]), game_date=gdate,
                    proj_margin=proj.proj_margin_home, proj_total=proj.proj_total,
                    margin_pmf=m_pmf, total_pmf=t_pmf, home_win_prob=proj.home_win_prob,
                    act_margin=act_m, act_total=act_t, odds=odds, qd=qd,
                    ml_records=ml_records, sp_records=sp_records, tot_records=tot_records, all_bets=all_bets,
                )

    return _evaluate_sport_results(
        sport="nfl",
        season_label=f"Seasons {','.join(map(str, seasons))} Weeks {start_week}-{end_week}",
        odds_source="nflverse_closing",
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


# ── 2. NBA Walk-Forward Backtest ─────────────────────────────────────────────

def run_nba_backtest(
    season: int = 2026,
    eval_start: str = "2026-01-01",
    eval_end: str = "2026-03-15",
    *,
    n_boot: int = 10000,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Strictly walk-forward NBA backtest using sportsdataverse team_game_logs + AN close proxy."""
    qd = load_quant_defaults()
    guard = WalkForwardGuard("nba")
    guard.note_unreconstructed("pregame_player_injuries", "Historical pre-game NBA injury reports & player impact not wired in V2.1 (scheduled for V2.2 via sportsdataverse nba_stats_injury_report + nba_current_impact).")
    guard.note_unreconstructed("pregame_odds_snapshots", "No free timestamped T-24h/T-1h NBA odds exist; Action Network closing proxy used strictly as benchmark/settlement.")

    df = load_nba_historical((season,))
    eval_df = df[(df["game_date"] >= eval_start) & (df["game_date"] <= eval_end)].copy()
    eval_dates = sorted(eval_df["game_date"].unique().tolist())
    an_odds = fetch_action_network_dates("nba", eval_dates)

    k_poss = qd["weighting"]["shrinkage_k"]["NBA_rating"]["k"]
    hl = qd["weighting"]["recency_half_life_games"]["NBA"]
    decay = 0.5 ** (1.0 / hl)
    hfa_base = 2.2
    m_sd = qd["distributions"]["NBA"]["sigma_margin"]
    t_sd = qd["distributions"]["NBA"]["sigma_total"]

    # Accumulate strictly completed games day-by-day
    # team_hist[abbr] = list of dicts (date_obj, pts_for, pts_ag, poss, margin_per100)
    team_hist: dict[str, list[dict[str, Any]]] = {}
    scoring_rows: list[dict[str, float]] = []
    ml_records: list[dict[str, Any]] = []
    sp_records: list[dict[str, Any]] = []
    tot_records: list[dict[str, Any]] = []
    all_bets: list[dict[str, Any]] = []
    multibook_samples: list[dict[str, Any]] = []
    n_games_total = 0

    for gdate, day_df in df.groupby("game_date", sort=True):
        d_obj = date.fromisoformat(gdate)
        in_eval = (eval_start <= gdate <= eval_end)

        if in_eval and team_hist:
            t_pred = datetime(d_obj.year, d_obj.month, d_obj.day, 17, 0, tzinfo=timezone.utc)
            latest_prior = max(
                datetime(h["date"].year, h["date"].month, h["date"].day, 6, 0, tzinfo=timezone.utc)
                for rows in team_hist.values() for h in rows
            )
            guard.check_training_completed([latest_prior], t_pred, label=f"nba_{gdate}_train")
            guard.check_no_closing_input(["team_ortg_prior", "team_drtg_prior", "pace_prior", "b2b_schedule"], label=f"nba_{gdate}_inputs")

            # Compute league averages strictly from prior games
            all_pts = sum(h["pts_for"] for rows in team_hist.values() for h in rows)
            all_poss = sum(h["poss"] for rows in team_hist.values() for h in rows)
            all_games = sum(len(rows) for rows in team_hist.values())
            lg_ortg = 100.0 * all_pts / max(all_poss, 1.0)
            lg_pace = all_poss / max(all_games, 1)

            def _team_rating(ab: str) -> dict[str, float]:
                rows = team_hist.get(ab, [])
                if not rows:
                    return {"ortg": lg_ortg, "drtg": lg_ortg, "net": 0.0, "pace": lg_pace, "b2b": False, "three_in_four": False}
                tot_p = sum(r["poss"] for r in rows)
                raw_o = 100.0 * sum(r["pts_for"] for r in rows) / max(tot_p, 1.0)
                raw_d = 100.0 * sum(r["pts_ag"] for r in rows) / max(tot_p, 1.0)
                raw_pace = tot_p / len(rows)
                ortg = shrinkage(raw_o, tot_p, lg_ortg, k_poss)
                drtg = shrinkage(raw_d, tot_p, lg_ortg, k_poss)
                pace = shrinkage(raw_pace, tot_p, lg_pace, k_poss)
                net = ortg - drtg
                # Exponential recency form in per-100-poss units (V2.0 bugfix preserved)
                recent = rows[-15:]
                ws = [decay ** i for i in range(len(recent) - 1, -1, -1)]
                rec_net = sum(w * r["net100"] for w, r in zip(ws, recent)) / sum(ws)
                blended_net = 0.75 * net + 0.25 * rec_net
                # Rest / B2B / 3-in-4
                dates_prior = {r["date"] for r in rows[-6:]}
                b2b = (d_obj - timedelta(days=1)) in dates_prior
                last3 = sum(1 for k in (1, 2, 3) if (d_obj - timedelta(days=k)) in dates_prior)
                return {
                    "ortg": ortg, "drtg": drtg, "net": blended_net, "pace": pace,
                    "b2b": b2b, "three_in_four": (last3 >= 2),
                }

            for _, row in day_df.iterrows():
                h_ab = str(row["abbr_home"])
                a_ab = str(row["abbr_away"])
                odds = an_odds.get((gdate, a_ab, h_ab))
                if not odds:
                    continue
                n_games_total += 1
                if odds.get("per_book"):
                    multibook_samples.append({"sport": "nba", "date": gdate, "per_book": odds["per_book"]})

                hr = _team_rating(h_ab)
                ar = _team_rating(a_ab)
                proj_pace = 0.5 * (hr["pace"] + ar["pace"])
                hfa = hfa_base + (0.8 if h_ab == "DEN" else (0.5 if h_ab == "UTA" else 0.0))
                rest_adj = (-1.6 if hr["b2b"] else 0.0) - (-1.6 if ar["b2b"] else 0.0)
                rest_adj += (-0.8 if (hr["three_in_four"] and not hr["b2b"]) else 0.0) - (
                    -0.8 if (ar["three_in_four"] and not ar["b2b"]) else 0.0
                )
                proj_margin = (hr["net"] - ar["net"]) * (proj_pace / 100.0) + hfa + rest_adj
                h_pts = (hr["ortg"] + ar["drtg"] - lg_ortg) * (proj_pace / 100.0) + 0.5 * (hfa + rest_adj)
                a_pts = (ar["ortg"] + hr["drtg"] - lg_ortg) * (proj_pace / 100.0) - 0.5 * (hfa + rest_adj)
                proj_total = h_pts + a_pts

                pmfs = game_pmfs("nba", proj_margin, proj_total)
                m_pmf, t_pmf, p_hw = pmfs["margin_pmf"], pmfs["total_pmf"], pmfs["ml_home"]
                act_m = int(row["pts_home"]) - int(row["pts_away"])
                act_t = int(row["pts_home"]) + int(row["pts_away"])

                scoring_rows.append({
                    "proj_margin": proj_margin, "act_margin": float(act_m), "margin_sd": m_sd,
                    "proj_total": proj_total, "act_total": float(act_t), "total_sd": t_sd,
                })
                _record_game_markets_and_bets(
                    sport="nba", game_id=str(row["game_id"]), game_date=gdate,
                    proj_margin=proj_margin, proj_total=proj_total,
                    margin_pmf=m_pmf, total_pmf=t_pmf, home_win_prob=p_hw,
                    act_margin=act_m, act_total=act_t, odds=odds, qd=qd,
                    ml_records=ml_records, sp_records=sp_records, tot_records=tot_records, all_bets=all_bets,
                )

        # AFTER predicting all games on gdate, ingest completed results into history
        for _, row in day_df.iterrows():
            h_ab = str(row["abbr_home"])
            a_ab = str(row["abbr_away"])
            hp = float(row["pts_home"])
            ap = float(row["pts_away"])
            pace = float(row["pace"])
            net100_h = 100.0 * (hp - ap) / max(pace, 1.0)
            team_hist.setdefault(h_ab, []).append({
                "date": d_obj, "pts_for": hp, "pts_ag": ap, "poss": pace, "net100": net100_h,
            })
            team_hist.setdefault(a_ab, []).append({
                "date": d_obj, "pts_for": ap, "pts_ag": hp, "poss": pace, "net100": -net100_h,
            })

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
    return report, multibook_samples


# ── 3. NHL Walk-Forward Backtest ─────────────────────────────────────────────

def run_nhl_backtest(
    season: int = 2026,
    eval_start: str = "2026-01-01",
    eval_end: str = "2026-03-15",
    *,
    n_boot: int = 10000,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Strictly walk-forward NHL backtest using MoneyPuck 5v5/ST game-by-game + AN close proxy."""
    qd = load_quant_defaults()
    guard = WalkForwardGuard("nhl")
    guard.note_unreconstructed("pregame_confirmed_goalies", "Confirmed starting goalies pre-game not reconstructed in V2.1 (league-avg goalie baseline; V2.2 adds Daily Faceoff / boxscore starters).")
    guard.note_unreconstructed("pregame_odds_snapshots", "Action Network closing proxy used strictly as benchmark/settlement.")

    sched, mp_df = load_nhl_historical((season,))
    # MoneyPuck labels 2025-26 season as 2025 (season - 1)
    mp_season = mp_df[mp_df["season"] == (season - 1)].copy()
    eval_sched = sched[(sched["game_date"] >= eval_start) & (sched["game_date"] <= eval_end)].copy()
    eval_dates = sorted(eval_sched["game_date"].unique().tolist())
    an_odds = fetch_action_network_dates("nhl", eval_dates)

    k_min = qd["weighting"]["shrinkage_k"]["NHL_5v5_xgf_share"]["k"]
    hfa_goals = 0.20

    # Pre-index MoneyPuck rows by date for O(1) incremental walk-forward ingestion
    xgf_col = "flurryScoreVenueAdjustedxGoalsFor" if "flurryScoreVenueAdjustedxGoalsFor" in mp_season.columns else "xGoalsFor"
    xga_col = "flurryScoreVenueAdjustedxGoalsAgainst" if "flurryScoreVenueAdjustedxGoalsAgainst" in mp_season.columns else "xGoalsAgainst"
    mp_by_date: dict[str, pd.DataFrame] = {d: grp for d, grp in mp_season.groupby("game_date")}

    # Cumulative stats strictly prior to current date
    cum_5v5: dict[str, list[float]] = {}  # [ice_sec, xgf, xga, gf, ga]
    cum_pp: dict[str, list[float]] = {}   # [ice_sec, xgf]
    cum_pk: dict[str, list[float]] = {}   # [ice_sec, xga]
    played_dates: dict[str, set[date]] = {}

    scoring_rows: list[dict[str, float]] = []
    ml_records: list[dict[str, Any]] = []
    sp_records: list[dict[str, Any]] = []
    tot_records: list[dict[str, Any]] = []
    all_bets: list[dict[str, Any]] = []
    multibook_samples: list[dict[str, Any]] = []
    n_games_total = 0

    for gdate, day_df in sched.groupby("game_date", sort=True):
        d_obj = date.fromisoformat(gdate)
        in_eval = (eval_start <= gdate <= eval_end)

        if in_eval and cum_5v5:
            t_pred = datetime(d_obj.year, d_obj.month, d_obj.day, 17, 0, tzinfo=timezone.utc)
            latest_d = max(d for ds in played_dates.values() for d in ds)
            latest_prior = datetime(latest_d.year, latest_d.month, latest_d.day, 6, 0, tzinfo=timezone.utc)
            guard.check_training_completed([latest_prior], t_pred, label=f"nhl_{gdate}_train")
            guard.check_no_closing_input(["moneypuck_5v5_xg_prior", "moneypuck_st_prior", "b2b_schedule"], label=f"nhl_{gdate}_inputs")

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
                odds = an_odds.get((gdate, a_ab, h_ab))
                if not odds:
                    continue
                n_games_total += 1
                if odds.get("per_book"):
                    multibook_samples.append({"sport": "nhl", "date": gdate, "per_book": odds["per_book"]})

                ht = _nhl_team(h_ab)
                at = _nhl_team(a_ab)
                # 48 min 5v5 + 6 min PP/PK per game (matches models/nhl.py)
                h_5v5 = (ht["xgf60"] * at["xga60"] / max(lg_xgf60, 1.0)) * (48.0 / 60.0) + (ht["fin_off"] + at["fin_def"]) * (48.0 / 60.0)
                a_5v5 = (at["xgf60"] * ht["xga60"] / max(lg_xgf60, 1.0)) * (48.0 / 60.0) + (at["fin_off"] + ht["fin_def"]) * (48.0 / 60.0)
                h_st = (ht["pp_xgf60"] * at["pk_xga60"] / max(lg_pp60, 1.0)) * (6.0 / 60.0)
                a_st = (at["pp_xgf60"] * ht["pk_xga60"] / max(lg_pp60, 1.0)) * (6.0 / 60.0)

                h_b2b = (d_obj - timedelta(days=1)) in played_dates.get(h_ab, set())
                a_b2b = (d_obj - timedelta(days=1)) in played_dates.get(a_ab, set())
                mu_h = max(1.0, h_5v5 + h_st + 0.5 * hfa_goals - (0.18 if h_b2b else 0.0))
                mu_a = max(1.0, a_5v5 + a_st - 0.5 * hfa_goals - (0.18 if a_b2b else 0.0))

                dist = nhl_game_distribution(mu_h, mu_a)
                m_pmf = dist["margin_pmf"]
                t_pmf = dist["total_pmf"]
                proj_m = dist["mean_margin"]
                proj_t = dist["mean_total"]
                p_hw = dist["ml_home"]
                act_m = int(row["home_score"]) - int(row["away_score"])
                act_t = int(row["home_score"]) + int(row["away_score"])

                scoring_rows.append({
                    "proj_margin": proj_m, "act_margin": float(act_m), "margin_sd": 2.35,
                    "proj_total": proj_t, "act_total": float(act_t), "total_sd": 2.40,
                })
                _record_game_markets_and_bets(
                    sport="nhl", game_id=str(row["game_id"]), game_date=gdate,
                    proj_margin=proj_m, proj_total=proj_t,
                    margin_pmf=m_pmf, total_pmf=t_pmf, home_win_prob=p_hw,
                    act_margin=act_m, act_total=act_t, odds=odds, qd=qd,
                    ml_records=ml_records, sp_records=sp_records, tot_records=tot_records, all_bets=all_bets,
                )

        # Ingest today's completed MoneyPuck rows & played dates AFTER predicting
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
                    v[1] += float(mr.get("xGoalsFor") or 0.0)
                elif sit == "4on5":
                    v = cum_pk.setdefault(ab, [0.0, 0.0])
                    v[0] += ice
                    v[1] += float(mr.get("xGoalsAgainst") or 0.0)

        for _, row in day_df.iterrows():
            played_dates.setdefault(str(row["home_abbr"]), set()).add(d_obj)
            played_dates.setdefault(str(row["away_abbr"]), set()).add(d_obj)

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
    return report, multibook_samples


# ── 4. MLB Walk-Forward Backtest ─────────────────────────────────────────────

def run_mlb_backtest(
    season: int = 2026,
    eval_start: str = "2026-06-01",
    eval_end: str = "2026-08-15",
    *,
    n_boot: int = 10000,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Strictly walk-forward MLB backtest using statsapi schedule + Statcast park factors + AN close proxy."""
    qd = load_quant_defaults()
    guard = WalkForwardGuard("mlb")
    guard.note_unreconstructed("pregame_starting_pitcher_fip", "Point-in-time starter FIP/xFIP & confirmed lineups not reconstructed in V2.1 (uses team-level run-prevention prior; V2.2 adds starter FIP + bullpen fatigue).")
    guard.note_unreconstructed("pregame_weather_forecasts", "Archived hourly wind/temp forecasts unavailable; 3-year Statcast park factors applied only.")
    guard.note_unreconstructed("pregame_odds_snapshots", "Action Network closing proxy used strictly as benchmark/settlement (strictly filtering abs(run_line) == 1.5).")

    df = load_mlb_historical((season,))
    eval_df = df[(df["game_date"] >= eval_start) & (df["game_date"] <= eval_end)].copy()
    eval_dates = sorted(eval_df["game_date"].unique().tolist())
    an_odds = fetch_action_network_dates("mlb", eval_dates)

    k_pa = qd["weighting"]["shrinkage_k"]["MLB_team"]["k"]
    hfa_runs = 0.16
    lg_runs = 4.45

    # Cumulative team runs strictly prior to current date: [games, rs, ra]
    team_runs: dict[str, list[float]] = {}
    last_date_seen: date | None = None

    scoring_rows: list[dict[str, float]] = []
    ml_records: list[dict[str, Any]] = []
    sp_records: list[dict[str, Any]] = []
    tot_records: list[dict[str, Any]] = []
    all_bets: list[dict[str, Any]] = []
    multibook_samples: list[dict[str, Any]] = []
    n_games_total = 0

    for gdate, day_df in df.groupby("game_date", sort=True):
        d_obj = date.fromisoformat(gdate)
        in_eval = (eval_start <= gdate <= eval_end)

        if in_eval and team_runs and last_date_seen is not None:
            t_pred = datetime(d_obj.year, d_obj.month, d_obj.day, 16, 0, tzinfo=timezone.utc)
            latest_prior = datetime(last_date_seen.year, last_date_seen.month, last_date_seen.day, 6, 0, tzinfo=timezone.utc)
            guard.check_training_completed([latest_prior], t_pred, label=f"mlb_{gdate}_train")
            guard.check_no_closing_input(["team_rs_ra_prior", "statcast_park_factor"], label=f"mlb_{gdate}_inputs")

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
                odds = an_odds.get((gdate, a_ab, h_ab))
                if not odds:
                    continue
                n_games_total += 1
                if odds.get("per_book"):
                    multibook_samples.append({"sport": "mlb", "date": gdate, "per_book": odds["per_book"]})

                h_rs, h_ra = _mlb_team(h_ab)
                a_rs, a_ra = _mlb_team(a_ab)
                pf = config.MLB_PARK_FACTORS.get(h_ab, (1.0, 0.0))[0]
                mu_h = max(1.8, (0.5 * (h_rs + a_ra)) * pf + 0.5 * hfa_runs)
                mu_a = max(1.8, (0.5 * (a_rs + h_ra)) * pf - 0.5 * hfa_runs)

                dist = mlb_game_distribution(mu_h, mu_a)
                m_pmf = dist["margin_pmf"]
                t_pmf = dist["total_pmf"]
                proj_m = dist["mean_margin"]
                proj_t = dist["mean_total"]
                p_hw = dist["ml_home"]
                act_m = int(row["home_score"]) - int(row["away_score"])
                act_t = int(row["home_score"]) + int(row["away_score"])

                scoring_rows.append({
                    "proj_margin": proj_m, "act_margin": float(act_m), "margin_sd": 4.20,
                    "proj_total": proj_t, "act_total": float(act_t), "total_sd": 4.40,
                })
                _record_game_markets_and_bets(
                    sport="mlb", game_id=str(row["game_id"]), game_date=gdate,
                    proj_margin=proj_m, proj_total=proj_t,
                    margin_pmf=m_pmf, total_pmf=t_pmf, home_win_prob=p_hw,
                    act_margin=act_m, act_total=act_t, odds=odds, qd=qd,
                    ml_records=ml_records, sp_records=sp_records, tot_records=tot_records, all_bets=all_bets,
                )

        # Ingest today's completed games AFTER predicting
        for _, row in day_df.iterrows():
            h_ab = str(row["home_abbr"])
            a_ab = str(row["away_abbr"])
            hs = float(row["home_score"])
            as_ = float(row["away_score"])
            vh = team_runs.setdefault(h_ab, [0.0, 0.0, 0.0])
            vh[0] += 1.0
            vh[1] += hs
            vh[2] += as_
            va = team_runs.setdefault(a_ab, [0.0, 0.0, 0.0])
            va[0] += 1.0
            va[1] += as_
            va[2] += hs
        last_date_seen = d_obj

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
    return report, multibook_samples


# ── 5. ML_OUTLIER_LOGIT Sensitivity (0.60 vs 0.35) ──────────────────────────

def evaluate_ml_outlier_sensitivity(samples: list[dict[str, Any]]) -> dict[str, Any]:
    """Validate ML_OUTLIER_LOGIT = 0.60 vs 0.35 on historical multi-book Action Network quotes."""
    by_sport: dict[str, dict[str, Any]] = {}
    for s in samples:
        sp = s["sport"]
        st = by_sport.setdefault(sp, {
            "games_with_3plus_books": 0, "total_book_quotes": 0,
            "dropped_at_0_60": 0, "dropped_at_0_35": 0,
            "betmgm_quotes": 0, "betmgm_dropped_0_60": 0, "betmgm_dropped_0_35": 0,
        })
        pb = s.get("per_book") or {}
        logits: dict[str, float] = {}
        for bk, q in pb.items():
            if bk == "consensus":
                continue
            mh, ma = q.get("ml_home"), q.get("ml_away")
            if mh and ma and mh != 0 and ma != 0:
                ph, _ = devig_two_way(mh, ma, "power")
                logits[bk] = logit(clip_prob(ph))
        if len(logits) < 3:
            continue
        st["games_with_3plus_books"] += 1
        med = statistics.median(logits.values())
        for bk, lv in logits.items():
            st["total_book_quotes"] += 1
            diff = abs(lv - med)
            if diff > 0.60:
                st["dropped_at_0_60"] += 1
            if diff > 0.35:
                st["dropped_at_0_35"] += 1
            if bk == "betmgm":
                st["betmgm_quotes"] += 1
                if diff > 0.60:
                    st["betmgm_dropped_0_60"] += 1
                if diff > 0.35:
                    st["betmgm_dropped_0_35"] += 1

    for sp, st in by_sport.items():
        tq = max(st["total_book_quotes"], 1)
        st["drop_rate_0_60"] = round(st["dropped_at_0_60"] / tq, 4)
        st["drop_rate_0_35"] = round(st["dropped_at_0_35"] / tq, 4)
    return by_sport


def format_summary_text(report: dict[str, Any]) -> str:
    lines = [
        f"=== V2.1 4-SPORT WALK-FORWARD BACKTEST REPORT ({report['generated_at']}) ===",
        "All models run strictly walk-forward (no future data, no closing-line input, no observed weather).",
        "Note: NBA/NHL/MLB odds are Action Network closing proxies; simulated bets at closing-proxy prices",
        "with full vig represent a conservative stress test.",
        "",
    ]
    for sp, r in report["sports"].items():
        lines.append(f"--- {sp.upper()} | {r['period']} | N={r['n_games_total']} games | odds={r['odds_source']} ---")
        ga = r["guard_audit"]
        lines.append(f"  Walk-forward guard: leak_free={ga['leak_free']} (checks_passed={ga['leak_checks_passed']})")
        se = r["scoring_errors"]
        lines.append(
            f"  Scoring errors: Margin MAE={se.get('margin_mae')} RMSE={se.get('margin_rmse')} Bias={se.get('margin_bias')} "
            f"| Total MAE={se.get('total_mae')} RMSE={se.get('total_rmse')} Bias={se.get('total_bias')}"
        )
        for mk in ("ml", "spread", "total"):
            m = r["markets"][mk]
            if m.get("n_settled", 0) == 0:
                lines.append(f"  {mk.upper():<6}: no settled games")
                continue
            b_ll = m["boot_delta_logloss_vs_close"]
            lines.append(
                f"  {mk.upper():<6}: N={m['n_settled']} (push/tie={m['n_pushes_or_ties']}) | "
                f"Brier={m['brier_model']:.4f} vs Close={m['brier_close']:.4f} (BSS={m['bss_vs_close']:+.4f}) | "
                f"LL={m['logloss_model']:.4f} vs Close={m['logloss_close']:.4f} (dLL={b_ll['theta_hat']:+.4f}, "
                f"p={b_ll['p_value']:.4f}, holm={b_ll.get('p_value_holm', b_ll['p_value']):.4f}) | "
                f"ECE={m['ece_10bin']:.4f} | Dir={m['directional_record']} ({m['directional_hit_rate']:.1%})"
            )
        bp = r["betting_pipeline"]
        fl = bp["flat_stake"]
        kl = bp["quarter_kelly"]
        lines.append(
            f"  Pipeline bets: qualifying={bp['n_qualifying_bets']}, quarantined_suspect={bp['n_quarantined_suspect']} | "
            f"Flat yield={fl['yield']:+.2%} (MDD={fl['max_drawdown']:.2f}u, Sharpe={fl['sharpe_per_bet']:+.3f}) | "
            f"Q-Kelly ret={kl['total_return']:+.2%} (MDD={kl['max_drawdown']:.2%})"
        )
        lines.append("")

    if report.get("ml_outlier_sensitivity"):
        lines.append("--- ML_OUTLIER_LOGIT SENSITIVITY (0.60 vs 0.35 on Multi-Book AN Quotes) ---")
        for sp, st in report["ml_outlier_sensitivity"].items():
            lines.append(
                f"  {sp.upper()}: games(>=3 books)={st['games_with_3plus_books']}, quotes={st['total_book_quotes']}, "
                f"dropped@0.60={st['dropped_at_0_60']} ({st['drop_rate_0_60']:.2%}), "
                f"dropped@0.35={st['dropped_at_0_35']} ({st['drop_rate_0_35']:.2%}) "
                f"[BetMGM: {st['betmgm_dropped_0_60']}/{st['betmgm_quotes']} @0.60 vs {st['betmgm_dropped_0_35']}/{st['betmgm_quotes']} @0.35]"
            )
    return "\n".join(lines)


def run_all_backtests(
    sports: list[str] | None = None,
    *,
    n_boot: int = 10000,
    save_report: bool = True,
) -> dict[str, Any]:
    target = [s.lower() for s in (sports or ["nfl", "nba", "nhl", "mlb"])]
    results: dict[str, Any] = {}
    mb_samples: list[dict[str, Any]] = []

    if "nfl" in target:
        results["nfl"] = run_nfl_backtest(seasons=(2025, 2026), start_week=5, end_week=15, n_boot=n_boot)
    if "nba" in target:
        rep, mb = run_nba_backtest(season=2026, eval_start="2026-01-01", eval_end="2026-03-15", n_boot=n_boot)
        results["nba"] = rep
        mb_samples.extend(mb)
    if "nhl" in target:
        rep, mb = run_nhl_backtest(season=2026, eval_start="2026-01-01", eval_end="2026-03-15", n_boot=n_boot)
        results["nhl"] = rep
        mb_samples.extend(mb)
    if "mlb" in target:
        rep, mb = run_mlb_backtest(season=2026, eval_start="2026-06-01", eval_end="2026-08-15", n_boot=n_boot)
        results["mlb"] = rep
        mb_samples.extend(mb)

    report = {
        "version": "v2.1",
        "generated_at": datetime.now(ET).isoformat(timespec="seconds"),
        "sports": results,
        "ml_outlier_sensitivity": evaluate_ml_outlier_sensitivity(mb_samples) if mb_samples else {},
    }
    if save_report:
        config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        json_path = config.OUTPUT_DIR / "backtest_v21_report.json"
        txt_path = config.OUTPUT_DIR / "backtest_v21_summary.txt"
        json_path.write_text(json.dumps(report, indent=2))
        txt_path.write_text(format_summary_text(report))
    return report
