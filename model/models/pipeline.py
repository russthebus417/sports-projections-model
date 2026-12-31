"""Authoritative Unified Prediction & Evaluation Pipeline (V2.5 Priority 1 & 3).

Single canonical calculation engine shared by:
  * Live scans & slates (run.py)
  * Historical walk-forward replay (backtest/runner_v22.py, backtest/runner_v23.py)
  * Automated grading (evaluate.py)
  * Offline mobile dashboard (dashboard.py)

Guarantees:
  1. Identical ensemble blending weights in live and historical replay (canonical ML-weight margin blend).
  2. Identical weighted scenario-mixture joint simulation and market probability evaluation.
  3. Explicit degraded_reasons whenever fallback weights or insufficient Elo history occur.
  4. Strict Priority 3 execution order:
       predictions -> discrepancies -> data-quality & drift safeguards ->
       dedupe -> exposure caps (1.0% bet / 1.5% game / 5.0% slate) ->
       persist immutable snapshots & paper-position ledger -> publish identically to CLI & dashboard.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from copy import deepcopy
from pathlib import Path
from typing import Any, Callable

import config
from data.types import Game
from markets import kelly
from markets.discrepancy import TIER_ORDER, Discrepancy, find_discrepancies
from models.base import GameContext, Projection
from models.distributions import conditional_win_prob, game_pmfs, settle_spread, settle_total
from models.ensemble import combine_ensemble, load_ensemble_weights
from models.simulator import attach_simulation

MODEL_REVISION = "v2.5"


def parameter_revision() -> str:
    """Deterministic revision tag hashing quant_defaults.json and ensemble_weights.json."""
    h = hashlib.sha1()
    for p in (config.ROOT / "quant_defaults.json", config.DATA_DIR / "ensemble_weights.json"):
        if p.exists():
            h.update(p.read_bytes())
    return f"v2.5-{h.hexdigest()[:8]}"


def _mark_proj_degraded(proj: Projection, reason: str) -> None:
    dq = dict(proj.data_quality or {})
    reasons = list(dq.get("degraded_reasons") or [])
    fallbacks = list(dq.get("fallbacks") or [])
    if reason not in reasons:
        reasons.append(reason)
    if reason not in fallbacks:
        fallbacks.append(reason)
    dq["degraded_reasons"] = reasons
    dq["fallbacks"] = fallbacks
    dq["degraded"] = True
    dq["confidence_multiplier"] = round(max(0.35, float(dq.get("confidence_multiplier", 1.0)) * 0.90), 3)
    proj.data_quality = dq


def canonical_ensemble_blend(
    sport: str,
    proj: Projection,
    elo_pred: dict[str, Any] | None,
    weights_sport: dict[str, Any] | None = None,
    *,
    elo_games_home: int = 10,
    elo_games_away: int = 10,
    elo_min_games: int = 3,
) -> Projection:
    """Single canonical ensemble blend used by both live scans and historical backtests.

    Fixes V2.4 divergence: uses w_ml["weights"] for margin blending (matching runner_v22)
    and w_tot["weights"] for total blending in EVERY code path. Never silently substitutes
    equal weights or skips Elo without flagging degraded_reasons.
    """
    if not proj.is_ready:
        return proj

    if elo_pred is None or elo_games_home < elo_min_games or elo_games_away < elo_min_games:
        _mark_proj_degraded(proj, "elo_insufficient_history_fallback")
        return proj

    ws_all = weights_sport if weights_sport is not None else load_ensemble_weights().get(sport, {})
    fallback_w = {"weights": [0.5, 0.5], "mode": "logit", "temperature": 1.0, "s_ref": 0.06}
    used_fallback_weights = False
    w_ml = ws_all.get("ml")
    w_sp = ws_all.get("spread")
    w_tot = ws_all.get("total")
    if not w_ml or not w_sp or not w_tot:
        used_fallback_weights = True
        w_ml = w_ml or fallback_w
        w_sp = w_sp or fallback_w
        w_tot = w_tot or fallback_w
        _mark_proj_degraded(proj, "equal_ensemble_weights_fallback")

    # The NBA lineup model is far more accurate than Elo, so Elo keeps only a small say in its winner and margin.
    if (proj.adjustments or {}).get("method") == "lineup":
        w_ml, w_sp = {**w_ml, "weights": [0.9, 0.1]}, {**w_sp, "weights": [0.9, 0.1]}

    # Tested together with the quarterback change Elo now receives (models/nfl_rating.py).
    if sport == "nfl" and ((proj.adjustments or {}).get("internal_weight_research") or {}).get("qb_elo_margin") is not None:
        from models.nfl_rating import BLEND
        w_ml = {**w_ml, "weights": [BLEND, 1 - BLEND]}

    pA_ml = proj.home_win_prob if proj.home_win_prob is not None else 0.5
    ens_ml = combine_ensemble(
        [pA_ml, elo_pred["home_win_prob"]], w_ml["weights"],
        mode=w_ml.get("mode", "logit"), temperature=w_ml.get("temperature", 1.0), s_ref=w_ml.get("s_ref", 0.06),
    )

    # Canonical margin & total blend: margin uses w_ml["weights"] (identical to runner_v22!)
    bm = float(w_ml["weights"][0]) * float(proj.proj_margin_home) + float(w_ml["weights"][1]) * float(elo_pred["proj_margin"])
    bt = float(w_tot["weights"][0]) * float(proj.proj_total) + float(w_tot["weights"][1]) * float(elo_pred["proj_total"])

    pmfsA = game_pmfs(sport, float(proj.proj_margin_home), float(proj.proj_total), sigma_total_mult=proj.sigma_total_mult)
    sp_mid = round(-bm * 2.0) / 2.0
    tot_mid = round(bt * 2.0) / 2.0
    pA_sp = conditional_win_prob(*settle_spread(pmfsA["margin_pmf"], sp_mid)[0::2])
    pB_sp = conditional_win_prob(*settle_spread(elo_pred["margin_pmf"], sp_mid)[0::2])
    ens_sp = combine_ensemble(
        [pA_sp, pB_sp], w_sp["weights"],
        mode=w_sp.get("mode", "logit"), temperature=w_sp.get("temperature", 1.0), s_ref=w_sp.get("s_ref", 0.06),
    )
    pA_tot = conditional_win_prob(*settle_total(pmfsA["total_pmf"], tot_mid)[0::2])
    pB_tot = conditional_win_prob(*settle_total(elo_pred["total_pmf"], tot_mid)[0::2])
    ens_tot = combine_ensemble(
        [pA_tot, pB_tot], w_tot["weights"],
        mode=w_tot.get("mode", "logit"), temperature=w_tot.get("temperature", 1.0), s_ref=w_tot.get("s_ref", 0.06),
    )

    proj.adjustments = dict(proj.adjustments or {})
    proj.adjustments["model_A"] = {
        "margin": proj.proj_margin_home, "total": proj.proj_total, "ml_home": round(pA_ml, 4),
    }
    proj.adjustments["model_B_elo"] = {
        "margin": round(float(elo_pred["proj_margin"]), 2),
        "total": round(float(elo_pred["proj_total"]), 2),
        "ml_home": round(float(elo_pred["home_win_prob"]), 4),
        "elo_home": round(float(elo_pred.get("elo_home", 1500.0)), 1),
        "elo_away": round(float(elo_pred.get("elo_away", 1500.0)), 1),
    }
    if sport == "mlb" and elo_pred.get("park_research"):
        proj.adjustments["mlb_park_research"] = elo_pred["park_research"]
    proj.adjustments["ensemble"] = {
        "ml": {**ens_ml, "weights": list(w_ml["weights"])},
        "spread": {**ens_sp, "weights": list(w_sp["weights"])},
        "total": {**ens_tot, "weights": list(w_tot["weights"])},
        "margin_weight_source": "ml",
        "fallback_weights_used": used_fallback_weights,
    }
    proj.proj_margin_home = round(bm, 2)
    proj.proj_total = round(bt, 2)
    proj.home_win_prob = round(float(ens_ml["p_ens"]), 4)
    proj.proj_home_score = round(0.5 * (bt + bm), 2)
    proj.proj_away_score = round(0.5 * (bt - bm), 2)
    if (proj.adjustments or {}).get("how") and "elo_diff" in elo_pred:
        try:      # an explanation must never cost us the projection
            import how
            from models.elo import ELO_CONFIGS
            iw = proj.adjustments.get("internal_weight_research") or {}; whole = float(iw.get("qb_elo_margin") or 0.0) if sport == "nfl" else 0.0
            qb = tuple(iw.get("qb_elo_sides") or (whole, 0.0)) if whole else (0.0, 0.0)
            proj.adjustments["how_final"] = how.combine(proj.adjustments["how"], float(w_ml["weights"][0]), elo_pred, ELO_CONFIGS[sport].elo_per_unit, qb, proj.proj_margin_home, (float(w_tot["weights"][0]), proj.proj_total), iw.get("hurt_elo_pieces") or [])
        except Exception as exc:
            print(f"WARNING: no breakdown for this game: {exc!r}")
    if "+elo_v22" not in proj.model_name:
        proj.model_name = f"{proj.model_name}+elo_v22"
    return proj


@dataclass
class GamePipelineResult:
    game: Game
    ctx: GameContext
    proj: Projection
    alerts: list[Discrepancy]
    evaluated_markets: list[dict[str, Any]] = field(default_factory=list)


def run_game_pipeline(
    game: Game,
    ctx: GameContext,
    proj: Projection,
    *,
    elo_pred: dict[str, Any] | None = None,
    elo_games_home: int = 10,
    elo_games_away: int = 10,
    weights_sport: dict[str, Any] | None = None,
    n_sims: int = 25_000,
    now_utc: datetime | None = None,
    use_market_anchor: bool = True,
    drift_downgrade: bool = False,
    apply_ensemble: bool = True,
    model_revision: str = MODEL_REVISION,
    param_revision: str | None = None,
    pilot_policy: dict | None = None,
    past: dict | None = None,
    live: bool = False,
    shift: float = 0.0,
    shift_note: str = "",
) -> GamePipelineResult:
    """Authoritative single-game pipeline (identical for live scans and historical replay)."""
    if config.standalone_predictions():
        # Defense in depth: all callers, including research/CLI, get the same runtime isolation.
        game.lines = []
        use_market_anchor = False
        shift, past = 0., None
    prev = (param_revision or parameter_revision()) + ("-chance2" if live else "")      # records of win chances start over
    def simulate(p):
        if apply_ensemble and p.is_ready:
            p = canonical_ensemble_blend(
                game.sport, p, elo_pred, weights_sport,
                elo_games_home=elo_games_home, elo_games_away=elo_games_away,
            )
        if shift and p.is_ready:      # NBA player props that are missing or low (gap_reasons.py)
            import past_lines
            p.adjustments = dict(p.adjustments or {}); past_lines.nudge(game.sport, p, shift, "propstell", shift_note)
        if (past or live) and p.is_ready and not config.standalone_predictions():      # live only: what the books' lines for earlier games say (past_lines.py)
            import past_lines
            before = deepcopy(p)
            try: past_lines.apply(game.sport, p, past, game.home.abbr, game.away.abbr)
            except Exception as exc:
                print(f"WARNING: past lines skipped: {exc!r}"); p = before
        if p.is_ready:
            attach_simulation(game, p, ctx, n_sims=n_sims)
            if live:
                import past_lines
                past_lines.surer(game.sport, p)
        return p

    # Historical/replay callers never opt into a live-feed pilot.
    candidate = None
    if pilot_policy:
        from forecast_pilot import raw_candidate, projection
        try:
            candidate = raw_candidate(game, ctx, proj, pilot_policy, now_utc or datetime.now(timezone.utc))
        except Exception as exc:
            print(f"WARNING: skipping evidence pilot: {type(exc).__name__}")
    if candidate:
        trial, info = candidate
        baseline = simulate(deepcopy(proj))
        try:
            treated = simulate(trial)
            before, after = projection(baseline), projection(treated)
            if before != after:
                treated.adjustments["live_pilot"] = {**info, "baseline": before, "forecast": after,
                                                     "baseline_model_A": baseline.adjustments.get("model_A")}
                proj = treated
                prev += "-" + info["version"] + "-" + info["factor"]
            else:
                proj = baseline
        except Exception as exc:
            print(f"WARNING: pilot simulation failed; using original forecast: {type(exc).__name__}")
            proj = baseline
    else:
        proj = simulate(proj)
    alerts = (
        find_discrepancies(
            game, proj,
            use_market_anchor=use_market_anchor,
            apply_caps=False,  # Slate-level caps applied in finalize_slate() BEFORE persistence!
            now_utc=now_utc,
            drift_downgrade=drift_downgrade,
            model_revision=model_revision,
            parameter_revision=prev,
        )
        if game.lines else []
    )
    eval_mkts = list((getattr(proj, "simulation", None) or {}).get("evaluated_markets") or [])
    return GamePipelineResult(game=game, ctx=ctx, proj=proj, alerts=alerts, evaluated_markets=eval_mkts)


def finalize_slate(
    game_results: list[GamePipelineResult],
    *,
    min_tier: str = "watch",
    dedupe_fn: Callable[[Discrepancy], bool] | None = None,
    per_bet: float | None = None,
    per_game: float | None = None,
    per_slate: float | None = None,
) -> dict[str, Any]:
    """Enforce exact Priority 3 execution order BEFORE persistence & publishing:

      1. Collect all research signals (uncapped research_stake_fraction preserved).
      2. Separate suspect signals (stake_fraction = 0.0).
      3. Filter eligible signals (tier >= min_tier) & deduplicate.
      4. Apply per-bet (1.0%), per-game (1.5%), and slate (5.0%) exposure caps.
      5. Sync final capped stakes onto each game's alerts so DB, CLI, and dashboard match 100%.
    """
    min_rank = TIER_ORDER.index(min_tier) if min_tier in TIER_ORDER else 1
    research_signals: list[Discrepancy] = []
    eligible: list[Discrepancy] = []
    suspects: list[Discrepancy] = []

    for gr in game_results:
        for a in gr.alerts:
            if a.research_stake_fraction is None:
                a.research_stake_fraction = round(float(a.stake_fraction), 4)
            research_signals.append(a)
            if a.tier == "suspect":
                a.stake_fraction = 0.0
                suspects.append(a)
                continue
            rank = TIER_ORDER.index(a.tier) if a.tier in TIER_ORDER else 0
            if rank < min_rank:
                a.stake_fraction = 0.0
                continue
            if dedupe_fn is not None and not dedupe_fn(a):
                a.stake_fraction = 0.0
                continue
            eligible.append(a)

    # Apply per-bet (1.0%), per-game (1.5%), and slate (5.0%) exposure caps to eligible paper positions
    kelly.apply_slate_caps(eligible, per_bet=per_bet, per_game=per_game, per_slate=per_slate)

    paper_positions = sorted(
        [a for a in eligible if a.stake_fraction > 0 or a.tier in ("watch", "actionable", "strong")],
        key=lambda a: (TIER_ORDER.index(a.tier) if a.tier in TIER_ORDER else 0, a.ev or 0.0),
        reverse=True,
    )
    return {
        "research_signals": research_signals,
        "paper_positions": paper_positions,
        "suspects": suspects,
        "game_results": game_results,
    }
