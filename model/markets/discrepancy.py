"""Compare model projections with market lines using discrete distributions,
devigging with Power/Shin cross-check, logit market-prior anchoring, alert tiers,
NFL key-number 3/7 promotion, sanity-cap quarantine, multi-book sharp consensus,
and best-book line shopping.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

import config
from data.types import Game, MarketLine
from markets import kelly
from data.books import canonical_book, display_book, is_retail
from data.quality import quote_age_minutes
from markets.consensus import (
    build_consensus,
    build_consensus_excluding,
    canonical_lines,
    home_cover_cond,
    market_margin_pmf,
    market_total_pmf,
    over_cond,
)
from markets.odds import american_to_decimal, devig_with_crosscheck, logit_consensus, prob_to_american
from models.base import Projection
from models.distributions import (
    conditional_win_prob,
    game_pmfs,
    load_quant_defaults,
    market_anchor_logit,
    settle_spread,
    settle_total,
)
from models.simulator import (
    attach_simulation,
    conservative_ev_push,
    data_quality_prob_variance,
    data_quality_variance,
    market_estimation_variance,
    probability_aleatoric,
    settle_moneyline as sim_settle_moneyline,
    settle_spread as sim_settle_spread,
    settle_total as sim_settle_total,
)

TIER_ORDER = ("none", "watch", "actionable", "strong")


@dataclass
class Discrepancy:
    sport: str
    event_id: str
    game: str
    book: str
    market: str          # spread | total | moneyline
    side: str            # home/away team abbr, or over/under
    model_value: float   # model spread (for side), model total, or raw model prob for side
    market_value: float  # market spread (for side), market total, or devigged market prob
    edge: float          # points/goals/runs gap (spread/total) or probability edge (moneyline)
    price: int | None
    model_prob: float | None       # blended conditional win prob used for EV/Kelly
    market_prob: float | None      # devigged consensus market prob
    ev: float | None               # push-aware EV using blended prob
    stake_fraction: float
    reason: str
    tier: str = "watch"            # watch | actionable | strong | suspect
    raw_model_prob: float | None = None
    p_push: float = 0.0
    prob_edge: float = 0.0         # blended_prob - market_prob
    method_sensitive: bool = False
    low_consensus_quality: bool = True
    nfl_key_cross: bool = False
    quarantine_reason: str | None = None
    best_line: float | None = None
    runners_up: list = field(default_factory=list)
    n_books: int = 0
    consensus_books: list = field(default_factory=list)
    dropped_books: list = field(default_factory=list)
    consensus_fair_value: float | None = None
    all_quotes: list = field(default_factory=list)
    agreement_score: float | None = None
    v_epi: float | None = None
    sizing_haircut: float = 1.0
    model_disagreement: bool = False
    market_independent_prob: float | None = None
    market_informed_prob: float | None = None
    sim_prob: float | None = None
    v_aleatoric: float | None = None
    v_epistemic: float | None = None
    v_data_quality: float | None = None
    v_total: float | None = None
    kelly_shrinkage: float = 1.0
    uncertainty_kelly_stake: float | None = None
    research_stake_fraction: float | None = None
    p_win: float | None = None
    p_loss: float | None = None
    drift_downgraded: bool = False
    leave_one_out: bool = False
    n_eff_books: float = 0.0
    model_revision: str = "v2.5"
    parameter_revision: str = "v2.5.0"
    ev_conservative: float | None = None
    var_p_est: float | None = None
    var_param: float | None = None
    fair_american: int | None = None
    quote_age_sec: float | None = None
    stake_hold_reason: str | None = None  # why a non-suspect signal carries no stake

    def to_dict(self) -> dict:
        return asdict(self)


def apply_risk_gates(tier: str, stake: float, raw_prob: float, market_prob: float,
                     data_degraded: bool) -> tuple[str, float, str | None, str | None]:
    """Final safety gates, applied after tiering and sizing.

    1. A raw model probability too far from the market is quarantined as suspect:
       the likelier explanation is a missed injury or bad input, not a real edge.
    2. Degraded inputs may still be tracked as research, but never carry a stake.

    Returns (tier, stake, quarantine_reason, stake_hold_reason). Probabilities and
    model parameters are not changed.
    """
    gates = load_quant_defaults()["alerts"].get("risk_gates") or {}
    max_gap = gates.get("max_model_market_prob_gap")
    gap = abs(raw_prob - market_prob)
    if max_gap is not None and tier not in ("suspect", "none") and gap > float(max_gap):
        return "suspect", 0.0, (
            f"Model and market disagree by {gap * 100:.0f} points of win probability "
            f"(limit {float(max_gap) * 100:.0f}); check for missed news before trusting it"
        ), None
    if data_degraded and gates.get("zero_stake_if_degraded", False):
        return tier, 0.0, None, "degraded_data"
    return tier, stake, None, None


def _crosses_nfl_key(model_home_spread: float, market_home_spread: float, keys: list[int]) -> bool:
    """True if model and market home spreads straddle +key or -key (e.g. -2.5 vs -3.5)."""
    lo, hi = min(model_home_spread, market_home_spread), max(model_home_spread, market_home_spread)
    for k in keys:
        for signed in (k, -k):
            if lo <= signed <= hi and (lo < signed or hi > signed):
                return True
    return False


def _gap_key(sport: str, market: str) -> str:
    sp = sport.upper()
    if market == "spread":
        if sp == "NHL":
            return "NHL_puck_line"
        if sp == "MLB":
            return "MLB_run_line"
        return f"{sp}_spread"
    return f"{sp}_total"


def _classify_tier(
    sport: str,
    market: str,
    ev: float,
    prob_edge: float,
    gap: float,
    *,
    nfl_key_cross: bool = False,
    low_consensus_quality: bool = False,
    method_sensitive: bool = False,
    data_degraded: bool = False,
    agreement_score: float | None = None,
    drift_downgrade: bool = False,
) -> tuple[str, str | None]:
    acfg = load_quant_defaults()["alerts"]
    cap = acfg["sanity_cap_ev"]["moneyline"] if market == "moneyline" else acfg["sanity_cap_ev"]["spread_total"]
    if ev > cap:
        return "suspect", f"EV {ev:.1%} exceeds sanity cap {cap:.0%} (possible stale line or missed injury)"

    gkey = _gap_key(sport, market)
    tier_idx = 0
    for idx, tname in enumerate(("watch", "actionable", "strong"), start=1):
        t = acfg["tiers"][tname]
        if ev < t["min_ev"] or prob_edge < t["min_edge"]:
            continue
        if market == "moneyline":
            tier_idx = idx
        else:
            min_gap = t["min_gap"].get(gkey, 0.5)
            if gap >= min_gap:
                tier_idx = idx
            elif nfl_key_cross and gap >= min_gap - acfg["nfl_key_cross"]["promote_one_tier_if_gap_short_by_at_most"]:
                tier_idx = idx

    if nfl_key_cross and tier_idx >= 1 and tier_idx < 3:
        tier_idx += 1

    if tier_idx >= 1 and method_sensitive:
        tier_idx = max(0, tier_idx - 1)
    if tier_idx >= 1 and low_consensus_quality:
        tier_idx = max(0, tier_idx - 1)
    if tier_idx >= 1 and data_degraded:
        tier_idx = max(0, tier_idx - 1)
    if tier_idx >= 1 and agreement_score is not None:
        if agreement_score < 0.25:
            tier_idx = max(1, tier_idx - 2)  # V2.2 spec: demote 2 tiers, minimum Watch
        elif agreement_score < 0.50:
            tier_idx = max(0, tier_idx - 1)  # V2.2 spec: demote 1 tier

    if tier_idx >= 1 and drift_downgrade:
        tier_idx = max(0, tier_idx - 1)
    return TIER_ORDER[tier_idx], None




def _consensus_for_lines(lines: list[MarketLine], extractor) -> tuple[float | None, bool, bool, int]:
    """Legacy same-line consensus helper (kept for compatibility)."""
    quotes = []
    method_sensitive = False
    for ln in lines:
        pair = extractor(ln)
        if pair is None:
            continue
        a_price, b_price = pair
        if a_price is None or b_price is None:
            continue
        dv = devig_with_crosscheck(a_price, b_price)
        if dv["method_sensitive"]:
            method_sensitive = True
        age_min, _ = quote_age_minutes(ln.last_update, ln.captured_utc)
        quotes.append({"book": ln.book, "prob": dv["p_a"], "age_minutes": age_min})
    if not quotes:
        return None, True, False, 0
    cons = logit_consensus(quotes)
    return cons["prob"], cons["low_consensus_quality"], method_sensitive, cons["n_books"]


# Runner-up books within this EV distance of the best book are reported alongside it.
RUNNER_UP_EV_WINDOW = 0.01


def _shop_label(c: dict, market: str, side_is_first: bool) -> str:
    if market == "moneyline":
        return f"{display_book(c['book'])} {c['price']:+d}"
    if market == "spread":
        lv = c["line"] if side_is_first else -c["line"]
        return f"{display_book(c['book'])} {lv:+g} ({c['price']:+d})"
    return f"{display_book(c['book'])} {c['line']:g} ({c['price']:+d})"


def _pick_best(cands: list[dict]) -> tuple[dict | None, list[dict]]:
    """Best retail quote by EV; runner-ups within RUNNER_UP_EV_WINDOW."""
    retail = [c for c in cands if is_retail(c["book"])]
    pool = retail or cands  # if only a sharp book is available, still evaluate it
    if not pool:
        return None, []
    pool = sorted(pool, key=lambda c: c["ev"], reverse=True)
    best = pool[0]
    runners = [c for c in pool[1:] if best["ev"] - c["ev"] <= RUNNER_UP_EV_WINDOW]
    return best, runners


def find_discrepancies(
    game: Game,
    proj: Projection,
    line: MarketLine | None = None,
    *,
    use_market_anchor: bool = True,
    apply_caps: bool = False,
    now_utc: datetime | None = None,
    drift_downgrade: bool = False,
    model_revision: str = "v2.5",
    parameter_revision: str = "v2.5.0",
) -> list[Discrepancy]:
    """Evaluate spread, total, and moneyline discrepancies for one game.

    Multi-book: builds a sharp-weighted consensus across all usable books, then
    shops every retail book/line/price for each side and keeps the best quote
    (one alert per game/market/side).
    """
    cfg = config.SPORTS[game.sport]
    lines = [line] if line is not None else list(game.lines)
    if not lines or not proj.is_ready:
        return []
    lines = canonical_lines(lines)

    pmfs = game_pmfs(
        game.sport,
        proj.proj_margin_home if proj.proj_margin_home is not None else 0.0,
        proj.proj_total if proj.proj_total is not None else 0.0,
        proj_home_score=proj.proj_home_score,
        proj_away_score=proj.proj_away_score,
        sigma_margin_mult=proj.sigma_margin_mult,
        sigma_total_mult=proj.sigma_total_mult,
    )
    margin_pmf = pmfs["margin_pmf"]
    total_pmf = pmfs["total_pmf"]
    ref_utc = now_utc or datetime.now(timezone.utc)
    cons, kept = build_consensus(
        lines, game.sport,
        proj_margin_home=proj.proj_margin_home,
        proj_total=proj.proj_total,
        now_utc=ref_utc,
        game_start_utc=game.start_utc,
    )
    data_degraded = proj.data_degraded
    ens_all = (proj.adjustments or {}).get("ensemble") or {}
    sim = getattr(proj, "_sim_result", None)
    if sim is None and proj.proj_margin_home is not None and proj.proj_total is not None:
        sim = attach_simulation(game, proj, n_sims=25_000)
    unc_proj = getattr(proj, "uncertainty", None) or {}
    v_dq_base = float(unc_proj.get("v_data_quality") or data_quality_prob_variance(proj.data_quality, game.sport))
    scen_mix = (getattr(proj, "simulation", None) or {}).get("scenario_mixture") or {}
    v_scen_prob = float((scen_mix.get("mixture") or {}).get("var_between_win_prob", 0.0) or 0.0)

    def _ens_for(mkt_key: str) -> tuple[float | None, float | None, float, bool]:
        em = ens_all.get(mkt_key) or ens_all.get("default") or {}
        if not isinstance(em, dict) or not em:
            return None, None, 1.0, False
        ag = em.get("agreement_score")
        ve = em.get("v_epi")
        hc = float(em.get("sizing_haircut", 1.0))
        df = bool(em.get("disagreement_flag", (ag is not None and ag < 0.25)))
        return (float(ag) if ag is not None else None), (float(ve) if ve is not None else None), hc, df
    max_worse_prob = float(load_quant_defaults()["alerts"].get("max_price_worse_than_consensus_prob", 0.015))
    total_anchor = proj.proj_total if proj.proj_total is not None else 44.0
    margin_anchor = proj.proj_margin_home if proj.proj_margin_home is not None else 0.0

    out: list[Discrepancy] = []
    nfl_keys = load_quant_defaults()["alerts"]["nfl_key_cross"]["keys"]

    dq_score_var = float((proj.data_quality or {}).get("score_variance") or 0.0)
    if dq_score_var <= 0.0:
        # Convert legacy data_quality confidence_multiplier into score-scale variance
        dq_cm = float((proj.data_quality or {}).get("confidence_multiplier", 1.0))
        _sp_scale = {"nfl": 1.0, "nba": (14.5 / 13.5) ** 2, "nhl": (2.3 / 13.5) ** 2, "mlb": (3.1 / 13.5) ** 2}.get(game.sport.lower(), 1.0)
        dq_score_var = data_quality_variance(Q=dq_cm, age=0.0, age_ref=60.0, missing_injury=data_degraded, n=100.0, k=5.0) * _sp_scale

    def _unc_kelly(p_win: float, p_push: float, p_loss: float, price: int, blended: float,
                   ve_mkt: float | None, hc_mkt: float, tier_name: str,
                   market_name: str = "moneyline", line_val: float | None = None,
                   quote_age_min: float | None = None) -> dict:
        v_ale = probability_aleatoric(blended)
        # Per-market probability estimation variance: Var(p_hat_k) = V_epi_k + V_param_k + V_dq_k + V_scen_k
        v_scen_k = v_scen_prob if market_name in ("moneyline", "spread") else 0.25 * v_scen_prob
        mev = market_estimation_variance(
            game.sport, market_name,
            proj.proj_margin_home if proj.proj_margin_home is not None else 0.0,
            proj.proj_total if proj.proj_total is not None else 0.0,
            line=line_val,
            v_epi=float(ve_mkt or 0.0),
            sigma2_dq_score=dq_score_var,
            v_scen=v_scen_k,
            sigma_margin_mult=proj.sigma_margin_mult,
            sigma_total_mult=proj.sigma_total_mult,
        )
        var_est = float(mev["var_p"])
        v_epi_eff = float(mev["v_epi"]) + float(mev["v_scen"])
        v_dq_k = float(mev["v_dq"])
        v_param_k = float(mev["v_param"])
        v_tot = v_ale + var_est
        dec = american_to_decimal(price)
        cev = conservative_ev_push(p_win, p_push, p_loss, dec, var_est, z=1.0)
        ev_cons = float(cev["ev_conservative"])
        # Single uncertainty haircut (h_agree=1.0 since V_epi_k is inside var_est); watch & ev_cons<=0 get 0 stake
        no_stake = (tier_name in ("suspect", "watch", "none")) or (ev_cons <= 0.0)
        uk = kelly.uncertainty_stake_fraction(
            p_win, p_push, p_loss, price, var_est,
            h_agree=1.0, suspect=(tier_name == "suspect"),
        )
        fair_am = None
        try:
            fair_am = int(round(prob_to_american(blended)))
        except Exception:
            fair_am = None
        return {
            "stake": 0.0 if no_stake else uk.stake,
            "kelly_shrinkage": uk.shrink_factor,
            "v_aleatoric": v_ale,
            "v_epistemic": v_epi_eff,
            "v_data_quality": v_dq_k,
            "v_param": v_param_k,
            "var_p_est": var_est,
            "v_total": v_tot,
            "ev_conservative": ev_cons,
            "fair_american": fair_am,
            "quote_age_sec": round(float(quote_age_min[0] if isinstance(quote_age_min, (tuple, list)) else quote_age_min) * 60.0, 1) if (quote_age_min is not None and (not isinstance(quote_age_min, (tuple, list)) or quote_age_min[0] is not None)) else None,
        }

    def finish(cands_by_side: list[tuple[str, bool, list[dict]]], market: str) -> None:
        for side, first, cands in cands_by_side:
            best, runners = _pick_best(cands)
            if best is None:
                continue
            if best["ev"] <= 0 or best["prob_edge"] <= 0:
                continue
            tier, q_reason = best["tier_q"]
            if tier == "none":
                continue
            ag_s = best.get("agreement_score")
            ve_s = best.get("v_epi")
            hc_s = float(best.get("sizing_haircut", 1.0))
            df_s = bool(best.get("model_disagreement", False))
            stake = 0.0 if tier in ("suspect", "watch", "none") else best["stake"]
            tier, stake, gate_q, hold_reason = apply_risk_gates(
                tier, stake, best["raw"], best["mkt_p"], data_degraded)
            q_reason = q_reason or gate_q
            shop = [_shop_label(best, market, first)] + [_shop_label(r, market, first) for r in runners[:3]]
            reason = best["reason"] + " | best: " + shop[0]
            if len(shop) > 1:
                reason += " | also: " + ", ".join(shop[1:])
            c = best["cons"]
            reason += f" | consensus {c.n_books} book(s): {', '.join(display_book(b) for b in c.books)}"
            if c.dropped:
                reason += f" | screened out: {', '.join(display_book(b) for b in c.dropped)}"
            if df_s:
                reason += f" | model disagreement (A={ag_s:.2f}, haircut={hc_s:.2f}x)"
            elif ag_s is not None and ag_s < 0.50:
                reason += f" | low model agreement (A={ag_s:.2f}, haircut={hc_s:.2f}x)"
            out.append(Discrepancy(
                sport=game.sport, event_id=game.event_id, game=game.label, book=best["book"],
                market=market, side=side,
                model_value=best["model_value"], market_value=best["market_value"],
                edge=best["edge"], price=best["price"],
                model_prob=round(best["blended"], 4), market_prob=round(best["mkt_p"], 4),
                ev=round(best["ev"], 4), stake_fraction=round(stake, 4),
                reason=reason, tier=tier, raw_model_prob=round(best["raw"], 4),
                p_push=round(best["p_push"], 4), prob_edge=round(best["prob_edge"], 4),
                method_sensitive=c.method_sensitive, low_consensus_quality=c.low_quality,
                nfl_key_cross=best.get("key_cross", False), quarantine_reason=q_reason,
                best_line=(best.get("side_line") if "side_line" in best else best.get("line")),
                runners_up=[{"book": r["book"], "line": r.get("line"), "price": r["price"], "ev": round(r["ev"], 4)}
                            for r in runners[:3]],
                n_books=len(kept[market]), consensus_books=list(c.books), dropped_books=list(c.dropped),
                consensus_fair_value=round(c.fair_value, 3) if c.fair_value is not None else None,
                all_quotes=[{"book": q["book"], "line": q.get("line"), "price": q["price"], "ev": round(q["ev"], 4)}
                            for q in sorted(cands, key=lambda q: q["ev"], reverse=True)],
                agreement_score=round(ag_s, 4) if ag_s is not None else None,
                v_epi=round(ve_s, 6) if ve_s is not None else None,
                sizing_haircut=round(hc_s, 4),
                model_disagreement=df_s,
                market_independent_prob=round(best["raw"], 4),
                market_informed_prob=round(best["blended"], 4),
                sim_prob=round(best["sim_prob"], 4) if best.get("sim_prob") is not None else None,
                v_aleatoric=round(best["v_aleatoric"], 6) if best.get("v_aleatoric") is not None else None,
                v_epistemic=round(best["v_epistemic"], 6) if best.get("v_epistemic") is not None else None,
                v_data_quality=round(best["v_data_quality"], 6) if best.get("v_data_quality") is not None else None,
                v_total=round(best["v_total"], 6) if best.get("v_total") is not None else None,
                kelly_shrinkage=round(best.get("kelly_shrinkage", 1.0), 4),
                uncertainty_kelly_stake=round(stake, 4),
                research_stake_fraction=round(stake, 4),
                p_win=round(best["p_win"], 6) if best.get("p_win") is not None else None,
                p_loss=round(best["p_loss"], 6) if best.get("p_loss") is not None else None,
                drift_downgraded=bool(drift_downgrade),
                leave_one_out=bool(c.leave_one_out),
                n_eff_books=round(float(getattr(c, "n_eff_books", c.n_books)), 3),
                model_revision=model_revision,
                parameter_revision=parameter_revision,
                ev_conservative=round(best["ev_conservative"], 4) if best.get("ev_conservative") is not None else None,
                var_p_est=round(best["var_p_est"], 6) if best.get("var_p_est") is not None else None,
                var_param=round(best["v_param"], 6) if best.get("v_param") is not None else None,
                fair_american=best.get("fair_american"),
                quote_age_sec=best.get("quote_age_sec"),
                stake_hold_reason=hold_reason,
            ))

    # ---------------- SPREAD ----------------
    cs = cons["spread"]
    ag_sp, ve_sp, hc_sp, df_sp = _ens_for("spread")
    if proj.proj_margin_home is not None and cs.fair_value is not None:
        model_spread_home = -proj.proj_margin_home
        home_c, away_c = [], []
        for ln in kept["spread"]:
            cs_book = build_consensus_excluding(
                kept["spread"], "spread", game.sport, ln.book, full_consensus=cs,
                proj_margin_home=proj.proj_margin_home, proj_total=proj.proj_total,
                now_utc=ref_utc, game_start_utc=game.start_utc,
            )
            mkt_pmf = market_margin_pmf(game.sport, cs_book.fair_value, total_anchor)
            p_hw, p_push, p_hl = settle_spread(margin_pmf, ln.spread_home)
            raw_home = conditional_win_prob(p_hw, p_hl)
            if sim is not None:
                sim_sp = sim_settle_spread(sim.home_scores, sim.away_scores, ln.spread_home, "home", weights=sim.weights)
                sim_home = sim_sp.p_cond
                raw_home = sim_home
                p_push = sim_sp.p_push
            else:
                sim_home = raw_home
            mk_home, _ = home_cover_cond(mkt_pmf, ln.spread_home)
            gap = abs(proj.proj_margin_home - (-ln.spread_home))
            key_cross = (game.sport == "nfl") and _crosses_nfl_key(model_spread_home, ln.spread_home, nfl_keys)
            for home_side, raw_cond, mkt_p, price in (
                (True, raw_home, mk_home, ln.spread_home_price),
                (False, 1.0 - raw_home, 1.0 - mk_home, ln.spread_away_price),
            ):
                if price is None:
                    continue
                blended = market_anchor_logit(raw_cond, mkt_p, game.sport, "spread",
                                              low_consensus_quality=cs_book.low_quality)[0] if use_market_anchor else raw_cond
                p_win = blended * (1.0 - p_push)
                p_loss = (1.0 - blended) * (1.0 - p_push)
                ev = kelly.expected_value_push(p_win, p_loss, price)
                prob_edge = blended - mkt_p
                dv_book = devig_with_crosscheck(ln.spread_home_price, ln.spread_away_price)
                book_fair_p = dv_book["p_a"] if home_side else dv_book["p_b"]
                if (book_fair_p - mkt_p) > max_worse_prob:
                    continue
                tier_q = _classify_tier(game.sport, "spread", ev, prob_edge, gap, nfl_key_cross=key_cross,
                                        low_consensus_quality=cs_book.low_quality, method_sensitive=cs_book.method_sensitive,
                                        data_degraded=data_degraded, agreement_score=ag_sp, drift_downgrade=drift_downgrade)
                note = (" [crosses key 3/7]" if key_cross else "") + (" [degraded data]" if data_degraded else "")
                side_line = ln.spread_home if home_side else -ln.spread_home
                uk_d = _unc_kelly(p_win, p_push, p_loss, price, blended, ve_sp, hc_sp, tier_q[0], market_name="spread", line_val=ln.spread_home, quote_age_min=quote_age_minutes(ln.captured_utc, ref_utc))
                cand = dict(
                    book=ln.book, line=ln.spread_home, side_line=side_line, price=price, ev=ev, prob_edge=prob_edge, blended=blended,
                    mkt_p=mkt_p, raw=raw_cond, p_push=p_push, p_win=p_win, p_loss=p_loss, tier_q=tier_q, cons=cs_book, key_cross=key_cross,
                    agreement_score=ag_sp, v_epi=ve_sp, sizing_haircut=hc_sp, model_disagreement=df_sp,
                    sim_prob=(sim_home if home_side else 1.0 - sim_home),
                    **uk_d,
                    model_value=round(model_spread_home if home_side else -model_spread_home, 2),
                    market_value=ln.spread_home if home_side else -ln.spread_home,
                    edge=round(gap, 2),
                    reason=(f"model {cfg.spread_label} {game.home.abbr} {model_spread_home:+.1f} "
                            f"vs consensus fair {game.home.abbr} {-cs.fair_value:+.1f}; book line "
                            f"{(ln.spread_home if home_side else -ln.spread_home):+g} "
                            f"(raw {raw_cond:.1%}, blend {blended:.1%}, mkt {mkt_p:.1%}){note}"),
                )
                (home_c if home_side else away_c).append(cand)
        finish([(game.home.abbr, True, home_c), (game.away.abbr, False, away_c)], "spread")

    # ---------------- TOTAL ----------------
    ct = cons["total"]
    ag_tot, ve_tot, hc_tot, df_tot = _ens_for("total")
    if proj.proj_total is not None and ct.fair_value is not None:
        over_c, under_c = [], []
        for ln in kept["total"]:
            ct_book = build_consensus_excluding(
                kept["total"], "total", game.sport, ln.book, full_consensus=ct,
                proj_margin_home=proj.proj_margin_home, proj_total=proj.proj_total,
                now_utc=ref_utc, game_start_utc=game.start_utc,
            )
            mkt_tpmf = market_total_pmf(game.sport, ct_book.fair_value, margin_anchor)
            p_ov, p_push, p_un = settle_total(total_pmf, ln.total)
            raw_ov = conditional_win_prob(p_ov, p_un)
            if sim is not None:
                sim_tot = sim_settle_total(sim.home_scores, sim.away_scores, ln.total, "over", weights=sim.weights)
                sim_ov = sim_tot.p_cond
                raw_ov = sim_ov
                p_push = sim_tot.p_push
            else:
                sim_ov = raw_ov
            mk_ov, _ = over_cond(mkt_tpmf, ln.total)
            gap = abs(proj.proj_total - ln.total)
            for is_over, raw_cond, mkt_p, price in (
                (True, raw_ov, mk_ov, ln.over_price),
                (False, 1.0 - raw_ov, 1.0 - mk_ov, ln.under_price),
            ):
                if price is None:
                    continue
                blended = market_anchor_logit(raw_cond, mkt_p, game.sport, "total",
                                              low_consensus_quality=ct_book.low_quality)[0] if use_market_anchor else raw_cond
                p_win = blended * (1.0 - p_push)
                p_loss = (1.0 - blended) * (1.0 - p_push)
                ev = kelly.expected_value_push(p_win, p_loss, price)
                prob_edge = blended - mkt_p
                dv_book = devig_with_crosscheck(ln.over_price, ln.under_price)
                book_fair_p = dv_book["p_a"] if is_over else dv_book["p_b"]
                if (book_fair_p - mkt_p) > max_worse_prob:
                    continue
                tier_q = _classify_tier(game.sport, "total", ev, prob_edge, gap, nfl_key_cross=False,
                                        low_consensus_quality=ct_book.low_quality, method_sensitive=ct_book.method_sensitive,
                                        data_degraded=data_degraded, agreement_score=ag_tot, drift_downgrade=drift_downgrade)
                uk_d = _unc_kelly(p_win, p_push, p_loss, price, blended, ve_tot, hc_tot, tier_q[0], market_name="total", line_val=ln.total, quote_age_min=quote_age_minutes(ln.captured_utc, ref_utc))
                cand = dict(
                    book=ln.book, line=ln.total, price=price, ev=ev, prob_edge=prob_edge, blended=blended,
                    mkt_p=mkt_p, raw=raw_cond, p_push=p_push, p_win=p_win, p_loss=p_loss, tier_q=tier_q, cons=ct_book,
                    agreement_score=ag_tot, v_epi=ve_tot, sizing_haircut=hc_tot, model_disagreement=df_tot,
                    sim_prob=(sim_ov if is_over else 1.0 - sim_ov),
                    **uk_d,
                    model_value=round(proj.proj_total, 2), market_value=ln.total, edge=round(gap, 2),
                    reason=(f"model total {proj.proj_total:.1f} vs consensus fair {ct.fair_value:.1f}; "
                            f"book line {ln.total:g} (raw {raw_cond:.1%}, blend {blended:.1%}, mkt {mkt_p:.1%})"),
                )
                (over_c if is_over else under_c).append(cand)
        finish([("over", True, over_c), ("under", False, under_c)], "total")

    # ---------------- MONEYLINE ----------------
    cm = cons["moneyline"]
    ag_ml, ve_ml, hc_ml, df_ml = _ens_for("ml")
    if cm.fair_value is not None:
        if sim is not None:
            sim_ml_o = sim_settle_moneyline(sim.home_scores, sim.away_scores, game.sport, "home", weights=sim.weights)
            sim_ml_home = sim_ml_o.p_cond
            p_tie_ml = sim_ml_o.p_push
            raw_ml_home = sim_ml_home
        else:
            raw_ml_home = proj.home_win_prob if proj.home_win_prob is not None else pmfs["ml_home"]
            sim_ml_home = raw_ml_home
            _, p_tie_ml, _ = pmfs["ml_wpl"]
        home_c, away_c = [], []
        for ln in kept["moneyline"]:
            cm_book = build_consensus_excluding(
                kept["moneyline"], "moneyline", game.sport, ln.book, full_consensus=cm,
                proj_margin_home=proj.proj_margin_home, proj_total=proj.proj_total,
                now_utc=ref_utc, game_start_utc=game.start_utc,
            )
            mkt_home = cm_book.fair_value
            for home_side, raw_p, mkt_p, price in (
                (True, raw_ml_home, mkt_home, ln.ml_home),
                (False, 1.0 - raw_ml_home, 1.0 - mkt_home, ln.ml_away),
            ):
                if price is None:
                    continue
                blended = market_anchor_logit(raw_p, mkt_p, game.sport, "moneyline",
                                              low_consensus_quality=cm_book.low_quality)[0] if use_market_anchor else raw_p
                p_win = blended * (1.0 - p_tie_ml)
                p_loss = (1.0 - blended) * (1.0 - p_tie_ml)
                ev = kelly.expected_value_push(p_win, p_loss, price)
                prob_edge = blended - mkt_p
                dv_book = devig_with_crosscheck(ln.ml_home, ln.ml_away)
                book_fair_p = dv_book["p_a"] if home_side else dv_book["p_b"]
                if (book_fair_p - mkt_p) > max_worse_prob:
                    continue
                tier_q = _classify_tier(game.sport, "moneyline", ev, prob_edge, 0.0, nfl_key_cross=False,
                                        low_consensus_quality=cm_book.low_quality, method_sensitive=cm_book.method_sensitive,
                                        data_degraded=data_degraded, agreement_score=ag_ml, drift_downgrade=drift_downgrade)
                uk_d = _unc_kelly(p_win, p_tie_ml, p_loss, price, blended, ve_ml, hc_ml, tier_q[0], market_name="moneyline", line_val=None, quote_age_min=quote_age_minutes(ln.captured_utc, ref_utc))
                cand = dict(
                    book=ln.book, line=None, price=price, ev=ev, prob_edge=prob_edge, blended=blended,
                    mkt_p=mkt_p, raw=raw_p, p_push=p_tie_ml, p_win=p_win, p_loss=p_loss, tier_q=tier_q, cons=cm_book,
                    agreement_score=ag_ml, v_epi=ve_ml, sizing_haircut=hc_ml, model_disagreement=df_ml,
                    sim_prob=(sim_ml_home if home_side else 1.0 - sim_ml_home),
                    **uk_d,
                    model_value=round(raw_p, 4), market_value=round(mkt_p, 4), edge=round(prob_edge, 4),
                    reason=(f"model ML {raw_p:.1%} (blend {blended:.1%}) vs consensus {mkt_p:.1%} ({price:+d})"),
                )
                (home_c if home_side else away_c).append(cand)
        finish([(game.home.abbr, True, home_c), (game.away.abbr, False, away_c)], "moneyline")


    # V2.5 Priority 6: record exact originally published simulation probabilities for every evaluated market
    eval_markets: list[dict] = []
    dq_status = "degraded" if data_degraded else "clean"
    if sim is not None:
        sim_ml_h = sim_settle_moneyline(sim.home_scores, sim.away_scores, game.sport, "home", weights=sim.weights)
        cm_fair = cons["moneyline"].fair_value
        ml_inf_h = (
            market_anchor_logit(sim_ml_h.p_cond, cm_fair, game.sport, "moneyline",
                                low_consensus_quality=cons["moneyline"].low_quality)[0]
            if (use_market_anchor and cm_fair is not None) else sim_ml_h.p_cond
        )
        ml_price_h = next((ln.ml_home for ln in kept["moneyline"] if ln.ml_home is not None), None)
        eval_markets.append({
            "market": "moneyline", "side": game.home.abbr, "reference_line": None,
            "win_prob": round(float(sim_ml_h.p_win), 6), "loss_prob": round(float(sim_ml_h.p_loss), 6),
            "push_prob": round(float(sim_ml_h.p_push), 6),
            "market_independent_prob": round(float(sim_ml_h.p_cond), 6),
            "market_informed_prob": round(float(ml_inf_h), 6),
            "offered_price": ml_price_h, "data_quality_status": dq_status,
            "model_version": proj.model_name, "model_revision": model_revision,
            "parameter_revision": parameter_revision,
        })
        if kept["spread"]:
            import statistics as _st
            ref_sp = float(_st.median([ln.spread_home for ln in kept["spread"] if ln.spread_home is not None]))
            sim_sp_h = sim_settle_spread(sim.home_scores, sim.away_scores, ref_sp, "home", weights=sim.weights)
            mk_sp_h = None
            if cons["spread"].fair_value is not None:
                mk_sp_h, _ = home_cover_cond(market_margin_pmf(game.sport, cons["spread"].fair_value, total_anchor), ref_sp)
            sp_inf_h = (
                market_anchor_logit(sim_sp_h.p_cond, mk_sp_h, game.sport, "spread",
                                    low_consensus_quality=cons["spread"].low_quality)[0]
                if (use_market_anchor and mk_sp_h is not None) else sim_sp_h.p_cond
            )
            sp_price_h = next((ln.spread_home_price for ln in kept["spread"] if ln.spread_home == ref_sp), kept["spread"][0].spread_home_price)
            eval_markets.append({
                "market": "spread", "side": game.home.abbr, "reference_line": ref_sp,
                "win_prob": round(float(sim_sp_h.p_win), 6), "loss_prob": round(float(sim_sp_h.p_loss), 6),
                "push_prob": round(float(sim_sp_h.p_push), 6),
                "market_independent_prob": round(float(sim_sp_h.p_cond), 6),
                "market_informed_prob": round(float(sp_inf_h), 6),
                "offered_price": sp_price_h, "data_quality_status": dq_status,
                "model_version": proj.model_name, "model_revision": model_revision,
                "parameter_revision": parameter_revision,
            })
        if kept["total"]:
            import statistics as _st
            ref_tot = float(_st.median([ln.total for ln in kept["total"] if ln.total is not None]))
            sim_tot_o = sim_settle_total(sim.home_scores, sim.away_scores, ref_tot, "over", weights=sim.weights)
            mk_tot_o = None
            if cons["total"].fair_value is not None:
                mk_tot_o, _ = over_cond(market_total_pmf(game.sport, cons["total"].fair_value, margin_anchor), ref_tot)
            tot_inf_o = (
                market_anchor_logit(sim_tot_o.p_cond, mk_tot_o, game.sport, "total",
                                    low_consensus_quality=cons["total"].low_quality)[0]
                if (use_market_anchor and mk_tot_o is not None) else sim_tot_o.p_cond
            )
            tot_price_o = next((ln.over_price for ln in kept["total"] if ln.total == ref_tot), kept["total"][0].over_price)
            eval_markets.append({
                "market": "total", "side": "over", "reference_line": ref_tot,
                "win_prob": round(float(sim_tot_o.p_win), 6), "loss_prob": round(float(sim_tot_o.p_loss), 6),
                "push_prob": round(float(sim_tot_o.p_push), 6),
                "market_independent_prob": round(float(sim_tot_o.p_cond), 6),
                "market_informed_prob": round(float(tot_inf_o), 6),
                "offered_price": tot_price_o, "data_quality_status": dq_status,
                "model_version": proj.model_name, "model_revision": model_revision,
                "parameter_revision": parameter_revision,
            })
        if isinstance(proj.simulation, dict):
            proj.simulation["evaluated_markets"] = eval_markets

    if apply_caps:
        kelly.apply_slate_caps(out)
    return out
