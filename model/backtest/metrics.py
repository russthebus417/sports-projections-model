"""V2.1 Historical Validation Metrics Suite (pure Python + NumPy).

Implements every metric specified in v2_quant_spec.md §§1.2–1.8:
  - Settlement & per-bet profit (win/push/loss)
  - CLV (probability-space, market-to-market, push-aware EV-space)
  - Proper scoring rules (Brier, BSS, Log-Loss, LLS) + scoring MAE/RMSE/bias & coverage
  - Calibration: 10-bin equal-width ECE, MCE, decile ECE, Wilson 95% CIs, IRLS slope/intercept
  - ROI, yield, bucket breakdowns with min-sample flags
  - Equity curve, max drawdown (% or units), drawdown duration (bets & days), Sharpe, Sortino
  - Paired cluster-by-date bootstrap (95% CI, null-centered p-values) + Holm correction
"""
from __future__ import annotations

import math
from datetime import date, datetime
from typing import Any, Callable, Sequence

import numpy as np

PROB_EPS = 1e-6


def _clip(p: np.ndarray) -> np.ndarray:
    return np.clip(np.asarray(p, dtype=float), PROB_EPS, 1.0 - PROB_EPS)


def american_to_decimal(odds: float) -> float:
    if odds == 0:
        raise ValueError("American odds cannot be 0")
    if odds > 0:
        return 1.0 + odds / 100.0
    return 1.0 + 100.0 / abs(odds)


def settle_bet_profit(outcome: str, decimal_odds: float) -> float:
    """Flat-stake profit per 1 unit risked: b if win, 0 if push, -1 if loss."""
    o = outcome.strip().lower()
    if o == "win":
        return float(decimal_odds) - 1.0
    if o == "push":
        return 0.0
    if o == "loss":
        return -1.0
    raise ValueError(f"Unknown outcome: {outcome}")


def compute_clv(
    bet_dec_odds: float,
    p_close_cond: float,
    *,
    p_bet_novig_cond: float | None = None,
    p_close_push: float = 0.0,
) -> dict[str, float | None]:
    """Probability-space and push-aware EV-space CLV (v2_quant_spec.md §1.3)."""
    d = float(bet_dec_odds)
    b = d - 1.0
    pc = float(np.clip(p_close_cond, PROB_EPS, 1.0 - PROB_EPS))
    pp = float(np.clip(p_close_push, 0.0, 0.99))
    p_close_win = (1.0 - pp) * pc
    p_close_loss = (1.0 - pp) * (1.0 - pc)
    clv_prob = pc - (1.0 / d)
    clv_m2m = (pc - float(p_bet_novig_cond)) if p_bet_novig_cond is not None else None
    clv_ev = p_close_win * b - p_close_loss
    return {
        "clv_prob": clv_prob,
        "clv_market_to_market": clv_m2m,
        "clv_ev": clv_ev,
    }


def brier_score(probs: Sequence[float], ys: Sequence[float]) -> float:
    if len(ys) == 0:
        return float("nan")
    p = np.asarray(probs, dtype=float)
    y = np.asarray(ys, dtype=float)
    return float(np.mean((p - y) ** 2))


def brier_skill_score(bs_model: float, bs_ref: float) -> float:
    if not math.isfinite(bs_model) or not math.isfinite(bs_ref) or bs_ref <= 0.0:
        return float("nan")
    return float(1.0 - bs_model / bs_ref)


def log_loss(probs: Sequence[float], ys: Sequence[float]) -> float:
    if len(ys) == 0:
        return float("nan")
    p = _clip(np.asarray(probs, dtype=float))
    y = np.asarray(ys, dtype=float)
    return float(-np.mean(y * np.log(p) + (1.0 - y) * np.log(1.0 - p)))


def log_loss_skill(ll_model: float, ll_ref: float) -> float:
    if not math.isfinite(ll_model) or not math.isfinite(ll_ref) or ll_ref <= 0.0:
        return float("nan")
    return float(1.0 - ll_model / ll_ref)


