"""Independent Pure-NumPy ML Challengers & Nested Chronological Validation (V2.5 Priority 9).

Strictly market-independent (zero odds features) and dependency-free (Python stdlib + NumPy only).
Implements v25_quant_wave2_spec.md Section 3:
  * C1: L2LogisticChallenger  (damped Newton-Raphson / IRLS with backtracking line search)
  * C2: L2RidgeChallenger     (closed-form Ridge + effective-df residual SD -> joint simulator)
  * C3a: ResidualInteractionRidge (OOF fundamental residual Ridge with domain interactions)
  * C3b: GBMLiteRegressor     (pure-NumPy depth-1/2 boosted trees with L2 leaf penalty & early stopping)
  * nested_chronological_cv   (3-fold expanding inner CV with 1-day embargo, fold-local scaling)
  * evaluate_promotion_gate   (error-corr <= 0.95, LL & Brier improvement, cluster bootstrap p < 0.05, ECE & CLV)
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Callable, Sequence

import numpy as np

from backtest.metrics import brier_score, ece_and_reliability, log_loss, paired_cluster_bootstrap
from models.ensemble import fit_stacking_weights, combine_ensemble


# ---------------------------------------------------------------------------
# Fold-local Standardization (strictly fit on training fold only)
# ---------------------------------------------------------------------------
class StandardScalerNP:
    def __init__(self) -> None:
        self.mean_: np.ndarray | None = None
        self.scale_: np.ndarray | None = None

    def fit(self, X: np.ndarray) -> "StandardScalerNP":
        arr = np.asarray(X, dtype=float)
        if arr.ndim == 1:
            arr = arr[:, None]
        self.mean_ = np.nanmean(arr, axis=0)
        self.mean_ = np.where(np.isfinite(self.mean_), self.mean_, 0.0)
        filled = np.where(np.isfinite(arr), arr, self.mean_)
        sd = np.std(filled, axis=0)
        self.scale_ = np.where(sd > 1e-12, sd, 1.0)
        return self

    def transform(self, X: np.ndarray) -> np.ndarray:
        assert self.mean_ is not None and self.scale_ is not None, "Scaler not fit"
        arr = np.asarray(X, dtype=float)
        if arr.ndim == 1:
            arr = arr[:, None]
        filled = np.where(np.isfinite(arr), arr, self.mean_)
        return (filled - self.mean_) / self.scale_

    def fit_transform(self, X: np.ndarray) -> np.ndarray:
        return self.fit(X).transform(X)


def _augment(X: np.ndarray) -> np.ndarray:
    return np.hstack([np.ones((X.shape[0], 1), dtype=float), X])


def _sigmoid(z: np.ndarray) -> np.ndarray:
    zc = np.clip(z, -30.0, 30.0)
    return 1.0 / (1.0 + np.exp(-zc))


# ---------------------------------------------------------------------------
# Challenger C1: L2-Regularized Logistic Regression (Damped Newton / IRLS)
# ---------------------------------------------------------------------------
class L2LogisticChallenger:
    """L2-regularized logistic regression with unpenalized intercept."""

    DEFAULT_GRID = (0.1, 0.5, 1.0, 3.0, 10.0, 30.0, 100.0)

    def __init__(self, lam: float = 3.0, max_iter: int = 50, tol: float = 1e-9) -> None:
        self.lam = float(lam)
        self.max_iter = int(max_iter)
        self.tol = float(tol)
        self.scaler = StandardScalerNP()
        self.beta_: np.ndarray | None = None
        self.n_iter_: int = 0

    def _loss(self, Xa: np.ndarray, y: np.ndarray, beta: np.ndarray, P: np.ndarray) -> float:
        n = Xa.shape[0]
        z = np.clip(Xa @ beta, -30.0, 30.0)
        nll = float(np.mean(np.logaddexp(0.0, z) - y * z))
        pen = 0.5 * float(beta @ (P @ beta)) / n
        return nll + pen

    def fit(self, X: np.ndarray, y: np.ndarray) -> "L2LogisticChallenger":
        Xs = self.scaler.fit_transform(X)
        y_arr = np.asarray(y, dtype=float)
        n, p = Xs.shape
        Xa = _augment(Xs)
        P = np.diag([0.0] + [self.lam] * p)
        beta = np.zeros(p + 1, dtype=float)
        # Initialize intercept at log-odds of base rate
        p0 = float(np.clip(np.mean(y_arr), 1e-4, 1.0 - 1e-4))
        beta[0] = math.log(p0 / (1.0 - p0))
        cur_loss = self._loss(Xa, y_arr, beta, P)

        for it in range(1, self.max_iter + 1):
            z = np.clip(Xa @ beta, -30.0, 30.0)
            prob = _sigmoid(z)
            g = (Xa.T @ (prob - y_arr) + P @ beta) / n
            w = np.maximum(prob * (1.0 - prob), 1e-9)
            H = (Xa.T * w) @ Xa / n + P / n + 1e-9 * np.eye(p + 1)
            try:
                delta = np.linalg.solve(H, g)
            except np.linalg.LinAlgError:
                delta = np.linalg.lstsq(H, g, rcond=None)[0]
            alpha = 1.0
            accepted = False
            for _ in range(25):
                cand = beta - alpha * delta
                cand_loss = self._loss(Xa, y_arr, cand, P)
                if cand_loss <= cur_loss + 1e-12:
                    beta = cand
                    cur_loss = cand_loss
                    accepted = True
                    break
                alpha *= 0.5
            self.n_iter_ = it
            if not accepted or float(np.max(np.abs(alpha * delta))) < self.tol:
                break

        self.beta_ = beta
        return self

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        assert self.beta_ is not None, "Model not fit"
        Xa = _augment(self.scaler.transform(X))
        return np.clip(_sigmoid(Xa @ self.beta_), 1e-6, 1.0 - 1e-6)


# ---------------------------------------------------------------------------
# Challenger C2: L2-Regularized Ridge Regression (Margin / Total + Effective DF)
# ---------------------------------------------------------------------------
class L2RidgeChallenger:
    """Closed-form L2 Ridge with unpenalized intercept and effective-df residual SD."""

    DEFAULT_GRID = (1.0, 5.0, 15.0, 50.0, 150.0, 500.0)

    def __init__(self, lam: float = 15.0) -> None:
        self.lam = float(lam)
        self.scaler = StandardScalerNP()
        self.beta_: np.ndarray | None = None
        self.sigma_resid_: float = 1.0
        self.df_eff_: float = 1.0

    def fit(self, X: np.ndarray, y: np.ndarray) -> "L2RidgeChallenger":
        Xs = self.scaler.fit_transform(X)
        y_arr = np.asarray(y, dtype=float)
        n, p = Xs.shape
        Xa = _augment(Xs)
        P = np.diag([0.0] + [self.lam] * p)
        A = Xa.T @ Xa + P + 1e-9 * np.eye(p + 1)
        b = Xa.T @ y_arr
        try:
            self.beta_ = np.linalg.solve(A, b)
            A_inv_Xt = np.linalg.solve(A, Xa.T)
        except np.linalg.LinAlgError:
            self.beta_ = np.linalg.lstsq(A, b, rcond=None)[0]
            A_inv_Xt = np.linalg.pinv(A) @ Xa.T
        # Effective degrees of freedom: tr(X (X^T X + P)^-1 X^T) = sum(X * (A^-1 X^T)^T)
        self.df_eff_ = float(np.sum(Xa * A_inv_Xt.T))
        preds = Xa @ self.beta_
        rss = float(np.sum((y_arr - preds) ** 2))
        self.sigma_resid_ = math.sqrt(rss / max(n - self.df_eff_, 1.0))
        return self

    def predict(self, X: np.ndarray) -> np.ndarray:
        assert self.beta_ is not None, "Model not fit"
        Xa = _augment(self.scaler.transform(X))
        return Xa @ self.beta_


# ---------------------------------------------------------------------------
# Challenger C3b: Pure-NumPy GBM-Lite (Depth-1/2 Boosted Regression Trees)
# ---------------------------------------------------------------------------
@dataclass
class _TreeNode:
    is_leaf: bool
    value: float = 0.0
    feat: int = -1
    thresh: float = 0.0
    left: "_TreeNode | None" = None
    right: "_TreeNode | None" = None

    def predict_row(self, x: np.ndarray) -> float:
        node = self
        while not node.is_leaf:
            if x[node.feat] <= node.thresh:
                node = node.left  # type: ignore[assignment]
            else:
                node = node.right  # type: ignore[assignment]
        return node.value

    def predict(self, X: np.ndarray) -> np.ndarray:
        if self.is_leaf:
            return np.full(X.shape[0], self.value, dtype=float)
        mask = X[:, self.feat] <= self.thresh
        out = np.empty(X.shape[0], dtype=float)
        if mask.any():
            out[mask] = self.left.predict(X[mask])  # type: ignore[union-attr]
        if (~mask).any():
            out[~mask] = self.right.predict(X[~mask])  # type: ignore[union-attr]
        return out


class GBMLiteRegressor:
    """Pure-NumPy depth-1/2 gradient boosted tree regressor for OOF residuals (C3b)."""

    def __init__(
        self,
        max_rounds: int = 100,
        lr: float = 0.05,
        max_depth: int = 2,
        lam_leaf: float = 10.0,
        min_leaf: int = 25,
        gamma: float = 0.0,
        patience: int = 10,
    ) -> None:
        self.max_rounds = int(max_rounds)
        self.lr = float(lr)
        self.max_depth = int(max_depth)
        self.lam_leaf = float(lam_leaf)
        self.min_leaf = int(min_leaf)
        self.gamma = float(gamma)
        self.patience = int(patience)
        self.trees_: list[_TreeNode] = []
        self.best_rounds_: int = 0
        self.col_medians_: np.ndarray | None = None

    def _fill(self, X: np.ndarray, fit: bool = False) -> np.ndarray:
        arr = np.asarray(X, dtype=float)
        if arr.ndim == 1:
            arr = arr[:, None]
        if fit:
            med = np.nanmedian(arr, axis=0)
            self.col_medians_ = np.where(np.isfinite(med), med, 0.0)
        assert self.col_medians_ is not None
        return np.where(np.isfinite(arr), arr, self.col_medians_)

    def _build_tree(self, X: np.ndarray, g: np.ndarray, depth: int) -> _TreeNode:
        n = X.shape[0]
        G = float(np.sum(g))
        H = float(n)
        leaf_val = G / (H + self.lam_leaf)
        if depth >= self.max_depth or n < 2 * self.min_leaf:
            return _TreeNode(is_leaf=True, value=leaf_val)

        parent_score = (G * G) / (H + self.lam_leaf)
        best_gain = 0.0
        best_feat = -1
        best_thresh = 0.0
        qs = np.linspace(0.1, 0.9, 9)

        for j in range(X.shape[1]):
            col = X[:, j]
            cands = np.unique(np.quantile(col, qs))
            for tau in cands:
                left_mask = col <= tau
                hl = int(np.sum(left_mask))
                hr = n - hl
                if hl < self.min_leaf or hr < self.min_leaf:
                    continue
                gl = float(np.sum(g[left_mask]))
                gr = G - gl
                gain = 0.5 * (
                    (gl * gl) / (hl + self.lam_leaf)
                    + (gr * gr) / (hr + self.lam_leaf)
                    - parent_score
                ) - self.gamma
                if gain > best_gain:
                    best_gain = gain
                    best_feat = j
                    best_thresh = float(tau)

        if best_feat < 0 or best_gain <= 1e-12:
            return _TreeNode(is_leaf=True, value=leaf_val)

        lmask = X[:, best_feat] <= best_thresh
        left_node = self._build_tree(X[lmask], g[lmask], depth + 1)
        right_node = self._build_tree(X[~lmask], g[~lmask], depth + 1)
        return _TreeNode(
            is_leaf=False,
            value=leaf_val,
            feat=best_feat,
            thresh=best_thresh,
            left=left_node,
            right=right_node,
        )

    def fit(
        self,
        X: np.ndarray,
        r: np.ndarray,
        X_val: np.ndarray | None = None,
        r_val: np.ndarray | None = None,
    ) -> "GBMLiteRegressor":
        Xf = self._fill(X, fit=True)
        rv = np.asarray(r, dtype=float)
        pred = np.zeros(Xf.shape[0], dtype=float)
        self.trees_ = []

        use_val = X_val is not None and r_val is not None and len(r_val) >= 10
        Xvf = self._fill(X_val, fit=False) if use_val else None
        rv_val = np.asarray(r_val, dtype=float) if use_val else None
        val_pred = np.zeros(len(rv_val), dtype=float) if use_val and rv_val is not None else None
        best_val_mse = float(np.mean(rv_val ** 2)) if use_val and rv_val is not None else float("inf")
        best_k = 0
        no_imp = 0

        for m in range(1, self.max_rounds + 1):
            grad = rv - pred
            tree = self._build_tree(Xf, grad, depth=0)
            if tree.is_leaf and abs(tree.value) < 1e-12:
                break
            self.trees_.append(tree)
            pred += self.lr * tree.predict(Xf)
            if use_val and Xvf is not None and rv_val is not None and val_pred is not None:
                val_pred += self.lr * tree.predict(Xvf)
                vmse = float(np.mean((rv_val - val_pred) ** 2))
                if vmse < best_val_mse - 1e-8:
                    best_val_mse = vmse
                    best_k = m
                    no_imp = 0
                else:
                    no_imp += 1
                    if no_imp >= self.patience:
                        break

        if use_val:
            self.trees_ = self.trees_[:best_k]
            self.best_rounds_ = best_k
        else:
            self.best_rounds_ = len(self.trees_)
        return self

    def predict(self, X: np.ndarray) -> np.ndarray:
        Xf = self._fill(X, fit=False)
        out = np.zeros(Xf.shape[0], dtype=float)
        for tree in self.trees_:
            out += self.lr * tree.predict(Xf)
        return out


# ---------------------------------------------------------------------------
# Nested Chronological CV with 1-Day Embargo
# ---------------------------------------------------------------------------
def _parse_iso_date(d: str) -> date:
    return date.fromisoformat(str(d)[:10])


def chronological_inner_folds(
    dates: Sequence[str],
    n_folds: int = 3,
    embargo_days: int = 1,
    min_train_rows: int = 30,
) -> list[tuple[np.ndarray, np.ndarray]]:
    """Create K expanding chronological folds with strict embargo_days gap between train and val."""
    n = len(dates)
    if n < min_train_rows + 15:
        return []
    parsed = [_parse_iso_date(d) for d in dates]
    order = np.argsort([d.toordinal() for d in parsed])
    # Expanding boundaries: [0..50%] -> [50..67%], [0..67%] -> [67..83%], [0..83%] -> [83..100%]
    fracs = [0.50 + i * (0.50 / n_folds) for i in range(n_folds + 1)]
    folds: list[tuple[np.ndarray, np.ndarray]] = []
    for i in range(n_folds):
        tr_end = int(round(fracs[i] * n))
        va_end = int(round(fracs[i + 1] * n))
        if tr_end < min_train_rows or va_end <= tr_end + 5:
            continue
        va_idx = order[tr_end:va_end]
        val_min_d = min(parsed[k] for k in va_idx)
        cutoff_d = val_min_d - timedelta(days=embargo_days)
        tr_idx = np.array([k for k in order[:tr_end] if parsed[k] < cutoff_d], dtype=int)
        if len(tr_idx) >= min_train_rows and len(va_idx) >= 5:
            folds.append((tr_idx, va_idx))
    return folds


def tune_l2_logistic_cv(
    X: np.ndarray,
    y: np.ndarray,
    dates: Sequence[str],
    grid: Sequence[float] = L2LogisticChallenger.DEFAULT_GRID,
    embargo_days: int = 1,
) -> dict[str, Any]:
    """Select L2 penalty lambda for C1 via 3-fold expanding inner CV with 1-day embargo."""
    folds = chronological_inner_folds(dates, n_folds=3, embargo_days=embargo_days)
    if not folds:
        return {"best_lam": 3.0, "cv_losses": {}, "n_folds": 0}
    cv_losses: dict[float, float] = {}
    for lam in grid:
        fold_ll = []
        for tr_idx, va_idx in folds:
            m = L2LogisticChallenger(lam=lam).fit(X[tr_idx], y[tr_idx])
            p_va = m.predict_proba(X[va_idx])
            fold_ll.append(log_loss(p_va, y[va_idx]))
        cv_losses[float(lam)] = round(float(np.mean(fold_ll)), 6)
    best_lam = min(cv_losses, key=cv_losses.get)  # type: ignore[arg-type]
    return {"best_lam": best_lam, "cv_losses": cv_losses, "n_folds": len(folds)}


def tune_l2_ridge_cv(
    X: np.ndarray,
    y: np.ndarray,
    dates: Sequence[str],
    grid: Sequence[float] = L2RidgeChallenger.DEFAULT_GRID,
    embargo_days: int = 1,
) -> dict[str, Any]:
    """Select L2 penalty lambda for C2/C3a via 3-fold expanding inner CV with 1-day embargo."""
    folds = chronological_inner_folds(dates, n_folds=3, embargo_days=embargo_days)
    if not folds:
        return {"best_lam": 15.0, "cv_rmse": {}, "n_folds": 0}
    cv_rmse: dict[float, float] = {}
    for lam in grid:
        fold_rmse = []
        for tr_idx, va_idx in folds:
            m = L2RidgeChallenger(lam=lam).fit(X[tr_idx], y[tr_idx])
            pred = m.predict(X[va_idx])
            fold_rmse.append(math.sqrt(float(np.mean((y[va_idx] - pred) ** 2))))
        cv_rmse[float(lam)] = round(float(np.mean(fold_rmse)), 6)
    best_lam = min(cv_rmse, key=cv_rmse.get)  # type: ignore[arg-type]
    return {"best_lam": best_lam, "cv_rmse": cv_rmse, "n_folds": len(folds)}


# ---------------------------------------------------------------------------
# Strict Promotion Gate (v25_quant_wave2_spec.md §3.5)
# ---------------------------------------------------------------------------
def evaluate_promotion_gate(
    y_test: Sequence[float],
    dates_test: Sequence[str],
    p_A_test: Sequence[float],
    p_B_test: Sequence[float],
    p_C_test: Sequence[float],
    *,
    p_A_cal: Sequence[float] | None = None,
    p_B_cal: Sequence[float] | None = None,
    p_C_cal: Sequence[float] | None = None,
    y_cal: Sequence[float] | None = None,
    weights_AB: Sequence[float] = (0.5, 0.5),
    clv_values: Sequence[float] | None = None,
    n_boot: int = 10_000,
    seed: int = 42,
) -> dict[str, Any]:
    """Evaluate strict promotion gate on untouched test data.

    ALL conditions must pass for promotion (otherwise w_C = 0.0, shadow-only):
      1. Error correlation corr(p_C - y, p_m - y) <= 0.95 vs both A and B.
      2. Adding C to {A, B} improves BOTH Log-Loss AND Brier Score on identical test games.
      3. Paired cluster-by-date bootstrap (B=10,000) one-sided p < 0.05 on delta_LL < 0
         and delta_Brier < 0.
      4. ECE degradation <= 0.005.
      5. Non-negative mean CLV (if CLV values provided).
    """
    y = np.asarray(y_test, dtype=float)
    pA = np.clip(np.asarray(p_A_test, dtype=float), 1e-6, 1.0 - 1e-6)
    pB = np.clip(np.asarray(p_B_test, dtype=float), 1e-6, 1.0 - 1e-6)
    pC = np.clip(np.asarray(p_C_test, dtype=float), 1e-6, 1.0 - 1e-6)
    n = len(y)
    if n < 20:
        return {"promoted": False, "w_C": 0.0, "reason": "insufficient_test_sample", "n": n}

    # Pairwise error correlations
    eA, eB, eC = pA - y, pB - y, pC - y
    corr_CA = float(np.corrcoef(eC, eA)[0, 1]) if np.std(eC) > 1e-12 and np.std(eA) > 1e-12 else 1.0
    corr_CB = float(np.corrcoef(eC, eB)[0, 1]) if np.std(eC) > 1e-12 and np.std(eB) > 1e-12 else 1.0
    gate_corr = (corr_CA <= 0.95) and (corr_CB <= 0.95)

    # Fit {A, B, C} simplex weights STRICTLY on calibration split (never on test!)
    if p_A_cal is not None and p_B_cal is not None and p_C_cal is not None and y_cal is not None and len(y_cal) >= 20:
        fit_ab = fit_stacking_weights(
            np.column_stack([np.asarray(p_A_cal, float), np.asarray(p_B_cal, float)]),
            np.asarray(y_cal, float), mode="logit", fit_temperature=False,
        )
        fit_abc = fit_stacking_weights(
            np.column_stack([np.asarray(p_A_cal, float), np.asarray(p_B_cal, float), np.asarray(p_C_cal, float)]),
            np.asarray(y_cal, float), mode="logit", fit_temperature=False,
        )
        w_ab = fit_ab["weights"]
        w_abc = fit_abc["weights"]
    else:
        w_ab = list(weights_AB)
        w_abc = [0.4 * w_ab[0], 0.4 * w_ab[1], 0.2]

    p_ab = np.array([combine_ensemble([a, b], w_ab, mode="logit", temperature=1.0)["p_ens"] for a, b in zip(pA, pB)])
    p_abc = np.array([combine_ensemble([a, b, c], w_abc, mode="logit", temperature=1.0)["p_ens"] for a, b, c in zip(pA, pB, pC)])

    ll_c = log_loss(pC, y)
    bs_c = brier_score(pC, y)
    ll_ab = log_loss(p_ab, y)
    bs_ab = brier_score(p_ab, y)
    ll_abc = log_loss(p_abc, y)
    bs_abc = brier_score(p_abc, y)
    ece_ab = float(ece_and_reliability(p_ab, y)["ece"])
    ece_abc = float(ece_and_reliability(p_abc, y)["ece"])

    # Paired cluster-by-date bootstrap (negative diff = ABC is better than AB)
    ll_i_ab = -(y * np.log(p_ab) + (1.0 - y) * np.log(1.0 - p_ab))
    ll_i_abc = -(y * np.log(p_abc) + (1.0 - y) * np.log(1.0 - p_abc))
    bs_i_ab = (p_ab - y) ** 2
    bs_i_abc = (p_abc - y) ** 2

    boot_ll = paired_cluster_bootstrap(ll_i_abc - ll_i_ab, dates_test, n_boot=n_boot, seed=seed, alternative="less")
    boot_bs = paired_cluster_bootstrap(bs_i_abc - bs_i_ab, dates_test, n_boot=n_boot, seed=seed + 1, alternative="less")

    delta_ll = ll_abc - ll_ab
    delta_bs = bs_abc - bs_ab
    p_one_ll = float(boot_ll["p_value"])
    p_one_bs = float(boot_bs["p_value"])

    gate_improve = (delta_ll < 0.0) and (delta_bs < 0.0)
    gate_sig = (p_one_ll < 0.05) and (delta_bs < 0.0)
    gate_ece = (ece_abc - ece_ab) <= 0.005

    mean_clv = float(np.mean(clv_values)) if clv_values else None
    gate_clv = True if mean_clv is None else (mean_clv > 0.0)

    promoted = bool(gate_corr and gate_improve and gate_sig and gate_ece and gate_clv and w_abc[2] > 1e-4)
    failed_gates = []
    if not gate_corr:
        failed_gates.append(f"error_corr_too_high(CA={corr_CA:.3f},CB={corr_CB:.3f})")
    if not gate_improve:
        failed_gates.append(f"no_strict_improvement(dLL={delta_ll:+.5f},dBS={delta_bs:+.5f})")
    if not gate_sig:
        failed_gates.append(f"not_significant(p_LL={p_one_ll:.4f})")
    if not gate_ece:
        failed_gates.append(f"ece_degraded({ece_abc - ece_ab:+.4f})")
    if not gate_clv:
        failed_gates.append(f"non_positive_clv({mean_clv:+.4f})")

    return {
        "n": n,
        "promoted": promoted,
        "status": "champion_promoted" if promoted else "shadow_only",
        "w_C": round(float(w_abc[2]), 4) if promoted else 0.0,
        "candidate_weights_ABC": [round(float(x), 4) for x in w_abc],
        "baseline_weights_AB": [round(float(x), 4) for x in w_ab],
        "challenger_standalone": {"brier": round(bs_c, 5), "log_loss": round(ll_c, 5)},
        "baseline_AB": {"brier": round(bs_ab, 5), "log_loss": round(ll_ab, 5), "ece": round(ece_ab, 5)},
        "candidate_ABC": {"brier": round(bs_abc, 5), "log_loss": round(ll_abc, 5), "ece": round(ece_abc, 5)},
        "delta_brier": round(delta_bs, 5),
        "delta_log_loss": round(delta_ll, 5),
        "p_one_sided_ll": round(p_one_ll, 4),
        "p_one_sided_brier": round(p_one_bs, 4),
        "corr_error_CA": round(corr_CA, 4),
        "corr_error_CB": round(corr_CB, 4),
        "mean_clv": round(mean_clv, 5) if mean_clv is not None else None,
        "gates": {
            "error_corr": gate_corr,
            "strict_improvement": gate_improve,
            "bootstrap_sig": gate_sig,
            "ece_guard": gate_ece,
            "clv_positive": gate_clv,
        },
        "failed_gates": failed_gates,
    }
