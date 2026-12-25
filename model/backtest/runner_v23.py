"""V2.3 Multi-Sport Walk-Forward Joint Simulation, Interval Coverage & Uncertainty-Kelly Validation.

Runs an apples-to-apples comparison of V2.3 (25,000-draw joint simulator + uncertainty-adjusted Kelly)
against V2.2 (analytical ensemble + standard Quarter-Kelly) across the identical 2,209 OOS games
(NFL 320, NBA 505, NHL 418, MLB 966) with zero leakage violations.

Also runs the OOS NBA ML 75/25 full-season/recency team margin blend experiment.
"""
from __future__ import annotations

import json
import math
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

import backtest.runner_v22 as r22
from backtest.guards import WalkForwardGuard, filter_injuries_as_of
from backtest.historical_data import fetch_action_network_dates, load_nba_historical, norm_team
from backtest.metrics import (
    american_to_decimal,
    brier_score,
    ece_and_reliability,
    log_loss,
    settle_bet_profit,
)
from backtest.runner import _assign_tier, _evaluate_sport_results
from data import advanced
from markets.kelly import expected_value_push, stake_fraction_push
from markets.odds import devig_two_way
from models.adjustments import injury_miss_prob
from models.distributions import clip_prob, game_pmfs, load_quant_defaults, shrinkage
from models.elo import EloRatingEngine
from models.ensemble import combine_ensemble
from models.simulator import (
    GameInput,
    apply_exposure_caps,
    settle_moneyline as sim_settle_moneyline,
    settle_spread as sim_settle_spread,
    settle_total as sim_settle_total,
    simulate_game,
    uncertainty_kelly,
)

OUT_REPORT = Path(__file__).resolve().parent.parent / "output" / "backtest_v23_report.json"


def _market_metrics(records: list[dict[str, Any]]) -> dict[str, Any]:
    non_push = [r for r in records if not r.get("is_push")]
    if not non_push:
        return {"n": 0, "brier": None, "log_loss": None, "ece": None, "brier_close": None, "ll_close": None}
    p = np.array([r["p_model"] for r in non_push], dtype=float)
    pc = np.array([r["p_close"] for r in non_push], dtype=float)
    y = np.array([r["y"] for r in non_push], dtype=float)
    ece_res = ece_and_reliability(p, y, n_bins=10)
    return {
        "n": len(non_push),
        "brier": round(float(brier_score(p, y)), 4),
        "log_loss": round(float(log_loss(p, y)), 4),
        "ece": round(float(ece_res["ece"]), 4),
        "brier_close": round(float(brier_score(pc, y)), 4),
        "ll_close": round(float(log_loss(pc, y)), 4),
    }


def _simulate_bankroll(bets: list[dict[str, Any]], stake_key: str) -> dict[str, Any]:
    """Chronological bankroll curve with per-game (1.5%) and per-day (5%) exposure caps."""
    qual = [b for b in bets if b.get("tier") in ("watch", "actionable", "strong")]
    if not qual:
        return {"n_bets": 0, "total_return_pct": 0.0, "max_drawdown_pct": 0.0, "final_bankroll": 1.0, "flat_roi_pct": 0.0}
    by_day: dict[str, list[dict[str, Any]]] = {}
    for b in qual:
        by_day.setdefault(str(b["date"]), []).append(b)
    bankroll = 1.0
    curve = [1.0]
    flat_profits = []
    for d in sorted(by_day.keys()):
        day_bets = by_day[d]
        raw_stakes = [float(b.get(stake_key, 0.0)) for b in day_bets]
        gids = [str(b["game_id"]) for b in day_bets]
        capped = apply_exposure_caps(raw_stakes, gids, cap_game=0.015, cap_day=0.05)
        day_pnl = 0.0
        for b, st in zip(day_bets, capped):
            prof = float(b["profit"])
            flat_profits.append(prof)
            day_pnl += bankroll * st * prof
        bankroll = max(0.01, bankroll + day_pnl)
        curve.append(bankroll)
    arr = np.array(curve, dtype=float)
    peaks = np.maximum.accumulate(arr)
    dd = (peaks - arr) / np.maximum(peaks, 1e-12)
    mdd = float(dd.max()) if len(dd) else 0.0
    return {
        "n_bets": len(qual),
        "total_return_pct": round((bankroll - 1.0) * 100.0, 2),
        "max_drawdown_pct": round(mdd * 100.0, 2),
        "final_bankroll": round(bankroll, 4),
        "flat_roi_pct": round(float(np.mean(flat_profits)) * 100.0, 2) if flat_profits else 0.0,
    }