def _wilson_ci(acc: float, n: int, z: float = 1.96) -> tuple[float, float]:
    if n <= 0:
        return (0.0, 1.0)
    z2 = z * z
    denom = 1.0 + z2 / n
    center = (acc + z2 / (2.0 * n)) / denom
    half = z * math.sqrt(max(acc * (1.0 - acc) / n + z2 / (4.0 * n * n), 0.0)) / denom
    return (max(0.0, center - half), min(1.0, center + half))


def _fit_calibration_irls(probs: np.ndarray, ys: np.ndarray, max_iter: int = 30) -> tuple[float, float]:
    """Fit y ~ Bernoulli(expit(a + c * logit(p))) via Newton-Raphson IRLS."""
    if len(ys) < 5 or np.all(ys == ys[0]):
        return (float("nan"), float("nan"))
    p = _clip(probs)
    x = np.log(p / (1.0 - p))
    X = np.column_stack([np.ones_like(x), x])
    beta = np.array([0.0, 1.0], dtype=float)
    for _ in range(max_iter):
        eta = np.clip(X @ beta, -30.0, 30.0)
        mu = 1.0 / (1.0 + np.exp(-eta))
        w = np.clip(mu * (1.0 - mu), 1e-9, None)
        grad = X.T @ (ys - mu)
        hess = (X.T * w) @ X + 1e-8 * np.eye(2)
        step = np.linalg.solve(hess, grad)
        beta = beta + step
        if float(np.max(np.abs(step))) < 1e-8:
            break
    return (float(beta[0]), float(beta[1]))


def ece_and_reliability(
    probs: Sequence[float],
    ys: Sequence[float],
    *,
    n_bins: int = 10,
    n_min: int = 30,
) -> dict[str, Any]:
    """10-bin equal-width ECE, MCE, decile ECE, Wilson CIs, and IRLS slope/intercept."""
    n = len(ys)
    if n == 0:
        return {
            "n": 0, "ece": float("nan"), "mce": float("nan"), "decile_ece": float("nan"),
            "cal_intercept": float("nan"), "cal_slope": float("nan"), "bins": [],
        }
    p = np.asarray(probs, dtype=float)
    y = np.asarray(ys, dtype=float)

    bins_out: list[dict[str, Any]] = []
    ece = 0.0
    mce = 0.0
    for k in range(n_bins):
        lo = k / n_bins
        hi = (k + 1) / n_bins
        if k == 0:
            mask = (p >= lo) & (p <= hi)
        else:
            mask = (p > lo) & (p <= hi)
        nk = int(np.sum(mask))
        if nk == 0:
            bins_out.append({
                "bin": f"{lo:.1f}-{hi:.1f}", "n": 0, "conf": None, "acc": None,
                "gap": None, "wilson_lo": None, "wilson_hi": None,
            })
            continue
        conf = float(np.mean(p[mask]))
        acc = float(np.mean(y[mask]))
        gap = acc - conf
        ece += (nk / n) * abs(gap)
        if nk >= n_min:
            mce = max(mce, abs(gap))
        w_lo, w_hi = _wilson_ci(acc, nk)
        bins_out.append({
            "bin": f"{lo:.1f}-{hi:.1f}",
            "n": nk,
            "conf": round(conf, 4),
            "acc": round(acc, 4),
            "gap": round(gap, 4),
            "wilson_lo": round(w_lo, 4),
            "wilson_hi": round(w_hi, 4),
        })

    # Secondary equal-count (decile) ECE
    order = np.argsort(p)
    splits = np.array_split(order, min(n_bins, n))
    decile_ece = 0.0
    for idx in splits:
        if len(idx) == 0:
            continue
        decile_ece += (len(idx) / n) * abs(float(np.mean(y[idx])) - float(np.mean(p[idx])))

    cal_a, cal_c = _fit_calibration_irls(p, y)
    return {
        "n": n,
        "ece": round(ece, 4),
        "mce": round(mce, 4),
        "decile_ece": round(decile_ece, 4),
        "cal_intercept": round(cal_a, 4) if math.isfinite(cal_a) else None,
        "cal_slope": round(cal_c, 4) if math.isfinite(cal_c) else None,
        "bins": bins_out,
    }


