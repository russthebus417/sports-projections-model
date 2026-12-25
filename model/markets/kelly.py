"""Push-aware Expected Value and fractional Kelly staking with slate caps."""
from __future__ import annotations

from typing import Sequence

import config
from markets.odds import american_to_decimal
from models.distributions import load_quant_defaults


def expected_value(prob: float, american_price: float) -> float:
    """Expected profit per $1 staked assuming no push (or conditional no-push prob)."""
    return prob * american_to_decimal(american_price) - 1


def expected_value_push(p_win: float, p_loss: float, american_price: float) -> float:
    """Push-aware expected profit per $1 staked: P_win * (d - 1) - P_loss."""
    b = american_to_decimal(american_price) - 1.0
    return p_win * b - p_loss


def kelly_fraction(prob: float, american_price: float) -> float:
    """Full Kelly bankroll fraction (no-push / conditional prob). Floored at 0."""
    b = american_to_decimal(american_price) - 1
    q = 1 - prob
    return max(0.0, (b * prob - q) / b)


def kelly_fraction_push(p_win: float, p_loss: float, american_price: float) -> float:
    """Exact push-aware full Kelly: (b * P_win - P_loss) / (b * (P_win + P_loss))."""
    denom = p_win + p_loss
    if denom <= 0:
        return 0.0
    b = american_to_decimal(american_price) - 1.0
    if b <= 0:
        return 0.0
    return max(0.0, (b * p_win - p_loss) / (b * denom))


def stake_fraction(prob: float, american_price: float,
                   fraction: float | None = None,
                   max_stake: float | None = None) -> float:
    kcfg = load_quant_defaults()["kelly"]
    frac = kcfg["fraction"] if fraction is None else fraction
    cap = config.KELLY_MAX_STAKE if max_stake is None else max_stake
    return min(kelly_fraction(prob, american_price) * frac, cap)


def stake_fraction_push(p_win: float, p_loss: float, american_price: float,
                        fraction: float | None = None,
                        max_stake: float | None = None) -> float:
    kcfg = load_quant_defaults()["kelly"]
    frac = kcfg["fraction"] if fraction is None else fraction
    cap = kcfg["per_bet_cap"] if max_stake is None else max_stake
    return min(kelly_fraction_push(p_win, p_loss, american_price) * frac, cap)


def apply_slate_caps(discrepancies: Sequence, *, per_bet: float | None = None,
                     per_game: float | None = None, per_slate: float | None = None) -> None:
    """Apply per-bet (1%), per-game correlated (1.5%), and per-slate (5%) caps in place."""
    kcfg = load_quant_defaults()["kelly"]
    bet_cap = kcfg["per_bet_cap"] if per_bet is None else per_bet
    game_cap = kcfg["per_game_correlated_cap"] if per_game is None else per_game
    slate_cap = kcfg["per_slate_cap"] if per_slate is None else per_slate

    by_game: dict[tuple[str, str], list] = {}
    for d in discrepancies:
        if getattr(d, "tier", "") in ("suspect", "watch", "none"):
            d.stake_fraction = 0.0
            continue
        d.stake_fraction = min(max(0.0, float(d.stake_fraction)), bet_cap)
        by_game.setdefault((d.sport, d.event_id), []).append(d)

    for items in by_game.values():
        g_sum = sum(d.stake_fraction for d in items)
        if g_sum > game_cap and g_sum > 0:
            scale = game_cap / g_sum
            for d in items:
                d.stake_fraction = round(d.stake_fraction * scale, 4)

    active = [d for d in discrepancies if getattr(d, "tier", "") not in ("suspect", "watch", "none") and d.stake_fraction > 0]
    s_sum = sum(d.stake_fraction for d in active)
    if s_sum > slate_cap and s_sum > 0:
        scale = slate_cap / s_sum
        for d in active:
            d.stake_fraction = round(d.stake_fraction * scale, 4)


def uncertainty_stake_fraction(
    p_win: float,
    p_push: float,
    p_loss: float,
    american_price: float,
    var_p: float,
    *,
    c: float = 1.0,
    h_agree: float = 1.0,
    fraction: float | None = None,
    max_stake: float | None = None,
    suspect: bool = False,
):
    """Uncertainty-adjusted push-aware fractional Kelly (V2.3).

    Returns models.simulator.KellyResult with full_kelly, shrink_factor,
    shrunk_kelly, after_agreement, after_fraction, stake, edge, capped_by.
    """
    from models.simulator import uncertainty_kelly

    kcfg = load_quant_defaults()["kelly"]
    kappa = kcfg["fraction"] if fraction is None else fraction
    cap = kcfg["per_bet_cap"] if max_stake is None else max_stake
    dec = american_to_decimal(american_price)
    return uncertainty_kelly(
        p_win=p_win, p_push=p_push, p_loss=p_loss, decimal_odds=dec,
        var_p=max(0.0, float(var_p)), c=c, h_agree=h_agree,
        kappa=kappa, cap_bet=cap, suspect=suspect,
    )