def run_nba_margin_blend_experiment(margin_full_weight: float = 0.75) -> dict[str, Any]:
    """OOS experiment: 75/25 full-season/recency blend for NBA team margin (recency totals kept)."""
    qd = load_quant_defaults()
    guard = WalkForwardGuard("nba")
    season = 2026
    eval_start, eval_end = "2026-01-01", "2026-03-15"
    df = load_nba_historical((season,))
    eval_dates = sorted(df[(df["game_date"] >= eval_start) & (df["game_date"] <= eval_end)]["game_date"].unique().tolist())
    an_odds = fetch_action_network_dates("nba", eval_dates)
    k_poss = qd["weighting"]["shrinkage_k"]["NBA_rating"]["k"]
    hl = qd["weighting"]["recency_half_life_games"]["NBA"]
    decay = 0.5 ** (1.0 / hl)
    hfa_base = r22.config.SPORTS["nba"].home_adv_pts
    m_sd = qd["distributions"]["NBA"]["sigma_margin"]
    t_sd = qd["distributions"]["NBA"]["sigma_total"]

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
        sub = inj_df[inj_df["current_status"].isin(["Out", "Doubtful", "Questionable", "Probable"]) & inj_df["person_id"].notna()].copy()
        sub["gdate"] = sub["game_date"].astype(str).str[:10]
        sub["rdt"] = sub["report_datetime"].astype(str)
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

    elo = EloRatingEngine("nba")
    team_hist: dict[str, list[dict[str, Any]]] = {}
    player_cum_min: dict[int, list[float]] = {}
    pre_oos_ml, prior_sp, prior_tot = [], [], []
    stack_ml, stack_sp, stack_tot = r22._default_stack(), r22._default_stack(), r22._default_stack()
    ml_fitted = False
    scoring_rows, ml_records, sp_records, tot_records, all_bets = [], [], [], [], []
    ablation = {m: {"A": [], "B": [], "ens": []} for m in ("ml", "spread", "total")}
    n_games_total = 0
    eval_day_count = 0

    def _asof_impact(pid: int, gdate: str):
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

    def _team_inj_delta(gdate: str, ab: str, game_start_utc: datetime | str | None = None):
        raw_items = inj_by_date_team.get((gdate, ab), [])
        if game_start_utc is not None:
            recs = [{"report_datetime": rdt, "person_id": pid, "current_status": st} for rdt, pid, st in raw_items]
            filt = filter_injuries_as_of(recs, game_start_utc, horizon="T-1h")
            items = [(r["report_datetime"], int(r["person_id"]), str(r["current_status"])) for r in filt]
        else:
            items = []
        off_pen = def_pen = 0.0
        for _, pid, status in items:
            mp = injury_miss_prob(status)
            if mp <= 0:
                continue
            pm = player_cum_min.get(pid)
            if not pm or pm[0] < 3 or pm[1] <= 0:
                continue
            mpg = pm[1] / pm[0]
            if mpg < 8.0:
                continue
            imp_t = _asof_impact(pid, gdate)
            if imp_t is None:
                continue
            imp, o_imp, d_imp = imp_t
            vor = max(0.0, imp - (-2.5))
            pts_val = min(6.5, vor * (mpg / 48.0)) * mp * 0.35
            o_v, d_v = max(0.0, o_imp - (-1.25)), max(0.0, d_imp - (-1.25))
            o_share = (o_v / (o_v + d_v)) if (o_v + d_v) > 0.05 else 0.65
            off_pen += pts_val * o_share
            def_pen += pts_val * (1.0 - o_share)
        cap = qd["injuries"]["team_adjustment_cap"]["NBA"]
        if off_pen + def_pen > cap:
            sc = cap / (off_pen + def_pen)
            off_pen *= sc
            def_pen *= sc
        return off_pen, def_pen

    for gdate, day_df in df.groupby("game_date", sort=True):
        d_obj = date.fromisoformat(gdate)
        in_eval = (eval_start <= gdate <= eval_end)
        in_train = (gdate >= "2025-11-15" and gdate < eval_start)
        if in_eval and not ml_fitted:
            stack_ml = r22._refit_stack(pre_oos_ml, min_n=60, lam=0.02)
            ml_fitted = True
        if in_eval:
            eval_day_count += 1
            if eval_day_count % 5 == 1 and len(prior_sp) >= 50:
                stack_sp = r22._refit_stack(prior_sp, min_n=50, lam=0.03)
                stack_tot = r22._refit_stack(prior_tot, min_n=50, lam=0.03)
        if (in_eval or in_train) and team_hist:
            lg_w_pts = lg_w_poss = lg_w_g = 0.0
            lg_f_pts = lg_f_poss = lg_f_g = 0.0
            for rows in team_hist.values():
                for rank, r in enumerate(reversed(rows)):
                    w = decay ** rank
                    lg_w_pts += w * r["pts_for"]
                    lg_w_poss += w * r["poss"]
                    lg_w_g += w
                    lg_f_pts += r["pts_for"]
                    lg_f_poss += r["poss"]
                    lg_f_g += 1.0
            lg_ortg = 100.0 * lg_w_pts / max(lg_w_poss, 1.0)
            lg_pace = lg_w_poss / max(lg_w_g, 1.0)
            lg_ortg_f = 100.0 * lg_f_pts / max(lg_f_poss, 1.0)

            def _team_rating(ab: str):
                rows = team_hist.get(ab, [])
                if not rows:
                    return {"ortg": lg_ortg, "drtg": lg_ortg, "net": 0.0, "pace": lg_pace, "b2b": False, "three_in_four": False}
                ws = [decay ** rank for rank in range(len(rows) - 1, -1, -1)]
                w_poss = sum(w * r["poss"] for w, r in zip(ws, rows))
                w_pf = sum(w * r["pts_for"] for w, r in zip(ws, rows))
                w_pa = sum(w * r["pts_ag"] for w, r in zip(ws, rows))
                w_g = sum(ws)
                ortg_r = shrinkage(100.0 * w_pf / max(w_poss, 1.0), w_poss, lg_ortg, k_poss)
                drtg_r = shrinkage(100.0 * w_pa / max(w_poss, 1.0), w_poss, lg_ortg, k_poss)
                pace = shrinkage(w_poss / max(w_g, 1.0), w_poss, lg_pace, k_poss)

                f_poss = sum(r["poss"] for r in rows)
                f_pf = sum(r["pts_for"] for r in rows)
                f_pa = sum(r["pts_ag"] for r in rows)
                ortg_f = shrinkage(100.0 * f_pf / max(f_poss, 1.0), f_poss, lg_ortg_f, k_poss)
                drtg_f = shrinkage(100.0 * f_pa / max(f_poss, 1.0), f_poss, lg_ortg_f, k_poss)

                net_b = margin_full_weight * (ortg_f - drtg_f) + (1.0 - margin_full_weight) * (ortg_r - drtg_r)
                tot_r = ortg_r + drtg_r
                ortg = 0.5 * (tot_r + net_b)
                drtg = 0.5 * (tot_r - net_b)
                dates_prior = {r["date"] for r in rows[-6:]}
                b2b = (d_obj - timedelta(days=1)) in dates_prior
                last3 = sum(1 for k in (1, 2, 3) if (d_obj - timedelta(days=k)) in dates_prior)
                return {"ortg": ortg, "drtg": drtg, "net": net_b, "pace": pace, "b2b": b2b, "three_in_four": (last3 >= 2)}

            for _, row in day_df.iterrows():
                h_ab, a_ab = str(row["abbr_home"]), str(row["abbr_away"])
                hr, ar = _team_rating(h_ab), _team_rating(a_ab)
                proj_pace = 0.5 * (hr["pace"] + ar["pace"])
                hfa = hfa_base + (0.6 if h_ab == "DEN" else (0.4 if h_ab == "UTA" else 0.0))
                rest_adj = (-1.4 if hr["b2b"] else 0.0) - (-1.4 if ar["b2b"] else 0.0)
                rest_adj += (-0.7 if (hr["three_in_four"] and not hr["b2b"]) else 0.0) - (-0.7 if (ar["three_in_four"] and not ar["b2b"]) else 0.0)
                h_off_p, h_def_p = _team_inj_delta(gdate, h_ab)
                a_off_p, a_def_p = _team_inj_delta(gdate, a_ab)
                h_pts = (hr["ortg"] + ar["drtg"] - lg_ortg) * (proj_pace / 100.0) + 0.5 * (hfa + rest_adj) - h_off_p + a_def_p
                a_pts = (ar["ortg"] + hr["drtg"] - lg_ortg) * (proj_pace / 100.0) - 0.5 * (hfa + rest_adj) - a_off_p + h_def_p
                proj_m_A, proj_t_A = h_pts - a_pts, h_pts + a_pts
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
                bm, bt = r22._record_v22_game(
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
                scoring_rows.append({"proj_margin": bm, "act_margin": float(act_m), "margin_sd": m_sd, "proj_total": bt, "act_total": float(act_t), "total_sd": t_sd})

        for _, row in day_df.iterrows():
            h_ab, a_ab = str(row["abbr_home"]), str(row["abbr_away"])
            hp, ap, pace = float(row["pts_home"]), float(row["pts_away"]), float(row["pace"])
            team_hist.setdefault(h_ab, []).append({"date": d_obj, "pts_for": hp, "pts_ag": ap, "poss": pace})
            team_hist.setdefault(a_ab, []).append({"date": d_obj, "pts_for": ap, "pts_ag": hp, "poss": pace})
            elo.update(h_ab, a_ab, hp, ap, season=season)
        for pid, mn in plogs_by_date.get(gdate, []):
            if mn > 0:
                v = player_cum_min.setdefault(pid, [0.0, 0.0])
                v[0] += 1.0
                v[1] += mn

    return {
        "margin_full_weight": margin_full_weight,
        "n_games": n_games_total,
        "ml": _market_metrics(ml_records),
        "spread": _market_metrics(sp_records),
        "total": _market_metrics(tot_records),
    }


def run_all_v23(n_sims: int = 25_000, n_boot: int = 1000) -> dict[str, Any]:
    """Run apples-to-apples V2.2 vs V2.3 across all 4 sports (2,209 OOS games)."""
    t_start = time.perf_counter()

    # 1. NBA 75/25 full-season/recency margin blend experiment
    nba_exp_00 = run_nba_margin_blend_experiment(0.0)
    nba_exp_75 = run_nba_margin_blend_experiment(0.75)
    ml_improved = (nba_exp_75["ml"]["brier"] < nba_exp_00["ml"]["brier"])
    sp_ok = (nba_exp_75["spread"]["brier"] <= nba_exp_00["spread"]["brier"] + 0.0005)
    tot_ok = (nba_exp_75["total"]["brier"] <= nba_exp_00["total"]["brier"] + 0.0005)
    nba_blend_decision = {
        "baseline_recency_only": nba_exp_00,
        "experiment_75_25_full_recency": nba_exp_75,
        "ml_brier_delta": round(nba_exp_75["ml"]["brier"] - nba_exp_00["ml"]["brier"], 4),
        "spread_brier_delta": round(nba_exp_75["spread"]["brier"] - nba_exp_00["spread"]["brier"], 4),
        "total_brier_delta": round(nba_exp_75["total"]["brier"] - nba_exp_00["total"]["brier"], 4),
        "kept": bool(ml_improved and sp_ok and tot_ok),
    }

    # 2. Intercept _record_v22_game to run V2.3 joint simulation + interval coverage + uncertainty Kelly
    # on every single one of the 2,209 OOS games alongside V2.2!
    orig_record = r22._record_v22_game
    v23_state: dict[str, dict[str, Any]] = {}

    def _init_sport_state(sp: str) -> dict[str, Any]:
        return v23_state.setdefault(sp, {
            "n_games": 0,
            "sim_ms_total": 0.0,
            "ml_v22": [], "sp_v22": [], "tot_v22": [],
            "ml_v23": [], "sp_v23": [], "tot_v23": [],
            "cov_m50": [], "cov_m80": [], "cov_t50": [], "cov_t80": [],
            "bets_v22": [], "bets_v23": [],
        })

    def _wrapped_record(**kwargs):
        n_ml_0 = len(kwargs["ml_records"])
        n_sp_0 = len(kwargs["sp_records"])
        n_tot_0 = len(kwargs["tot_records"])
        bm, bt = orig_record(**kwargs)
        sp = str(kwargs["sport"]).lower()
        st = _init_sport_state(sp)
        st["n_games"] += 1

        game_id = str(kwargs["game_id"])
        game_date = str(kwargs["game_date"])
        act_m = int(kwargs["act_margin"])
        act_t = int(kwargs["act_total"])
        odds = kwargs["odds"]
        qd = kwargs["qd"]

        # V2.5 Priority 6 fix: ONLY append records actually added for this game (never duplicate prior game!)
        if len(kwargs["ml_records"]) > n_ml_0:
            st["ml_v22"].extend(kwargs["ml_records"][n_ml_0:])
        if len(kwargs["sp_records"]) > n_sp_0:
            st["sp_v22"].extend(kwargs["sp_records"][n_sp_0:])
        if len(kwargs["tot_records"]) > n_tot_0:
            st["tot_v22"].extend(kwargs["tot_records"][n_tot_0:])

        # Compute V2.2 Kelly stakes on bets added for this game
        # Also run V2.3 25,000-draw joint simulation on ensemble (bm, bt)
        t0 = time.perf_counter()
        sp_up = sp.upper()
        if sp_up in ("NHL", "MLB"):
            mh = max(0.3, 0.5 * (bt + bm))
            ma = max(0.3, 0.5 * (bt - bm))
            inp = GameInput(sport=sp_up, game_id=game_id, mu_home=mh, mu_away=ma, n_sims=n_sims, model_version="v2.3")
        else:
            inp = GameInput(sport=sp_up, game_id=game_id, proj_margin_home=bm, proj_total=bt, n_sims=n_sims, model_version="v2.3")
        sim = simulate_game(inp)
        st["sim_ms_total"] += (time.perf_counter() - t0) * 1000.0

        # Empirical 50% (p25..p75) & 80% (p10..p90) prediction interval coverage
        mq = np.quantile(sim.margin, [0.10, 0.25, 0.75, 0.90])
        tq = np.quantile(sim.total, [0.10, 0.25, 0.75, 0.90])
        st["cov_m50"].append(1.0 if (mq[1] <= act_m <= mq[2]) else 0.0)
        st["cov_m80"].append(1.0 if (mq[0] <= act_m <= mq[3]) else 0.0)
        st["cov_t50"].append(1.0 if (tq[1] <= act_t <= tq[2]) else 0.0)
        st["cov_t80"].append(1.0 if (tq[0] <= act_t <= tq[3]) else 0.0)

        # Sub-model epistemic variance & agreement from A vs B
        pA_ml, pB_ml = float(kwargs["pA_ml"]), float(kwargs["pB_ml"])
        ens_ml = combine_ensemble(
            [pA_ml, pB_ml], kwargs["stack_ml"]["weights"],
            mode=kwargs["stack_ml"]["mode"], temperature=kwargs["stack_ml"]["temperature"],
            s_ref=kwargs["stack_ml"]["s_ref"],
        )
        v_dq_hist = 0.00015  # clean historical data-quality floor

        # 1. Joint-Sim Moneyline
        ml_h, ml_a = odds.get("ml_home"), odds.get("ml_away")
        if ml_h and ml_a:
            p_close_h, _ = devig_two_way(ml_h, ml_a, "power")
            sim_ml = sim_settle_moneyline(sim.home_scores, sim.away_scores, sp_up, "home")
            p_sim_raw = clip_prob(sim_ml.p_cond)
            p_sim = clip_prob(combine_ensemble([p_sim_raw], [1.0], mode="logit", temperature=kwargs["stack_ml"]["temperature"])["p_ens"])
            is_tie = (act_m == 0)
            y_ml = 1.0 if act_m > 0 else 0.0
            st["ml_v23"].append({"date": game_date, "game_id": game_id, "p_model": p_sim, "p_close": clip_prob(p_close_h), "y": y_ml, "is_push": is_tie})
            pp_h = sim_ml.p_push
            pw_h = p_sim * (1.0 - pp_h)
            pl_h = (1.0 - p_sim) * (1.0 - pp_h)
            d_h, d_a = american_to_decimal(ml_h), american_to_decimal(ml_a)
            ev_h = expected_value_push(pw_h, pl_h, ml_h)
            ev_a = expected_value_push(pl_h, pw_h, ml_a)
            side, ev, pw, pp, pl, dec, am, won = (
                ("home", ev_h, pw_h, pp_h, pl_h, d_h, ml_h, act_m > 0)
                if ev_h >= ev_a
                else ("away", ev_a, pl_h, pp_h, pw_h, d_a, ml_a, act_m < 0)
            )
            tier = r22._apply_disagreement_demotion(_assign_tier(ev, "ml", qd), ens_ml["agreement_score"])
            if tier != "none":
                out = "push" if is_tie else ("win" if won else "loss")
                prof = settle_bet_profit(out, dec)
                var_est = float(ens_ml["v_epi"]) + v_dq_hist
                uk = uncertainty_kelly(pw, pp, pl, dec, var_est, h_agree=ens_ml["sizing_haircut"], kappa=0.25, cap_bet=0.01, suspect=(tier == "suspect"))
                st["bets_v23"].append({
                    "date": game_date, "game_id": game_id, "market": "ml", "tier": tier,
                    "profit": prof, "stake_v23": uk.stake,
                })

        # 2. Joint-Sim Spread / Puck Line / Run Line
        sp_h = odds.get("spread_home")
        sp_ho, sp_ao = odds.get("spread_home_odds", -110.0), odds.get("spread_away_odds", -110.0)
        if sp_h is not None and sp_ho and sp_ao:
            p_close_h, _ = devig_two_way(sp_ho, sp_ao, "multiplicative" if abs(sp_ho - sp_ao) <= 25 else "power")
            sim_sp = sim_settle_spread(sim.home_scores, sim.away_scores, float(sp_h), "home")
            p_sim_raw = clip_prob(sim_sp.p_cond)
            p_sim = clip_prob(combine_ensemble([p_sim_raw], [1.0], mode="logit", temperature=kwargs["stack_sp"]["temperature"])["p_ens"])
            res = act_m + float(sp_h)
            is_push = abs(res) < 1e-9
            y_sp = 1.0 if res > 0 else 0.0
            st["sp_v23"].append({"date": game_date, "game_id": game_id, "p_model": p_sim, "p_close": clip_prob(p_close_h), "y": y_sp, "is_push": is_push})
            pp_h = sim_sp.p_push
            pw_h = p_sim * (1.0 - pp_h)
            pl_h = (1.0 - p_sim) * (1.0 - pp_h)
            d_h, d_a = american_to_decimal(sp_ho), american_to_decimal(sp_ao)
            ev_h = expected_value_push(pw_h, pl_h, sp_ho)
            ev_a = expected_value_push(pl_h, pw_h, sp_ao)
            side, ev, pw, pp, pl, dec, am, won = (
                ("home", ev_h, pw_h, pp_h, pl_h, d_h, sp_ho, res > 0)
                if ev_h >= ev_a
                else ("away", ev_a, pl_h, pp_h, pw_h, d_a, sp_ao, res < 0)
            )
            tier = r22._apply_disagreement_demotion(_assign_tier(ev, "spread", qd), ens_ml["agreement_score"])
            if tier != "none":
                out = "push" if is_push else ("win" if won else "loss")
                prof = settle_bet_profit(out, dec)
                var_est = float(ens_ml["v_epi"]) + v_dq_hist
                uk = uncertainty_kelly(pw, pp, pl, dec, var_est, h_agree=ens_ml["sizing_haircut"], kappa=0.25, cap_bet=0.01, suspect=(tier == "suspect"))
                st["bets_v23"].append({
                    "date": game_date, "game_id": game_id, "market": "spread", "tier": tier,
                    "profit": prof, "stake_v23": uk.stake,
                })

        # 3. Joint-Sim Total
        tot_l = odds.get("total")
        ov_o, un_o = odds.get("over_odds", -110.0), odds.get("under_odds", -110.0)
        if tot_l is not None and ov_o and un_o:
            p_close_ov, _ = devig_two_way(ov_o, un_o, "multiplicative" if abs(ov_o - un_o) <= 25 else "power")
            sim_tot = sim_settle_total(sim.home_scores, sim.away_scores, float(tot_l), "over")
            p_sim_raw = clip_prob(sim_tot.p_cond)
            p_sim = clip_prob(combine_ensemble([p_sim_raw], [1.0], mode="logit", temperature=kwargs["stack_tot"]["temperature"])["p_ens"])
            diff = act_t - float(tot_l)
            is_push = abs(diff) < 1e-9
            y_tot = 1.0 if diff > 0 else 0.0
            st["tot_v23"].append({"date": game_date, "game_id": game_id, "p_model": p_sim, "p_close": clip_prob(p_close_ov), "y": y_tot, "is_push": is_push})
            pp_o = sim_tot.p_push
            pw_o = p_sim * (1.0 - pp_o)
            pl_o = (1.0 - p_sim) * (1.0 - pp_o)
            d_o, d_u = american_to_decimal(ov_o), american_to_decimal(un_o)
            ev_o = expected_value_push(pw_o, pl_o, ov_o)
            ev_u = expected_value_push(pl_o, pw_o, un_o)
            side, ev, pw, pp, pl, dec, am, won = (
                ("over", ev_o, pw_o, pp_o, pl_o, d_o, ov_o, diff > 0)
                if ev_o >= ev_u
                else ("under", ev_u, pl_o, pp_o, pw_o, d_u, un_o, diff < 0)
            )
            tier = r22._apply_disagreement_demotion(_assign_tier(ev, "total", qd), ens_ml["agreement_score"])
            if tier != "none":
                out = "push" if is_push else ("win" if won else "loss")
                prof = settle_bet_profit(out, dec)
                var_est = float(ens_ml["v_epi"]) + v_dq_hist
                uk = uncertainty_kelly(pw, pp, pl, dec, var_est, h_agree=ens_ml["sizing_haircut"], kappa=0.25, cap_bet=0.01, suspect=(tier == "suspect"))
                st["bets_v23"].append({
                    "date": game_date, "game_id": game_id, "market": "total", "tier": tier,
                    "profit": prof, "stake_v23": uk.stake,
                })

        return bm, bt

    r22._record_v22_game = _wrapped_record
    try:
        nfl_rep, _ = r22.run_nfl_v22(n_boot=n_boot)
        nba_rep, _ = r22.run_nba_v22(n_boot=n_boot)
        nhl_rep, _ = r22.run_nhl_v22(n_boot=n_boot)
        mlb_rep, _ = r22.run_mlb_v22(n_boot=n_boot)
    finally:
        r22._record_v22_game = orig_record

    v22_reps = {"nfl": nfl_rep, "nba": nba_rep, "nhl": nhl_rep, "mlb": mlb_rep}

    sports_out: dict[str, Any] = {}
    total_games = 0
    total_leak_checks = 0
    total_leak_violations = 0
    for sp in ("nfl", "nba", "nhl", "mlb"):
        st = v23_state[sp]
        r22s = v22_reps[sp]
        total_games += st["n_games"]
        lg = r22s.get("guard_audit") or {}
        total_leak_checks += int(lg.get("leak_checks_passed", 0))
        total_leak_violations += len(lg.get("violations") or [])

        bp = r22s.get("betting_performance") or r22s.get("betting") or {}
        v22_qk = bp.get("quarter_kelly") or {}
        v22_flat = bp.get("flat_1u_qualifying") or bp.get("qualifying_flat") or {}
        v23_uk = _simulate_bankroll(st["bets_v23"], "stake_v23")

        sports_out[sp] = {
            "n_games": st["n_games"],
            "avg_sim_ms_per_game": round(st["sim_ms_total"] / max(st["n_games"], 1), 2),
            "guard_audit": lg,
            "v22_analytical": {
                "ml": _market_metrics(st["ml_v22"]),
                "spread": _market_metrics(st["sp_v22"]),
                "total": _market_metrics(st["tot_v22"]),
                "flat_roi_pct": round(float(v22_flat["roi"]) * 100.0, 2) if v22_flat.get("roi") is not None else None,
                "quarter_kelly_return_pct": round(float(v22_qk["total_return"]) * 100.0, 2) if v22_qk.get("total_return") is not None else None,
                "quarter_kelly_max_dd_pct": round(float(v22_qk["max_drawdown"]) * 100.0, 2) if v22_qk.get("max_drawdown") is not None else None,
            },
            "v23_joint_sim": {
                "ml": _market_metrics(st["ml_v23"]),
                "spread": _market_metrics(st["sp_v23"]),
                "total": _market_metrics(st["tot_v23"]),
                "uncertainty_kelly": v23_uk,
            },
            "interval_coverage": {
                "margin_50_nominal_0.50": round(float(np.mean(st["cov_m50"])), 4),
                "margin_80_nominal_0.80": round(float(np.mean(st["cov_m80"])), 4),
                "total_50_nominal_0.50": round(float(np.mean(st["cov_t50"])), 4),
                "total_80_nominal_0.80": round(float(np.mean(st["cov_t80"])), 4),
            },
        }

    report = {
        "version": "v2.3",
        "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "n_sims": n_sims,
        "total_oos_games": total_games,
        "total_leak_checks_passed": total_leak_checks,
        "total_leak_violations": total_leak_violations,
        "runtime_sec": round(time.perf_counter() - t_start, 2),
        "nba_75_25_blend_experiment": nba_blend_decision,
        "sports": sports_out,
    }
    OUT_REPORT.parent.mkdir(parents=True, exist_ok=True)
    OUT_REPORT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


if __name__ == "__main__":
    rep = run_all_v23(n_sims=25_000, n_boot=1000)
    print(f"V2.3 backtest complete: {rep['total_oos_games']} OOS games in {rep['runtime_sec']}s | leaks={rep['total_leak_violations']} ({rep['total_leak_checks_passed']} checks)")
    be = rep["nba_75_25_blend_experiment"]
    print(f"NBA 75/25 blend: ML {be['baseline_recency_only']['ml']['brier']} -> {be['experiment_75_25_full_recency']['ml']['brier']} (delta {be['ml_brier_delta']:+.4f}), SP delta {be['spread_brier_delta']:+.4f}, TOT delta {be['total_brier_delta']:+.4f} | kept={be['kept']}")
    for sp, d in rep["sports"].items():
        v22m, v23m, ic = d["v22_analytical"], d["v23_joint_sim"], d["interval_coverage"]
        print(
            f"  {sp.upper()} (n={d['n_games']}, {d['avg_sim_ms_per_game']}ms/g): "
            f"ML Brier {v22m['ml']['brier']}->{v23m['ml']['brier']} | "
            f"SP {v22m['spread']['brier']}->{v23m['spread']['brier']} | "
            f"TOT {v22m['total']['brier']}->{v23m['total']['brier']} | "
            f"Cov50/80 M={ic['margin_50_nominal_0.50']:.1%}/{ic['margin_80_nominal_0.80']:.1%} "
            f"T={ic['total_50_nominal_0.50']:.1%}/{ic['total_80_nominal_0.80']:.1%} | "
            f"UncKelly={v23m['uncertainty_kelly']['total_return_pct']:+.2f}% (DD {v23m['uncertainty_kelly']['max_drawdown_pct']:.2f}%)"
        )