def scoring_errors(
    proj_margins: Sequence[float],
    actual_margins: Sequence[float],
    proj_totals: Sequence[float],
    actual_totals: Sequence[float],
    *,
    margin_sds: Sequence[float] | None = None,
    total_sds: Sequence[float] | None = None,
) -> dict[str, Any]:
    """MAE, RMSE, bias (projected - actual), and central 50%/80%/95% interval coverage."""
    pm = np.asarray(proj_margins, dtype=float)
    am = np.asarray(actual_margins, dtype=float)
    pt = np.asarray(proj_totals, dtype=float)
    at = np.asarray(actual_totals, dtype=float)

    out: dict[str, Any] = {}
    if len(pm) > 0:
        err_m = pm - am
        out["margin_mae"] = round(float(np.mean(np.abs(err_m))), 3)
        out["margin_rmse"] = round(float(np.sqrt(np.mean(err_m ** 2))), 3)
        out["margin_bias"] = round(float(np.mean(err_m)), 3)
        if margin_sds is not None and len(margin_sds) == len(pm):
            sd = np.maximum(np.asarray(margin_sds, dtype=float), 1e-6)
            z = np.abs(err_m) / sd
            out["margin_cov_50"] = round(float(np.mean(z <= 0.67449)), 4)
            out["margin_cov_80"] = round(float(np.mean(z <= 1.28155)), 4)
            out["margin_cov_95"] = round(float(np.mean(z <= 1.95996)), 4)
    if len(pt) > 0:
        err_t = pt - at
        out["total_mae"] = round(float(np.mean(np.abs(err_t))), 3)
        out["total_rmse"] = round(float(np.sqrt(np.mean(err_t ** 2))), 3)
        out["total_bias"] = round(float(np.mean(err_t)), 3)
        if total_sds is not None and len(total_sds) == len(pt):
            sd = np.maximum(np.asarray(total_sds, dtype=float), 1e-6)
            z = np.abs(err_t) / sd
            out["total_cov_50"] = round(float(np.mean(z <= 0.67449)), 4)
            out["total_cov_80"] = round(float(np.mean(z <= 1.28155)), 4)
            out["total_cov_95"] = round(float(np.mean(z <= 1.95996)), 4)
    return out


def _parse_date(d: Any) -> date | None:
    if isinstance(d, datetime):
        return d.date()
    if isinstance(d, date):
        return d
    if isinstance(d, str) and len(d) >= 10:
        try:
            return date.fromisoformat(d[:10])
        except ValueError:
            return None
    return None


