"""Odds conversion, vig removal (Power, Multiplicative, Shin), and logit consensus."""
from __future__ import annotations

import math

from models.distributions import clip_prob, expit, load_quant_defaults, logit


def american_to_decimal(a: float) -> float:
    a = float(a)
    if a == 0:
        raise ValueError("American odds cannot be 0")
    return 1 + (a / 100 if a > 0 else 100 / abs(a))


def decimal_to_american(d: float) -> float:
    if d <= 1:
        raise ValueError("Decimal odds must be > 1")
    return (d - 1) * 100 if d >= 2 else -100 / (d - 1)


def american_to_prob(a: float) -> float:
    """Implied probability including vig."""
    return 1 / american_to_decimal(a)


def prob_to_american(p: float) -> float:
    if not 0 < p < 1:
        raise ValueError("Probability must be in (0, 1)")
    return decimal_to_american(1 / p)


def devig_multiplicative(probs: list[float]) -> list[float]:
    s = sum(probs)
    return [p / s for p in probs]


def devig_additive(probs: list[float]) -> list[float]:
    excess = (sum(probs) - 1) / len(probs)
    out = [max(p - excess, 1e-9) for p in probs]
    return devig_multiplicative(out)


def devig_power(probs: list[float], tol: float = 1e-12) -> list[float]:
    """Power method: find k such that sum(p_i ** k) = 1. Handles favourite-longshot bias cleanly."""
    if len(probs) < 2 or any(p <= 0 or p >= 1 for p in probs):
        return devig_multiplicative(probs)
    lo, hi = 0.01, 100.0
    for _ in range(250):
        k = (lo + hi) / 2
        s = sum(p ** k for p in probs)
        if abs(s - 1) < tol:
            break
        if s > 1:
            lo = k
        else:
            hi = k
    out = [p ** ((lo + hi) / 2) for p in probs]
    return devig_multiplicative(out)


def devig_shin(probs: list[float], tol: float = 1e-12) -> list[float]:
    """Shin (1993) vig removal, solving for insider-trading parameter z."""
    s = sum(probs)
    if s <= 1:
        return devig_multiplicative(probs)
    lo, hi = 0.0, 0.4
    for _ in range(250):
        z = (lo + hi) / 2
        adj = [(math.sqrt(z * z + 4 * (1 - z) * p * p / s) - z) / (2 * (1 - z)) for p in probs]
        if abs(sum(adj) - 1) < tol:
            break
        if sum(adj) > 1:
            lo = z
        else:
            hi = z
    z = (lo + hi) / 2
    adj = [(math.sqrt(z * z + 4 * (1 - z) * p * p / s) - z) / (2 * (1 - z)) for p in probs]
    return devig_multiplicative(adj)


def devig_two_way(american_a: float, american_b: float, method: str = "power") -> tuple[float, float]:
    probs = [american_to_prob(american_a), american_to_prob(american_b)]
    fn = {"multiplicative": devig_multiplicative, "additive": devig_additive,
          "power": devig_power, "shin": devig_shin}[method]
    a, b = fn(probs)
    return a, b


def devig_with_crosscheck(american_a: float, american_b: float) -> dict:
    """Devig with Power (primary) and cross-check against Shin.

    Flags method_sensitive=True if |p_power - p_shin| > 1.0 pp (quant_defaults.json).
    """
    cfg = load_quant_defaults()["devig"]
    probs = [american_to_prob(american_a), american_to_prob(american_b)]
    pa, pb = devig_power(probs)
    sa, sb = devig_shin(probs)
    gap = abs(pa - sa)
    return {
        "p_a": clip_prob(pa),
        "p_b": clip_prob(pb),
        "shin_a": clip_prob(sa),
        "shin_gap": gap,
        "method_sensitive": gap > cfg["method_sensitive_threshold"],
        "overround": sum(probs) - 1.0,
    }


def book_tier(book_name: str) -> str:
    b = (book_name or "").lower()
    if any(k in b for k in ("pinnacle", "circa", "bookmaker", "betcris")):
        return "sharp"
    if any(k in b for k in ("fanduel", "draftkings", "betonline", "heritage")):
        return "market_maker"
    return "retail"


def logit_consensus(
    quotes: list[dict],
    within_2h_of_start: bool = False,
) -> dict:
    """Aggregate devigged book probabilities in logit space (quant_spec Section 2.5).

    Each quote dict: {book: str, prob: float, age_minutes?: float}.
    Returns {prob, n_books, low_consensus_quality, dropped_outliers}.
    """
    cfg = load_quant_defaults()["consensus"]
    hl = cfg["staleness_half_life_minutes"]["within_2h_of_start" if within_2h_of_start else "pregame"]
    max_age = cfg["max_age_minutes"]["within_2h_of_start" if within_2h_of_start else "pregame"]
    sw = cfg["sharpness_weights"]

    valid = []
    for q in quotes:
        age = float(q.get("age_minutes", 0.0))
        if age > max_age:
            continue
        p = clip_prob(q["prob"])
        w = sw.get(book_tier(q.get("book", "")), 1.0) * (0.5 ** (age / hl))
        valid.append((q.get("book", ""), p, logit(p), w))

    if not valid:
        return {"prob": 0.5, "n_books": 0, "low_consensus_quality": True, "dropped_outliers": 0}

    dropped = 0
    if len(valid) >= 3:
        ls = sorted(x[2] for x in valid)
        med = ls[len(ls) // 2]
        filtered = [x for x in valid if abs(x[2] - med) <= cfg["outlier_logit_distance"]]
        dropped = len(valid) - len(filtered)
        if filtered:
            valid = filtered

    tot_w = sum(x[3] for x in valid)
    p_cons = expit(sum(x[2] * x[3] for x in valid) / tot_w)
    low_q = len(valid) < cfg["min_books"]
    return {
        "prob": clip_prob(p_cons),
        "n_books": len(valid),
        "low_consensus_quality": low_q,
        "dropped_outliers": dropped,
    }


def normal_cdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def spread_cover_prob(proj_margin_home: float, spread_home: float, margin_sd: float) -> float:
    """Continuous normal fallback (legacy compatibility; prefer models.distributions)."""
    return normal_cdf((proj_margin_home + spread_home) / margin_sd)


def total_over_prob(proj_total: float, market_total: float, total_sd: float) -> float:
    """Continuous normal fallback (legacy compatibility; prefer models.distributions)."""
    return normal_cdf((proj_total - market_total) / total_sd)
