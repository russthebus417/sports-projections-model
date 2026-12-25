"""V2.2 Independent Multi-Model Ensemble & Stacking Optimizer.

Implements v2_quant_spec.md Section 2:
  - Duchi et al. (2008) exact projection onto the probability simplex
  - Projected gradient descent with backtracking line search for:
      * Probability-space pooling: p = sum_m w_m p_m
      * Logit-space pooling with temperature: p = expit((sum_m w_m logit(p_m)) / T)
    with L2 shrinkage toward equal weights (lambda * sum (w_m - 1/K)^2)
  - Pairwise error correlation independence check (flag if corr > 0.95)
  - Inter-model agreement / disagreement metrics:
      * Epistemic variance V_epi = sum_m w_m (p_m - p_bar)^2
      * Pairwise logit spread S_logit
      * Generalized Bernoulli Jensen-Shannon divergence JSD
      * Agreement score A = clip(1 - sqrt(V_epi) / s_ref, 0, 1)
      * Tier demotion (A < 0.50 -> -1 tier; A < 0.25 -> -2 tiers)
      * Sizing haircut h_agree = 1 / (1 + V_epi / 0.0025)
  - Strict separation between Market-Independent Ensemble (A + B) and
    Market-Informed Model D (logit-anchored to prediction-time consensus).
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Sequence

import numpy as np

import config

PROB_EPS = 1e-6
DEFAULT_V0 = 0.0025
DEFAULT_S_REF = 0.06  # starting prior until calibrated on validation split
WEIGHTS_PATH = config.DATA_DIR / "ensemble_weights.json"


def _clip_arr(p: np.ndarray) -> np.ndarray:
    return np.clip(np.asarray(p, dtype=float), PROB_EPS, 1.0 - PROB_EPS)


def _logit_arr(p: np.ndarray) -> np.ndarray:
    pc = _clip_arr(p)
    return np.log(pc / (1.0 - pc))


def _expit_arr(z: np.ndarray) -> np.ndarray:
    zc = np.clip(np.asarray(z, dtype=float), -30.0, 30.0)
    return 1.0 / (1.0 + np.exp(-zc))


def _binary_entropy(p: np.ndarray) -> np.ndarray:
    pc = _clip_arr(p)
    return -(pc * np.log(pc) + (1.0 - pc) * np.log(1.0 - pc))


def project_simplex(v: Sequence[float] | np.ndarray) -> np.ndarray:
    """Exact Euclidean projection onto the simplex {w >= 0, sum(w) = 1} (Duchi et al., 2008)."""
    v_arr = np.asarray(v, dtype=float)
    n = len(v_arr)
    if n == 0:
        return v_arr
    u = np.sort(v_arr)[::-1]
    cssv = np.cumsum(u) - 1.0
    ind = np.arange(1, n + 1, dtype=float)
    cond = u - cssv / ind > 0
    if not np.any(cond):
        return np.full(n, 1.0 / n)
    rho = int(np.nonzero(cond)[0][-1])
    theta = cssv[rho] / float(rho + 1)
    return np.maximum(v_arr - theta, 0.0)


def fit_stacking_weights(
    P_oof: np.ndarray | Sequence[Sequence[float]],
    y: np.ndarray | Sequence[float],
    *,
    mode: str = "logit",
    lam: float = 0.01,
    fit_temperature: bool = True,
    max_iter: int = 5000,
    tol: float = 1e-10,
) -> dict[str, Any]:
    """Fit simplex ensemble weights (and temperature T for logit mode) via projected gradient descent.

    Args:
        P_oof: shape (N, K) matrix of strictly out-of-sample member probabilities.
        y: shape (N,) binary outcomes {0, 1}.
        mode: "logit" or "prob".
        lam: L2 shrinkage penalty toward equal weights (1/K).
        fit_temperature: whether to optimize temperature T = exp(tau) in logit mode.
    """
    P = _clip_arr(np.asarray(P_oof, dtype=float))
    y_arr = np.asarray(y, dtype=float)
    if P.ndim != 2 or len(P) != len(y_arr) or len(P) == 0:
        raise ValueError("P_oof must be (N, K) matching y length N > 0")
    N, K = P.shape
    w = np.full(K, 1.0 / K, dtype=float)
    tau = 0.0
    tau_min, tau_max = math.log(0.25), math.log(4.0)
    Z = _logit_arr(P)

    def _loss(w_cur: np.ndarray, tau_cur: float) -> float:
        if mode == "prob":
            p = _clip_arr(P @ w_cur)
        else:
            T = math.exp(tau_cur)
            p = _clip_arr(_expit_arr((Z @ w_cur) / T))
        ll = -float(np.mean(y_arr * np.log(p) + (1.0 - y_arr) * np.log(1.0 - p)))
        reg = lam * float(np.sum((w_cur - 1.0 / K) ** 2))
        return ll + reg

    cur_loss = _loss(w, tau)
    iters = 0
    for it in range(1, max_iter + 1):
        iters = it
        if mode == "prob":
            p = _clip_arr(P @ w)
            e = p - y_arr
            grad_w = (P.T @ (e / (p * (1.0 - p)))) / N + 2.0 * lam * (w - 1.0 / K)
            grad_tau = 0.0
        else:
            T = math.exp(tau)
            z = Z @ w
            p = _clip_arr(_expit_arr(z / T))
            e = p - y_arr
            grad_w = (Z.T @ (e / T)) / N + 2.0 * lam * (w - 1.0 / K)
            grad_tau = float(np.mean(e * (-z / T))) if fit_temperature else 0.0

        # Backtracking line search
        eta = 1.0
        improved = False
        while eta >= 1e-8:
            w_new = project_simplex(w - eta * grad_w)
            tau_new = float(np.clip(tau - eta * grad_tau, tau_min, tau_max)) if (mode == "logit" and fit_temperature) else tau
            new_loss = _loss(w_new, tau_new)
            if new_loss <= cur_loss - 1e-14:
                diff = cur_loss - new_loss
                w, tau, cur_loss = w_new, tau_new, new_loss
                improved = True
                if diff < tol:
                    break
                break
            eta *= 0.5
        if not improved or (improved and diff < tol):
            break

    T_final = math.exp(tau) if mode == "logit" else 1.0
    # Compute calibration reference s_ref (90th percentile of sqrt(V_epi) on training data)
    p_bar = P @ w
    v_epi_arr = np.sum(w[None, :] * (P - p_bar[:, None]) ** 2, axis=1)
    s_ref = float(np.percentile(np.sqrt(np.maximum(v_epi_arr, 0.0)), 90))
    s_ref = max(s_ref, 0.015)

    return {
        "mode": mode,
        "weights": [round(float(x), 6) for x in w],
        "temperature": round(float(T_final), 6),
        "train_loss": round(float(cur_loss), 6),
        "s_ref": round(s_ref, 6),
        "n_train": int(N),
        "iters": iters,
    }


def pairwise_error_correlation(
    P_val: np.ndarray | Sequence[Sequence[float]],
    y: np.ndarray | Sequence[float],
) -> dict[str, Any]:
    """Check member independence: report pairwise corr(p_m - y, p_l - y) and flag if > 0.95."""
    P = np.asarray(P_val, dtype=float)
    y_arr = np.asarray(y, dtype=float)
    errs = P - y_arr[:, None]
    K = P.shape[1]
    corr_mat = np.corrcoef(errs.T) if K > 1 else np.array([[1.0]])
    max_off = 0.0
    pairs: list[dict[str, Any]] = []
    for i in range(K):
        for j in range(i + 1, K):
            c = float(corr_mat[i, j]) if not math.isnan(float(corr_mat[i, j])) else 0.0
            max_off = max(max_off, c)
            pairs.append({"i": i, "j": j, "corr": round(c, 4), "near_duplicate": c > 0.95})
    return {"max_off_diag_corr": round(max_off, 4), "independent": max_off <= 0.95, "pairs": pairs}


def combine_ensemble(
    member_probs: Sequence[float],
    weights: Sequence[float],
    *,
    mode: str = "logit",
    temperature: float = 1.0,
    s_ref: float = DEFAULT_S_REF,
    v0: float = DEFAULT_V0,
) -> dict[str, Any]:
    """Combine market-independent sub-model probabilities and compute disagreement diagnostics."""
    p = _clip_arr(np.asarray(member_probs, dtype=float))
    w = np.asarray(weights, dtype=float)
    w_sum = float(np.sum(w))
    if w_sum <= 0:
        w = np.full(len(p), 1.0 / len(p))
    else:
        w = w / w_sum

    if mode == "prob":
        p_ens = float(_clip_arr(np.array([float(np.dot(w, p))]))[0])
    else:
        z = float(np.dot(w, _logit_arr(p)))
        T = max(0.25, min(4.0, float(temperature)))
        p_ens = float(_clip_arr(_expit_arr(np.array([z / T])))[0])

    # Agreement / disagreement metrics (v2_quant_spec.md Section 2.6)
    p_bar = float(np.dot(w, p))
    v_epi = float(np.sum(w * (p - p_bar) ** 2))
    sd_epi = math.sqrt(max(v_epi, 0.0))

    logits = _logit_arr(p)
    s_logit = float(np.max(logits) - np.min(logits))
    l_bar = float(np.dot(w, logits))
    logit_sd = math.sqrt(max(float(np.sum(w * (logits - l_bar) ** 2)), 0.0))

    # Generalized Bernoulli JSD = H(sum w_m p_m) - sum w_m H(p_m)
    jsd = max(0.0, float(_binary_entropy(np.array([p_bar]))[0] - np.dot(w, _binary_entropy(p))))

    s_ref_safe = max(float(s_ref), 1e-4)
    agreement_score = max(0.0, min(1.0, 1.0 - sd_epi / s_ref_safe))

    if agreement_score < 0.25:
        tier_demotion = 2
        disagreement_flag = True
    elif agreement_score < 0.50:
        tier_demotion = 1
        disagreement_flag = False
    else:
        tier_demotion = 0
        disagreement_flag = False

    sizing_haircut = 1.0 / (1.0 + v_epi / max(v0, 1e-9))

    return {
        "p_ens": round(p_ens, 6),
        "p_bar": round(p_bar, 6),
        "v_epi": round(v_epi, 6),
        "sd_epi": round(sd_epi, 6),
        "s_logit": round(s_logit, 4),
        "logit_sd": round(logit_sd, 4),
        "jsd": round(jsd, 6),
        "agreement_score": round(agreement_score, 4),
        "tier_demotion": tier_demotion,
        "disagreement_flag": disagreement_flag,
        "sizing_haircut": round(sizing_haircut, 4),
        "member_probs": [round(float(x), 4) for x in p],
        "weights": [round(float(x), 4) for x in w],
        "mode": mode,
        "temperature": round(float(temperature), 4),
    }


def save_ensemble_weights(weights_by_sport: dict[str, Any], path: Path = WEIGHTS_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(weights_by_sport, indent=2), encoding="utf-8")


def load_ensemble_weights(path: Path = WEIGHTS_PATH) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