def equity_and_drawdown(
    returns: Sequence[float],
    *,
    dates: Sequence[Any] | None = None,
    stakes: Sequence[float] | None = None,
    start_bankroll: float = 1.0,
    flat_units: bool = False,
) -> dict[str, Any]:
    """Compute equity curve, max drawdown (% or units), duration, Sharpe & Sortino."""
    n = len(returns)
    if n == 0:
        return {
            "n_bets": 0, "final_equity": start_bankroll, "total_return": 0.0,
            "yield": 0.0, "max_drawdown": 0.0, "max_dd_units": flat_units,
            "max_dd_duration_bets": 0, "max_dd_duration_days": 0, "recovered": True,
            "sharpe_per_bet": 0.0, "sortino_per_bet": 0.0,
        }
    r = np.asarray(returns, dtype=float)
    st = np.ones(n, dtype=float) if stakes is None else np.asarray(stakes, dtype=float)

    eq = np.empty(n + 1, dtype=float)
    eq[0] = 0.0 if flat_units else float(start_bankroll)
    for j in range(n):
        eq[j + 1] = eq[j] + st[j] * r[j]

    peaks = np.maximum.accumulate(eq)
    if flat_units:
        dds = peaks - eq
    else:
        dds = np.where(peaks > 0, (peaks - eq) / peaks, 0.0)
    max_dd = float(np.max(dds))

    # Longest underwater spell (bets & days)
    parsed_dates = [_parse_date(d) for d in dates] if dates is not None else [None] * n
    cur_len = 0
    max_len = 0
    cur_start_idx: int | None = None
    max_days = 0
    longest_recovered = True
    for j in range(1, n + 1):
        if eq[j] < peaks[j] - 1e-12:
            if cur_len == 0:
                cur_start_idx = j - 1
            cur_len += 1
            if cur_len > max_len:
                max_len = cur_len
                longest_recovered = False
            if cur_start_idx is not None:
                d0 = parsed_dates[min(cur_start_idx, n - 1)]
                d1 = parsed_dates[j - 1]
                if d0 and d1:
                    max_days = max(max_days, (d1 - d0).days)
        else:
            if cur_len == max_len and max_len > 0:
                longest_recovered = True
            cur_len = 0
            cur_start_idx = None

    total_staked = float(np.sum(st))
    total_pnl = float(np.sum(st * r))
    yld = total_pnl / total_staked if total_staked > 0 else 0.0
    total_ret = total_pnl if flat_units else (eq[-1] / start_bankroll - 1.0)

    mean_r = float(np.mean(r))
    sd_r = float(np.std(r, ddof=1)) if n > 1 else 0.0
    sharpe = (mean_r / sd_r) if sd_r > 1e-12 else 0.0
    downside = np.minimum(r, 0.0)
    dd_dev = float(np.sqrt(np.mean(downside ** 2)))
    sortino = (mean_r / dd_dev) if dd_dev > 1e-12 else 0.0

    return {
        "n_bets": n,
        "final_equity": round(float(eq[-1]), 4),
        "total_return": round(float(total_ret), 4),
        "total_staked": round(total_staked, 4),
        "yield": round(yld, 4),
        "max_drawdown": round(max_dd, 4),
        "max_dd_units": flat_units,
        "max_dd_duration_bets": max_len,
        "max_dd_duration_days": max_days,
        "recovered": longest_recovered if max_len > 0 else True,
        "sharpe_per_bet": round(sharpe, 4),
        "sortino_per_bet": round(sortino, 4),
    }


def paired_cluster_bootstrap(
    diffs: Sequence[float],
    cluster_ids: Sequence[Any],
    *,
    n_boot: int = 10000,
    seed: int = 42,
    alpha: float = 0.05,
    alternative: str = "two-sided",
) -> dict[str, Any]:
    """Paired cluster-by-date bootstrap (v2_quant_spec.md §1.8).

    alternative:
      - 'two-sided': H1: theta != 0
      - 'greater':   H1: theta > 0 (for CLV, ROI)
      - 'less':      H1: theta < 0 (for Delta LL, Delta Brier where negative favors model)
    """
    n = len(diffs)
    if n == 0:
        return {
            "theta_hat": float("nan"), "ci_low": float("nan"), "ci_high": float("nan"),
            "p_value": float("nan"), "n_obs": 0, "n_clusters": 0, "n_boot": n_boot,
            "seed": seed, "alternative": alternative,
        }
    d = np.asarray(diffs, dtype=float)
    # Aggregate sums & counts per cluster
    sums_map: dict[Any, float] = {}
    cnts_map: dict[Any, int] = {}
    for val, cid in zip(d, cluster_ids):
        sums_map[cid] = sums_map.get(cid, 0.0) + float(val)
        cnts_map[cid] = cnts_map.get(cid, 0) + 1

    c_keys = list(sums_map.keys())
    C = len(c_keys)
    c_sums = np.array([sums_map[k] for k in c_keys], dtype=float)
    c_cnts = np.array([cnts_map[k] for k in c_keys], dtype=float)

    theta_hat = float(np.sum(c_sums) / np.sum(c_cnts))
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, C, size=(n_boot, C))
    boot_sums = np.sum(c_sums[idx], axis=1)
    boot_cnts = np.sum(c_cnts[idx], axis=1)
    theta_star = boot_sums / np.maximum(boot_cnts, 1.0)

    ci_lo = float(np.quantile(theta_star, alpha / 2.0))
    ci_hi = float(np.quantile(theta_star, 1.0 - alpha / 2.0))

    centered = theta_star - theta_hat
    if alternative == "two-sided":
        extreme = int(np.sum(np.abs(centered) >= abs(theta_hat)))
    elif alternative == "greater":
        extreme = int(np.sum(centered >= theta_hat))
    elif alternative == "less":
        extreme = int(np.sum(centered <= theta_hat))
    else:
        raise ValueError(f"Unknown alternative: {alternative}")
    p_val = (1.0 + extreme) / (n_boot + 1.0)

    return {
        "theta_hat": round(theta_hat, 5),
        "ci_low": round(ci_lo, 5),
        "ci_high": round(ci_hi, 5),
        "p_value": round(float(p_val), 5),
        "n_obs": n,
        "n_clusters": C,
        "n_boot": n_boot,
        "seed": seed,
        "alternative": alternative,
    }


def holm_correction(p_values: Sequence[float]) -> list[float]:
    """Holm-Bonferroni step-down adjusted p-values."""
    m = len(p_values)
    if m == 0:
        return []
    indexed = sorted(enumerate(p_values), key=lambda x: x[1])
    adj = [0.0] * m
    running_max = 0.0
    for rank, (orig_idx, pv) in enumerate(indexed):
        val = min(1.0, pv * (m - rank))
        running_max = max(running_max, val)
        adj[orig_idx] = round(running_max, 5)
    return adj


def roi_by_buckets(
    bets: Sequence[dict[str, Any]],
    bucket_fn: Callable[[dict[str, Any]], str],
    *,
    min_sample: int = 100,
    n_boot: int = 2000,
    seed: int = 42,
) -> dict[str, dict[str, Any]]:
    """Group bets by bucket_fn and report N, W-L-P, ROI, yield, cluster-bootstrap CI, and sample flag."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for b in bets:
        k = bucket_fn(b)
        groups.setdefault(k, []).append(b)

    out: dict[str, dict[str, Any]] = {}
    for k, rows in sorted(groups.items()):
        n = len(rows)
        wins = sum(1 for x in rows if x["outcome"] == "win")
        losses = sum(1 for x in rows if x["outcome"] == "loss")
        pushes = sum(1 for x in rows if x["outcome"] == "push")
        rets = [float(x["profit"]) for x in rows]
        clusters = [x.get("date", i) for i, x in enumerate(rows)]
        roi_all = sum(rets) / max(n, 1)
        settled = wins + losses
        roi_settled = sum(rets) / max(settled, 1) if settled > 0 else 0.0
        boot = paired_cluster_bootstrap(rets, clusters, n_boot=n_boot, seed=seed, alternative="greater")
        out[k] = {
            "n": n,
            "record": f"{wins}-{losses}-{pushes}",
            "hit_rate": round(wins / max(settled, 1), 4) if settled > 0 else None,
            "roi_all": round(roi_all, 4),
            "roi_settled": round(roi_settled, 4),
            "ci_95": [boot["ci_low"], boot["ci_high"]],
            "p_value_gt_0": boot["p_value"],
            "sufficient_sample": n >= min_sample,
            "sample_note": "ok" if n >= min_sample else f"insufficient sample (<{min_sample})",
        }
    return out
