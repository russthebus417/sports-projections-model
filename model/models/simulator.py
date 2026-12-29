"""V2.3 joint game simulator prototype (standalone, stdlib + NumPy only).

Implements /workspace/sports-model/v2_quant_spec.md Section 3 (V2.3) on top of the
V1 marginals in quant_spec.md Section 1. Drop-in module: it does not import or
modify any other project file. If quant_defaults.json sits next to this file it is
read (read-only) for starting priors; otherwise identical built-in priors are used.

All numeric parameters are starting priors to be calibrated on historical data.

Public API
----------
simulate_game(inp: GameInput) -> SimResult
evaluate_markets(home, away, sport, ...) -> MarketEvaluation
mix_availability_scenarios(scenarios) -> MixtureResult
predictive_variance(...) -> VarianceDecomposition
data_quality_variance(...) -> float
uncertainty_kelly(...) -> KellyResult
apply_exposure_caps(stakes, game_ids, ...) -> list[float]
seed_for_game(game_id, model_version, param_version, t_pred) -> int
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from dataclasses import dataclass, field
from typing import Iterable, Sequence

import numpy as np

MODEL_VERSION = "v2.3"

# ---------------------------------------------------------------------------
# Starting priors (read-only load of quant_defaults.json when present)
# ---------------------------------------------------------------------------
_BUILTIN = {
    "NFL": {"sigma_margin": 13.5, "sigma_total": 13.5, "support_margin": [-80, 80], "support_total": [0, 120],
            "key_margin_weights": {"1": 1.05, "2": 0.85, "3": 1.6, "4": 1.1, "5": 0.85, "6": 1.2, "7": 1.45,
                                   "8": 1.05, "9": 0.9, "10": 1.25, "12": 0.95, "13": 1.05, "14": 1.2, "17": 1.1},
            "key_total_weights": {}},
    "NBA": {"sigma_margin": 14.5, "sigma_total": 19.5, "support_margin": [-80, 80], "support_total": [120, 330]},
    "NHL": {"nb_dispersion_alpha": 100000.0, "team_goal_truncation": 15, "tiebreak_home_base": 0.52,
            "tiebreak_strength_beta": 0.35, "tiebreak_strength_beta_playoff": 0.6,
            "tiebreak_home_clamp": [0.35, 0.65], "empty_net_1_to_2_fraction": 0.22, "empty_net_1_to_3_fraction": 0.02,
            "rho_ha": -0.10, "convert_full_total_to_reg": True},
    "MLB": {"nb_dispersion_alpha": 4.0, "team_run_truncation": 25, "extra_innings_home_base": 0.52,
            "extra_innings_strength_beta": 0.30, "extra_innings_home_clamp": [0.35, 0.65],
            "extra_innings_margin_probs": {"1": 0.70, "2": 0.20, "3plus": 0.10},
            "extra_runs_pmf": {"1": 0.42, "2": 0.27, "3": 0.16, "4": 0.08, "5": 0.04, "6": 0.02, "7": 0.01}},
}
# Copula dependence defaults from v2_quant_spec.md defaults table.
# NFL/NBA: margin-total copula rho (0 unless caller supplies one). NHL/MLB: home-away goal/run copula rho.
DEFAULT_RHO = {"NFL": 0.0, "NBA": 0.0, "NHL": -0.10, "MLB": 0.0}


def _load_priors() -> dict:
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "quant_defaults.json")
    pri = json.loads(json.dumps(_BUILTIN))
    try:
        with open(path, "r", encoding="utf-8") as fh:
            dist = json.load(fh).get("distributions", {})
        for sport, vals in dist.items():
            if sport in pri and isinstance(vals, dict):
                pri[sport].update(vals)
    except (OSError, ValueError):
        pass
    return pri


PRIORS = _load_priors()

# ---------------------------------------------------------------------------
# Vectorized normal CDF (Abramowitz & Stegun 7.1.26 erf approximation, |err| < 1.5e-7)
# ---------------------------------------------------------------------------
_SQRT2 = math.sqrt(2.0)


def norm_cdf(x: np.ndarray) -> np.ndarray:
    x = np.asarray(x, dtype=float)
    z = np.abs(x) / _SQRT2
    t = 1.0 / (1.0 + 0.3275911 * z)
    poly = t * (0.254829592 + t * (-0.284496736 + t * (1.421413741 + t * (-1.453152027 + t * 1.061405429))))
    erf = 1.0 - poly * np.exp(-z * z)
    erf = np.where(x < 0, -erf, erf)
    return 0.5 * (1.0 + erf)


def _logit(p: float) -> float:
    p = min(max(p, 1e-9), 1 - 1e-9)
    return math.log(p / (1 - p))


def _expit(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


# ---------------------------------------------------------------------------
# Seeds and copula draws
# ---------------------------------------------------------------------------
def seed_for_game(game_id: str, model_version: str = MODEL_VERSION, param_version: str = "priors",
                  t_pred: str = "") -> int:
    """Deterministic 32-bit seed: sha256(game_id|model_version|param_version|t_pred), spec 3.5."""
    s = f"{game_id}|{model_version}|{param_version}|{t_pred}"
    return int.from_bytes(hashlib.sha256(s.encode("utf-8")).digest()[:8], "little") % (2 ** 32)


def antithetic_normals(rng: np.random.Generator, n: int, k: int = 4) -> np.ndarray:
    """n x k standard normals: first ceil(n/2) rows base draws, remaining rows their negatives.
    Odd n drops the last mirrored row, so pairs are complete except possibly none."""
    h = (n + 1) // 2
    z = rng.standard_normal((h, k))
    out = np.vstack([z, -z])
    return out[:n] if n % 2 == 0 else np.vstack([z, -z[: h - 1]])


def copula_pair(z: np.ndarray, rho: float) -> tuple[np.ndarray, np.ndarray]:
    """Gaussian copula uniforms from two independent normal columns (Cholesky)."""
    rho = float(min(max(rho, -0.999), 0.999))
    x1 = z[:, 0]
    x2 = rho * z[:, 0] + math.sqrt(1.0 - rho * rho) * z[:, 1]
    return norm_cdf(x1), norm_cdf(x2)


def _inv_cdf(u: np.ndarray, cdf: np.ndarray, support: np.ndarray) -> np.ndarray:
    idx = np.searchsorted(cdf, u, side="left")
    np.clip(idx, 0, len(support) - 1, out=idx)
    return support[idx]


def _cdf(pmf: np.ndarray) -> np.ndarray:
    c = np.cumsum(pmf)
    c[-1] = 1.0
    return c


# ---------------------------------------------------------------------------
# Marginal distributions (V1)
# ---------------------------------------------------------------------------
def discretized_normal(mu: float, sigma: float, lo: int, hi: int) -> tuple[np.ndarray, np.ndarray]:
    ks = np.arange(lo, hi + 1)
    f = norm_cdf((ks + 0.5 - mu) / sigma) - norm_cdf((ks - 0.5 - mu) / sigma)
    f = np.maximum(f, 0.0)
    return ks, f / f.sum()


def _tilt_to_mean(ks: np.ndarray, h: np.ndarray, mu: float) -> np.ndarray:
    """Exponential tilting so the PMF mean equals mu (bisection on theta)."""
    h = np.maximum(h, 0.0)

    def mean_of(th: float) -> float:
        zz = h * np.exp(th * (ks - ks.mean()))
        return float(np.sum(ks * zz) / zz.sum())

    lo, hi = -2.0, 2.0
    for _ in range(100):
        mid = 0.5 * (lo + hi)
        if mean_of(mid) < mu:
            lo = mid
        else:
            hi = mid
        if hi - lo < 1e-13:
            break
    th = 0.5 * (lo + hi)
    zz = h * np.exp(th * (ks - ks.mean()))
    return zz / zz.sum()


def nfl_margin_pmf(mu: float, pri: dict | None = None) -> tuple[np.ndarray, np.ndarray]:
    """V1 NFL key-number hybrid: key weights, local residual redistribution, exponential tilt to mu."""
    p = pri or PRIORS["NFL"]
    ks, f = discretized_normal(mu, p["sigma_margin"], *p["support_margin"])
    W = {int(k): float(v) for k, v in p["key_margin_weights"].items()}
    adj = np.isin(np.abs(ks), list(W.keys()))
    g = f * np.array([W.get(int(abs(k)), 1.0) for k in ks])
    resid = 1.0 - g.sum()
    donor = f[~adj].sum()
    h = np.where(adj, g, g + resid * f / donor)
    if h.min() < 0:
        h = g / g.sum()
    return ks, _tilt_to_mean(ks, h, mu)


def nfl_total_pmf(mu: float, pri: dict | None = None) -> tuple[np.ndarray, np.ndarray]:
    p = pri or PRIORS["NFL"]
    ks, f = discretized_normal(mu, p["sigma_total"], *p["support_total"])
    W = {int(k): float(v) for k, v in (p.get("key_total_weights") or {}).items()}
    if any(v != 1.0 for v in W.values()):
        g = f * np.array([W.get(int(k), 1.0) for k in ks])
        f = g / g.sum()
        f = _tilt_to_mean(ks, f, mu)
    return ks, f


def nba_margin_pmf(mu: float, pri: dict | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Discretized normal, zero-margin mass redistributed proportionally, tilt back to mu."""
    p = pri or PRIORS["NBA"]
    ks, f = discretized_normal(mu, p["sigma_margin"], *p["support_margin"])
    f0 = f[ks == 0][0]
    h = np.where(ks == 0, 0.0, f + f0 * f / (1.0 - f0))
    return ks, _tilt_to_mean(ks, h, mu)


def nba_total_pmf(mu: float, pri: dict | None = None) -> tuple[np.ndarray, np.ndarray]:
    p = pri or PRIORS["NBA"]
    return discretized_normal(mu, p["sigma_total"], *p["support_total"])


def nb_pmf(mu: float, alpha: float, kmax: int) -> np.ndarray:
    """Negative binomial pmf, mean mu, variance mu + mu^2/alpha, truncated at kmax and renormalized."""
    mu = max(float(mu), 1e-6)
    ks = np.arange(kmax + 1)
    lg = np.array([math.lgamma(k + alpha) for k in ks]) - math.lgamma(alpha) - np.array([math.lgamma(k + 1) for k in ks])
    lp = lg + alpha * math.log(alpha / (alpha + mu)) + ks * math.log(mu / (alpha + mu))
    p = np.exp(lp)
    return p / p.sum()


# ---------------------------------------------------------------------------
# Inputs / outputs
# ---------------------------------------------------------------------------
@dataclass
class GameInput:
    """Projection inputs for one game.

    NFL/NBA: supply proj_margin_home and proj_total (or mu_home and mu_away).
    NHL/MLB: supply mu_home and mu_away regulation/9-inning means (or margin and total).
    rho: copula dependence. NFL/NBA margin-total rho; NHL/MLB home-away rho. None = default.
    """
    sport: str
    game_id: str
    proj_margin_home: float | None = None
    proj_total: float | None = None
    mu_home: float | None = None
    mu_away: float | None = None
    rho: float | None = None
    n_sims: int = 25_000
    playoff: bool = False
    model_version: str = MODEL_VERSION
    param_version: str = "priors"
    t_pred: str = ""
    seed: int | None = None
    sigma_margin_mult: float = 1.0
    sigma_total_mult: float = 1.0
    is_full_game_total: bool | None = None

    def means(self) -> tuple[float, float, float, float]:
        if self.mu_home is not None and self.mu_away is not None:
            mh, ma = float(self.mu_home), float(self.mu_away)
            return mh, ma, mh - ma, mh + ma
        if self.proj_margin_home is None or self.proj_total is None:
            raise ValueError("Provide mu_home and mu_away, or proj_margin_home and proj_total")
        m, t = float(self.proj_margin_home), float(self.proj_total)
        return (t + m) / 2.0, (t - m) / 2.0, m, t


@dataclass
class SimResult:
    sport: str
    game_id: str
    home_scores: np.ndarray
    away_scores: np.ndarray
    seed: int
    n_sims: int
    antithetic: bool = True
    meta: dict = field(default_factory=dict)
    weights: np.ndarray | None = None

    @property
    def margin(self) -> np.ndarray:
        return self.home_scores - self.away_scores

    @property
    def total(self) -> np.ndarray:
        return self.home_scores + self.away_scores


# ---------------------------------------------------------------------------
# Simulators
# ---------------------------------------------------------------------------
def _repair_scores(M: np.ndarray, T: np.ndarray, u_dir: np.ndarray | None = None,
                   p_down: float = 0.5) -> tuple[np.ndarray, np.ndarray]:
    """Vectorized feasibility + parity repair that moves totals only, so margins are untouched.

    1. If T < |M|, raise T to |M| (no negative team score).
    2. If T + M is odd, move T by -1 when T - 1 >= |M| and u_dir < p_down, otherwise +1.
    Always moving +1 raises the mean total by about 0.5-0.6; splitting the direction
    keeps the mean total close to the target (starting p_down = 0.5, calibratable).
    """
    absM = np.abs(M)
    T = np.maximum(T, absM)
    odd = ((T + M) & 1) != 0
    if u_dir is None:
        step = np.ones_like(T)
    else:
        can_down = (T - 1) >= absM
        step = np.where(can_down & (u_dir < p_down), -1, 1)
    T = np.where(odd, T + step, T)
    return (T + M) // 2, (T - M) // 2


def _simulate_continuous(inp: GameInput, rng: np.random.Generator, n: int) -> tuple[np.ndarray, np.ndarray, dict]:
    _, _, mu_m, mu_t = inp.means()
    if inp.sport == "NFL":
        p_sp = {**PRIORS["NFL"], "sigma_margin": PRIORS["NFL"]["sigma_margin"] * inp.sigma_margin_mult,
                "sigma_total": PRIORS["NFL"]["sigma_total"] * inp.sigma_total_mult}
        km, pm = nfl_margin_pmf(mu_m, pri=p_sp)
        kt, pt = nfl_total_pmf(mu_t, pri=p_sp)
    else:
        p_sp = {**PRIORS["NBA"], "sigma_margin": PRIORS["NBA"]["sigma_margin"] * inp.sigma_margin_mult,
                "sigma_total": PRIORS["NBA"]["sigma_total"] * inp.sigma_total_mult}
        km, pm = nba_margin_pmf(mu_m, pri=p_sp)
        kt, pt = nba_total_pmf(mu_t, pri=p_sp)
    rho = DEFAULT_RHO[inp.sport] if inp.rho is None else inp.rho
    z = antithetic_normals(rng, n, 3)
    um, ut = copula_pair(z[:, 0:2], rho)
    u_dir = norm_cdf(z[:, 2])
    M = _inv_cdf(um, _cdf(pm), km)
    T = _inv_cdf(ut, _cdf(pt), kt)
    H, A = _repair_scores(M, T, u_dir)
    meta = {"rho_mt": rho, "margin_support": km, "margin_pmf": pm, "total_support": kt, "total_pmf": pt,
            "mu_margin": mu_m, "mu_total": mu_t}
    return H.astype(np.int64), A.astype(np.int64), meta


def tiebreak_home_prob(share_home: float, base: float, beta: float, clamp: Sequence[float]) -> float:
    q = _expit(_logit(base) + beta * _logit(share_home))
    return float(min(max(q, clamp[0]), clamp[1]))



def nhl_full_to_reg_means(
    mh_full: float,
    ma_full: float,
    e2: float = 0.22,
    e3: float = 0.02,
    alpha: float = 100000.0,
    kmax: int = 15,
) -> tuple[float, float]:
    """Convert full-game NHL team goal means to 60-minute regulation means via 2-step fixed point.

    Prevents double-counting empty-net and OT/SO goals (v25_quant_wave2_spec.md §2.1):
      mu_T_reg = mu_T_full - P_tie(mu_reg) - P(|M_reg| == 1) * (e2 + 2*e3).
    """
    mu_t_full = max(1.0, float(mh_full) + float(ma_full))
    bm = float(mh_full) - float(ma_full)
    mu_t_reg = max(1.0, mu_t_full - 0.28)
    for _ in range(2):
        mh_r = max(0.35, 0.5 * (mu_t_reg + bm))
        ma_r = max(0.35, 0.5 * (mu_t_reg - bm))
        ph = nb_pmf(mh_r, alpha, kmax)
        pa = nb_pmf(ma_r, alpha, kmax)
        p_tie = float(np.sum(ph * pa))
        p_one = float(np.sum(ph[1:] * pa[:-1]) + np.sum(ph[:-1] * pa[1:]))
        mu_t_reg = max(1.0, mu_t_full - p_tie - p_one * (e2 + 2.0 * e3))
    mh_r = max(0.35, 0.5 * (mu_t_reg + bm))
    ma_r = max(0.35, 0.5 * (mu_t_reg - bm))
    return mh_r, ma_r


def _simulate_nhl(inp: GameInput, rng: np.random.Generator, n: int) -> tuple[np.ndarray, np.ndarray, dict]:
    p = PRIORS["NHL"]
    mh, ma, _, _ = inp.means()
    kmax = int(p["team_goal_truncation"])
    # Convert full-game total to 60-min regulation means unless explicit regulation mu_home/mu_away were provided
    convert_reg = (
        inp.is_full_game_total
        if inp.is_full_game_total is not None
        else (inp.proj_total is not None and inp.mu_home is None and bool(p.get("convert_full_total_to_reg", True)))
    )
    if convert_reg:
        mh, ma = nhl_full_to_reg_means(
            mh, ma,
            e2=float(p["empty_net_1_to_2_fraction"]),
            e3=float(p["empty_net_1_to_3_fraction"]),
            alpha=float(p["nb_dispersion_alpha"]),
            kmax=kmax,
        )
    rho = float(p.get("rho_ha", DEFAULT_RHO["NHL"])) if inp.rho is None else inp.rho
    z = antithetic_normals(rng, n, 4)
    uh, ua = copula_pair(z[:, 0:2], rho)
    u_en = norm_cdf(z[:, 2])
    u_tb = norm_cdf(z[:, 3])
    ks = np.arange(kmax + 1)
    Hr = _inv_cdf(uh, _cdf(nb_pmf(mh, p["nb_dispersion_alpha"], kmax)), ks)
    Ar = _inv_cdf(ua, _cdf(nb_pmf(ma, p["nb_dispersion_alpha"], kmax)), ks)
    # Empty net: one-goal regulation leads
    e2, e3 = p["empty_net_1_to_2_fraction"], p["empty_net_1_to_3_fraction"]
    one = np.abs(Hr - Ar) == 1
    add = np.where(u_en < e2, 1, np.where(u_en < e2 + e3, 2, 0)) * one
    home_leads = Hr > Ar
    Hr = Hr + np.where(home_leads, add, 0)
    Ar = Ar + np.where(~home_leads & one, add, 0)
    tie = Hr == Ar
    pos, neg = np.mean(Hr > Ar), np.mean(Hr < Ar)
    share = pos / (pos + neg) if (pos + neg) > 0 else 0.5
    beta = p["tiebreak_strength_beta_playoff"] if inp.playoff else p["tiebreak_strength_beta"]
    q = tiebreak_home_prob(share, p["tiebreak_home_base"], beta, p["tiebreak_home_clamp"])
    hw = u_tb < q
    Hf = Hr + (tie & hw)
    Af = Ar + (tie & ~hw)
    meta = {"rho_ha": rho, "q_home_tiebreak": q, "regulation_tie_rate": float(tie.mean()),
            "playoff": inp.playoff, "mu_home_reg": mh, "mu_away_reg": ma}
    return Hf.astype(np.int64), Af.astype(np.int64), meta


def _conditional_extra_runs(mx_probs: dict, runs_pmf: dict) -> dict[int, tuple[np.ndarray, np.ndarray]]:
    """For each extra-innings margin, the extra-runs distribution restricted to feasible r
    (r >= m and r - m even), renormalized."""
    out = {}
    rs = np.array(sorted(int(k) for k in runs_pmf))
    pr = np.array([runs_pmf[str(r)] for r in rs], float)
    for m in mx_probs:
        ok = (rs >= m) & (((rs - m) % 2) == 0)
        if not ok.any():
            out[m] = (np.array([m]), np.array([1.0]))
        else:
            pp = pr[ok] / pr[ok].sum()
            out[m] = (rs[ok], pp)
    return out


def _simulate_mlb(inp: GameInput, rng: np.random.Generator, n: int) -> tuple[np.ndarray, np.ndarray, dict]:
    p = PRIORS["MLB"]
    mh, ma, _, _ = inp.means()
    kmax = int(p["team_run_truncation"])
    rho = DEFAULT_RHO["MLB"] if inp.rho is None else inp.rho
    z = antithetic_normals(rng, n, 5)
    uh, ua = copula_pair(z[:, 0:2], rho)
    u_mx = norm_cdf(z[:, 2])
    u_tb = norm_cdf(z[:, 3])
    ks = np.arange(kmax + 1)
    H9 = _inv_cdf(uh, _cdf(nb_pmf(mh, p["nb_dispersion_alpha"], kmax)), ks)
    A9 = _inv_cdf(ua, _cdf(nb_pmf(ma, p["nb_dispersion_alpha"], kmax)), ks)
    tie = H9 == A9
    pos, neg = np.mean(H9 > A9), np.mean(H9 < A9)
    share = pos / (pos + neg) if (pos + neg) > 0 else 0.5
    q = tiebreak_home_prob(share, p["extra_innings_home_base"], p["extra_innings_strength_beta"],
                           p["extra_innings_home_clamp"])
    mp = p["extra_innings_margin_probs"]
    mx_probs = {1: mp["1"], 2: mp["2"], 3: mp["3plus"]}
    m_keys = np.array([1, 2, 3])
    m_cdf = _cdf(np.array([mx_probs[1], mx_probs[2], mx_probs[3]], float) / sum(mx_probs.values()))
    mx = _inv_cdf(u_mx, m_cdf, m_keys)
    cond = _conditional_extra_runs(mx_probs, p["extra_runs_pmf"])
    # extra runs use the tie-break uniform's complement via a separate deterministic stream offset:
    u_rx = norm_cdf(z[:, 4])
    rx = np.zeros(n, dtype=np.int64)
    for m, (rs, pp) in cond.items():
        sel = mx == m
        if sel.any():
            rx[sel] = _inv_cdf(u_rx[sel], _cdf(pp), rs)
    hw = u_tb < q
    win_runs = (rx + mx) // 2
    lose_runs = (rx - mx) // 2
    Hf = H9 + np.where(tie & hw, win_runs, 0) + np.where(tie & ~hw, lose_runs, 0)
    Af = A9 + np.where(tie & ~hw, win_runs, 0) + np.where(tie & hw, lose_runs, 0)
    meta = {"rho_ha": rho, "q_home_extras": q, "tie_after_9_rate": float(tie.mean()), "mu_home_9": mh, "mu_away_9": ma}
    return Hf.astype(np.int64), Af.astype(np.int64), meta


def simulate_game(inp: GameInput) -> SimResult:
    """Simulate joint final scores for one game. Deterministic for identical inputs."""
    sport = inp.sport.upper()
    if sport not in ("NFL", "NBA", "NHL", "MLB"):
        raise ValueError(f"Unsupported sport {inp.sport}")
    n = int(inp.n_sims)
    if n < 2:
        raise ValueError("n_sims must be >= 2")
    seed = inp.seed if inp.seed is not None else seed_for_game(inp.game_id, inp.model_version, inp.param_version, inp.t_pred)
    rng = np.random.Generator(np.random.PCG64(seed))
    inp = GameInput(**{**inp.__dict__, "sport": sport})
    if sport in ("NFL", "NBA"):
        H, A, meta = _simulate_continuous(inp, rng, n)
    elif sport == "NHL":
        H, A, meta = _simulate_nhl(inp, rng, n)
    else:
        H, A, meta = _simulate_mlb(inp, rng, n)
    return SimResult(sport, inp.game_id, H, A, seed, n, True, meta)


# ---------------------------------------------------------------------------
# Odds helpers
# ---------------------------------------------------------------------------
def decimal_to_american(d: float) -> float:
    if d <= 1:
        return float("inf")
    return (d - 1.0) * 100.0 if d >= 2.0 else -100.0 / (d - 1.0)


def american_to_decimal(a: float) -> float:
    return 1.0 + (a / 100.0 if a > 0 else 100.0 / abs(a))


def fair_decimal_push_aware(p_win: float, p_loss: float) -> float:
    """d = 1 + P_loss / P_win (stake refunded on push)."""
    if p_win <= 0:
        return float("inf")
    return 1.0 + p_loss / p_win


# ---------------------------------------------------------------------------
# Market evaluation from shared draws
# ---------------------------------------------------------------------------
@dataclass
class OutcomeProb:
    p_win: float
    p_push: float
    p_loss: float
    p_cond: float            # no-push conditional win probability
    fair_decimal: float      # push-aware fair decimal
    fair_american: float
    mc_se: float             # antithetic-pair Monte Carlo SE of p_cond
    ci95: tuple[float, float]
    line: float | None = None
    side: str = ""

    @property
    def total_prob(self) -> float:
        return self.p_win + self.p_push + self.p_loss


def _pair_se(ind: np.ndarray) -> float:
    n = len(ind)
    h = n // 2
    if n % 2 == 0 and h > 1:
        pairs = 0.5 * (ind[:h] + ind[h:])
        return float(pairs.std(ddof=1) / math.sqrt(h))
    return float(ind.std(ddof=1) / math.sqrt(n)) if n > 1 else float("nan")


def weighted_quantiles(values: np.ndarray, weights: np.ndarray | None, qs: Sequence[float]) -> np.ndarray:
    """Exact weighted quantiles for 1D sample array with optional non-negative weights."""
    x = np.asarray(values, dtype=float)
    q_arr = np.asarray(qs, dtype=float)
    if weights is None:
        return np.quantile(x, q_arr)
    w = np.asarray(weights, dtype=float)
    if len(x) == 0 or len(w) != len(x) or float(w.sum()) <= 0:
        return np.quantile(x, q_arr)
    order = np.argsort(x, kind="mergesort")
    xs = x[order]
    ws = w[order]
    cdf = np.cumsum(ws)
    cdf = cdf / cdf[-1]
    # Midpoint CDF for unbiased weighted quantile interpolation
    mid = cdf - 0.5 * (ws / ws.sum())
    return np.interp(q_arr, mid, xs, left=xs[0], right=xs[-1])


def _outcome(win: np.ndarray, push: np.ndarray, weights: np.ndarray | None = None) -> OutcomeProb:
    if weights is None:
        pw, pp = float(win.mean()), float(push.mean())
        pl = max(0.0, 1.0 - pw - pp)
        denom = pw + pl
        pc = pw / denom if denom > 0 else 0.5
        decided = ~push
        se = _pair_se(win[decided].astype(float)) if decided.any() else float("nan")
        nd = int(decided.sum())
    else:
        w = np.asarray(weights, dtype=float)
        wsum = float(w.sum())
        w = (w / wsum) if wsum > 0 else np.full(len(win), 1.0 / max(len(win), 1))
        pw = float(np.sum(w * win.astype(float)))
        pp = float(np.sum(w * push.astype(float)))
        pl = max(0.0, 1.0 - pw - pp)
        denom = pw + pl
        pc = pw / denom if denom > 0 else 0.5
        decided = ~push
        if decided.any():
            wd = w[decided]
            wd = wd / max(float(wd.sum()), 1e-12)
            n_eff = 1.0 / max(float(np.sum(wd * wd)), 1e-12)
            nd = max(1, int(round(n_eff)))
            se = math.sqrt(max(pc * (1.0 - pc), 0.0) / n_eff)
        else:
            nd = 0
            se = float("nan")
    z = 1.959963985
    if nd > 0:
        c = (pc + z * z / (2 * nd)) / (1 + z * z / nd)
        hlf = z * math.sqrt(pc * (1 - pc) / nd + z * z / (4 * nd * nd)) / (1 + z * z / nd)
        ci = (max(0.0, c - hlf), min(1.0, c + hlf))
    else:
        ci = (0.0, 1.0)
    fd = fair_decimal_push_aware(pw, pl)
    return OutcomeProb(pw, pp, pl, pc, fd, decimal_to_american(fd), se, ci)


def settle_spread(home: np.ndarray, away: np.ndarray, s_home: float, side: str = "home",
                  weights: np.ndarray | None = None) -> OutcomeProb:
    """Home side covers when (H - A) + s_home > 0. side='away' flips the bet."""
    x = (home - away) + s_home
    win, push = x > 1e-9, np.abs(x) <= 1e-9
    o = _outcome(win, push, weights=weights)
    if side == "away":
        o = _outcome(~win & ~push, push, weights=weights)
        o.side = "away"
    else:
        o.side = "home"
    o.line = s_home if side == "home" else -s_home
    return o


def settle_total(home: np.ndarray, away: np.ndarray, line: float, side: str = "over",
                 weights: np.ndarray | None = None) -> OutcomeProb:
    t = home + away
    over, push = t > line + 1e-9, np.abs(t - line) <= 1e-9
    o = _outcome(over, push, weights=weights) if side == "over" else _outcome(~over & ~push, push, weights=weights)
    o.side, o.line = side, line
    return o


def settle_moneyline(home: np.ndarray, away: np.ndarray, sport: str, side: str = "home",
                     weights: np.ndarray | None = None) -> OutcomeProb:
    """NFL ties are pushes on the moneyline. Other sports have no final ties."""
    m = home - away
    if sport.upper() == "NFL":
        win, push = m > 0, m == 0
    else:
        win, push = m > 0, np.zeros_like(m, dtype=bool)
    o = _outcome(win, push, weights=weights) if side == "home" else _outcome(~win & ~push, push, weights=weights)
    o.side = side
    return o


@dataclass
class MarketEvaluation:
    sport: str
    moneyline: dict
    spreads: dict
    totals: dict
    summary: dict
    team_totals: dict = field(default_factory=dict)


def score_summary(home: np.ndarray, away: np.ndarray, weights: np.ndarray | None = None) -> dict:
    h = home.astype(float)
    a = away.astype(float)
    m = h - a
    t = h + a
    qs = [0.05, 0.25, 0.5, 0.75, 0.95]
    w = None if weights is None else (np.asarray(weights, dtype=float) / max(float(np.sum(weights)), 1e-12))
    def stats(x):
        if w is None:
            mu, sd = float(x.mean()), float(x.std())
        else:
            mu = float(np.sum(w * x))
            sd = float(math.sqrt(max(float(np.sum(w * (x - mu) ** 2)), 0.0)))
        qvals = weighted_quantiles(x, w, qs)
        return {"mean": mu, "sd": sd, "quantiles": {str(q): float(v) for q, v in zip(qs, qvals)}}
    def wcorr(x, y):
        if w is None:
            return float(np.corrcoef(x, y)[0, 1]) if x.std() > 0 and y.std() > 0 else 0.0
        mx, my = float(np.sum(w * x)), float(np.sum(w * y))
        vx, vy = float(np.sum(w * (x - mx) ** 2)), float(np.sum(w * (y - my) ** 2))
        if vx <= 0 or vy <= 0:
            return 0.0
        return float(np.sum(w * (x - mx) * (y - my)) / math.sqrt(vx * vy))
    return {"margin": stats(m), "total": stats(t), "home": stats(h), "away": stats(a),
            "corr_home_away": wcorr(h, a), "corr_margin_total": wcorr(m, t), "n": int(len(home))}


def evaluate_markets(home: np.ndarray, away: np.ndarray, sport: str, spread_home: float | None = None,
                     total_line: float | None = None, alt_spreads: Iterable[float] = (),
                     alt_totals: Iterable[float] = (), home_team_total: float | None = None,
                     away_team_total: float | None = None, weights: np.ndarray | None = None) -> MarketEvaluation:
    """All markets from the same simulated scores, so they are mutually consistent.
    Spread lines are home-side lines (negative = home favoured)."""
    sport = sport.upper()
    ml = {"home": settle_moneyline(home, away, sport, "home", weights=weights), "away": settle_moneyline(home, away, sport, "away", weights=weights)}
    spreads: dict = {}
    lines = ([] if spread_home is None else [spread_home]) + list(alt_spreads)
    for i, s in enumerate(lines):
        key = "primary" if (spread_home is not None and i == 0) else f"alt_{s:+g}"
        spreads[key] = {"home": settle_spread(home, away, s, "home", weights=weights), "away": settle_spread(home, away, s, "away", weights=weights)}
    totals: dict = {}
    tlines = ([] if total_line is None else [total_line]) + list(alt_totals)
    for i, u in enumerate(tlines):
        key = "primary" if (total_line is not None and i == 0) else f"alt_{u:g}"
        totals[key] = {"over": settle_total(home, away, u, "over", weights=weights), "under": settle_total(home, away, u, "under", weights=weights)}
    tt: dict = {}
    zeros = np.zeros_like(home)
    if home_team_total is not None:
        tt["home"] = {"over": settle_total(home, zeros, home_team_total, "over"),
                      "under": settle_total(home, zeros, home_team_total, "under")}
    if away_team_total is not None:
        tt["away"] = {"over": settle_total(away, zeros, away_team_total, "over"),
                      "under": settle_total(away, zeros, away_team_total, "under")}
    return MarketEvaluation(sport, ml, spreads, totals, score_summary(home, away, weights=weights), tt)


def evaluate_simulation(sim: SimResult, **kwargs) -> MarketEvaluation:
    return evaluate_markets(sim.home_scores, sim.away_scores, sim.sport, weights=sim.weights, **kwargs)


# ---------------------------------------------------------------------------
# Availability scenario mixtures
# ---------------------------------------------------------------------------
@dataclass
class Scenario:
    """One availability scenario with its probability weight and simulated scores."""
    name: str
    weight: float
    home_scores: np.ndarray
    away_scores: np.ndarray


@dataclass
class VarianceSplit:
    total: float
    within: float
    between: float


@dataclass
class MixtureResult:
    weights: dict
    scores: dict                      # variable -> {"mean", "var": VarianceSplit}
    probabilities: dict               # market key -> {"p", "var_between", "aleatoric_within", "total"}
    pooled_home: np.ndarray | None = None
    pooled_away: np.ndarray | None = None
    pooled_weights: np.ndarray | None = None


def scenario_grid(players: Sequence[tuple[str, float]]) -> list[tuple[str, float, dict]]:
    """Independent questionable players -> joint scenarios.
    players: [(name, p_play)]. Returns [(scenario_name, weight, {name: plays_bool})]."""
    out = [("", 1.0, {})]
    for name, pp in players:
        nxt = []
        for nm, w, st in out:
            nxt.append(((nm + "|" if nm else "") + f"{name}=in", w * pp, {**st, name: True}))
            nxt.append(((nm + "|" if nm else "") + f"{name}=out", w * (1 - pp), {**st, name: False}))
        out = nxt
    return out


def _wvar(x: np.ndarray, w: np.ndarray) -> float:
    mu = np.sum(w * x) / np.sum(w)
    return float(np.sum(w * (x - mu) ** 2) / np.sum(w))


def mix_availability_scenarios(scenarios: Sequence[Scenario], sport: str = "NFL",
                               spread_home: float | None = None, total_line: float | None = None) -> MixtureResult:
    """Mixture over availability scenarios.

    Score variables: law of total variance, Var(Y) = E[Var(Y|S)] + Var(E[Y|S]).
    Market probabilities: mixture p = sum_s w_s p_s; between-scenario variance sum_s w_s (p_s - p)^2;
    within-scenario aleatoric variance sum_s w_s p_s (1 - p_s); total = within + between = p (1 - p).
    Probabilities are no-push conditional win probabilities.
    """
    w = np.array([s.weight for s in scenarios], float)
    if len(scenarios) == 0 or np.any(w < 0) or abs(w.sum() - 1.0) > 1e-9:
        raise ValueError("Scenario weights must be non-negative and sum to 1")
    scores = {}
    for var in ("margin", "total", "home", "away"):
        means, withins = [], []
        for s in scenarios:
            y = {"margin": s.home_scores - s.away_scores, "total": s.home_scores + s.away_scores,
                 "home": s.home_scores, "away": s.away_scores}[var].astype(float)
            means.append(y.mean())
            withins.append(y.var())
        means, withins = np.array(means), np.array(withins)
        mu = float(np.sum(w * means))
        within = float(np.sum(w * withins))
        between = float(np.sum(w * (means - mu) ** 2))
        scores[var] = {"mean": mu, "var": VarianceSplit(within + between, within, between)}

    probs = {}
    market_fns = {"ml_home": lambda s: settle_moneyline(s.home_scores, s.away_scores, sport, "home").p_cond}
    if spread_home is not None:
        market_fns["spread_home"] = lambda s: settle_spread(s.home_scores, s.away_scores, spread_home, "home").p_cond
    if total_line is not None:
        market_fns["over"] = lambda s: settle_total(s.home_scores, s.away_scores, total_line, "over").p_cond
    for key, fn in market_fns.items():
        ps = np.array([fn(s) for s in scenarios])
        p = float(np.sum(w * ps))
        between = float(np.sum(w * (ps - p) ** 2))
        within = float(np.sum(w * ps * (1 - ps)))
        probs[key] = {"p": p, "var_between": between, "aleatoric_within": within, "total": within + between,
                      "by_scenario": {s.name: float(v) for s, v in zip(scenarios, ps)}}

    pooled_w = np.concatenate([np.full(len(s.home_scores), s.weight / len(s.home_scores)) for s in scenarios])
    return MixtureResult({s.name: s.weight for s in scenarios}, scores, probs,
                         np.concatenate([s.home_scores for s in scenarios]),
                         np.concatenate([s.away_scores for s in scenarios]), pooled_w)


def two_scenario_mixture(p_play: float, p_in: float, p_out: float) -> float:
    """p_play * P_in + (1 - p_play) * P_out."""
    return p_play * p_in + (1.0 - p_play) * p_out


# ---------------------------------------------------------------------------
# Predictive uncertainty and sizing
# ---------------------------------------------------------------------------
def data_quality_variance(Q: float, age: float, age_ref: float, missing_injury: bool, n: float, k: float,
                          v_dq: float = 4.0, v_stale: float = 1.0, v_inj: float = 2.0, v_small: float = 2.0) -> float:
    """Spec 3.7 data-quality penalty (starting priors on the NFL margin-points scale)."""
    return (v_dq * (1.0 - Q) ** 2 + v_stale * min(1.0, age / age_ref) ** 2
            + v_inj * (1.0 if missing_injury else 0.0) + v_small * k / (n + k))


def epistemic_variance(member_values: Sequence[float], weights: Sequence[float] | None = None,
                       param_var: float = 0.0) -> float:
    v = np.asarray(member_values, float)
    w = np.full(len(v), 1 / len(v)) if weights is None else np.asarray(weights, float)
    w = w / w.sum()
    bar = float(np.sum(w * v))
    return float(np.sum(w * (v - bar) ** 2)) + float(param_var)


@dataclass
class VarianceDecomposition:
    aleatoric: float
    epistemic: float
    data_quality: float

    @property
    def total(self) -> float:
        return self.aleatoric + self.epistemic + self.data_quality

    @property
    def estimation(self) -> float:
        """Uncertainty about the projection (epistemic + data quality), used for Kelly shrinkage."""
        return self.epistemic + self.data_quality


def predictive_variance(aleatoric: float, epistemic: float, data_quality: float) -> VarianceDecomposition:
    return VarianceDecomposition(float(aleatoric), float(epistemic), float(data_quality))


def probability_aleatoric(p: float) -> float:
    return p * (1.0 - p)


def conservative_probability(p: float, var_estimation: float, z: float = 1.0) -> float:
    return float(min(max(p - z * math.sqrt(max(var_estimation, 0.0)), 1e-6), 1 - 1e-6))


@dataclass
class KellyResult:
    full_kelly: float
    shrink_factor: float
    shrunk_kelly: float
    after_agreement: float
    after_fraction: float
    stake: float
    edge: float
    capped_by: str | None


def push_aware_kelly(p_win: float, p_loss: float, decimal_odds: float) -> float:
    """f* = (b P_win - P_loss) / (b (P_win + P_loss))."""
    b = decimal_odds - 1.0
    if p_win + p_loss <= 0 or b <= 0:
        return 0.0
    return max(0.0, (b * p_win - p_loss) / (b * (p_win + p_loss)))


def agreement_haircut(v_epi: float, v0: float = 0.0025) -> float:
    return 1.0 / (1.0 + max(v_epi, 0.0) / v0)


def uncertainty_kelly(p_win: float, p_push: float, p_loss: float, decimal_odds: float, var_p: float,
                      c: float = 1.0, h_agree: float = 1.0, kappa: float = 0.25, cap_bet: float = 0.010,
                      cap_game_remaining: float | None = None, cap_day_remaining: float | None = None,
                      suspect: bool = False) -> KellyResult:
    """Uncertainty-shrunk push-aware fractional Kelly with caps (spec 3.8).

    edge e = p_cond - 1/d. shrink = 1 / (1 + c Var(p) / e^2). Stake 0 if e <= 0 or suspect.
    """
    b = decimal_odds - 1.0
    denom = p_win + p_loss
    p_cond = p_win / denom if denom > 0 else 0.0
    e = p_cond - 1.0 / decimal_odds
    f_star = push_aware_kelly(p_win, p_loss, decimal_odds)
    if suspect or e <= 0 or f_star <= 0:
        return KellyResult(f_star, 0.0, 0.0, 0.0, 0.0, 0.0, e, "no_edge_or_suspect")
    shrink = 1.0 / (1.0 + c * max(var_p, 0.0) / (e * e))
    f_unc = f_star * shrink
    f_ag = f_unc * h_agree
    f_fr = kappa * f_ag
    stake, capped = f_fr, None
    for cap, name in ((cap_bet, "per_bet"), (cap_game_remaining, "per_game"), (cap_day_remaining, "per_day")):
        if cap is not None and stake > cap:
            stake, capped = max(cap, 0.0), name
    return KellyResult(f_star, shrink, f_unc, f_ag, f_fr, stake, e, capped)


def apply_exposure_caps(stakes: Sequence[float], game_ids: Sequence[str], cap_game: float = 0.015,
                        cap_day: float = 0.05) -> list[float]:
    """Scale stakes proportionally within each game to the per-game cap, then across the day to the day cap."""
    s = np.array(stakes, float)
    g = np.asarray(game_ids)
    for gid in np.unique(g):
        m = g == gid
        tot = s[m].sum()
        if tot > cap_game:
            s[m] *= cap_game / tot
    tot = s.sum()
    if tot > cap_day:
        s *= cap_day / tot
    return s.tolist()


__all__ = [
    "GameInput", "SimResult", "simulate_game", "seed_for_game", "evaluate_markets", "evaluate_simulation",
    "settle_moneyline", "settle_spread", "settle_total", "OutcomeProb", "MarketEvaluation", "score_summary",
    "Scenario", "MixtureResult", "mix_availability_scenarios", "scenario_grid", "two_scenario_mixture",
    "VarianceDecomposition", "predictive_variance", "data_quality_variance", "epistemic_variance",
    "probability_aleatoric", "conservative_probability", "KellyResult", "uncertainty_kelly", "push_aware_kelly",
    "agreement_haircut", "apply_exposure_caps", "nfl_margin_pmf", "nba_margin_pmf", "nb_pmf",
    "decimal_to_american", "american_to_decimal", "fair_decimal_push_aware",
    "attach_simulation", "extract_questionable_stars", "data_quality_prob_variance",
    "nhl_full_to_reg_means", "randomized_pit_coverage", "market_estimation_variance", "conservative_ev_push",
]


# ---------------------------------------------------------------------------
# V2.3 Production Integration Helpers (Projection, Scenarios, Uncertainty, Kelly)
# ---------------------------------------------------------------------------
import time as _time
from typing import Any as _Any

_QUANTILE_PROBS = [0.05, 0.10, 0.25, 0.50, 0.75, 0.90, 0.95]

_POS_FALLBACK_IMPACT: dict[str, dict[str, float]] = {
    "NFL": {"QB": 5.5, "WR": 1.4, "OT": 1.3, "T": 1.3, "EDGE": 1.2, "DE": 1.2, "CB": 1.1, "TE": 0.9, "RB": 0.8},
    "NBA": {"PG": 2.2, "SG": 2.0, "SF": 2.0, "PF": 2.0, "C": 2.2, "G": 2.0, "F": 2.0},
    "NHL": {"G": 0.35, "C": 0.22, "LW": 0.18, "RW": 0.18, "D": 0.18},
    "MLB": {"SP": 0.55, "P": 0.35, "C": 0.22, "SS": 0.22, "CF": 0.22, "1B": 0.22, "3B": 0.22, "OF": 0.20, "DH": 0.22},
}

_IMPACT_THRESHOLD: dict[str, float] = {"NFL": 1.1, "NBA": 1.5, "NHL": 0.20, "MLB": 0.30}
_TOTAL_SHARE_OF_IMPACT: dict[str, float] = {"NFL": 0.45, "NBA": 0.40, "NHL": 0.50, "MLB": 0.50}


def _quantile_bundle(arr: np.ndarray) -> dict[str, float]:
    """Return quantiles matching both V2.4 dashboard contract (q05..q95) and V2.3 p10..p90."""
    x = np.asarray(arr, dtype=float)
    vals = np.quantile(x, _QUANTILE_PROBS)
    q05, q10, q25, q50, q75, q90, q95 = [round(float(v), 3) for v in vals]
    return {
        "mean": round(float(x.mean()), 3),
        "sd": round(float(x.std()), 3),
        "q05": q05, "q10": q10, "q25": q25, "q50": q50, "q75": q75, "q90": q90, "q95": q95,
        "p10": q10, "p25": q25, "p50": q50, "p75": q75, "p90": q90,
    }


def _status_miss_prob(status: str | None) -> float:
    s = (status or "").strip().lower()
    if not s:
        return 0.0
    if "doubt" in s:
        return 0.75
    if "question" in s or "day-to-day" in s or "gtd" in s or "game-time" in s:
        return 0.50
    if "prob" in s:
        return 0.15
    if "out" in s or "ir" in s or "injured reserve" in s or "susp" in s:
        return 1.0
    return 0.0


def _pos_off_def_split(sport: str, pos: str, impact_pts: float) -> tuple[float, float]:
    """Split a player's net margin impact into (off_impact, def_impact) using position priors.

    off_impact > 0 means player adds points scored; def_impact > 0 means player suppresses opponent points.
    Margin impact = off_impact + def_impact; Total impact = off_impact - def_impact.
    """
    p = (pos or "").upper()
    sp = sport.upper()
    if sp == "NFL":
        if p in ("QB", "WR", "RB", "TE", "OT", "OG", "C", "OL"):
            off_share = 0.85
        elif p in ("EDGE", "DE", "DT", "DL", "LB", "CB", "S", "DB"):
            off_share = 0.15
        else:
            off_share = 0.55
    elif sp == "NHL":
        if p in ("G", "GOALIE"):
            off_share = 0.05
        elif p in ("D", "LD", "RD"):
            off_share = 0.35
        else:
            off_share = 0.65
    elif sp == "MLB":
        if p in ("SP", "RP", "P"):
            off_share = 0.05
        else:
            off_share = 0.80
    else:  # NBA
        if p in ("PG", "SG", "G"):
            off_share = 0.65
        elif p in ("C",):
            off_share = 0.45
        else:
            off_share = 0.58
    return round(impact_pts * off_share, 3), round(impact_pts * (1.0 - off_share), 3)


def extract_questionable_stars(
    game: _Any,
    proj: _Any,
    ctx: _Any | None = None,
    *,
    max_players: int = 2,
) -> list[dict[str, _Any]]:
    """Extract high-impact Questionable / Doubtful / Day-To-Day players for scenario mixtures.

    V2.5 fixes (Priority 2):
      * Tracks baked_in_base so fallback ctx.injuries players never double-count applied_pts.
      * Preserves individual off_impact / def_impact when available (or position-specific split).
      * Accounts for ensemble Model-A weight when computing effective scenario shifts.
    """
    sport = str(getattr(game, "sport", getattr(proj, "sport", "nfl"))).upper()
    threshold = _IMPACT_THRESHOLD.get(sport, 1.5)
    candidates: list[dict[str, _Any]] = []
    seen: set[tuple[str, str]] = set()
    priced: set[tuple[str, str]] = set()

    home_abbr = getattr(getattr(game, "home", None), "abbr", "") or ""
    away_abbr = getattr(getattr(game, "away", None), "abbr", "") or ""

    adj = getattr(proj, "adjustments", None) or {}
    # Ensemble Model A weight (if blended with Elo Model B, injury adjustments were only in Model A)
    ens_meta = adj.get("ensemble") or {}
    w_model_a = 1.0
    if isinstance(ens_meta, dict) and ens_meta:
        ml_meta = ens_meta.get("ml") or ens_meta.get("spread") or {}
        ws = ml_meta.get("weights")
        if isinstance(ws, (list, tuple)) and len(ws) >= 1 and ws[0] is not None:
            w_model_a = max(0.0, min(1.0, float(ws[0])))
    if sport in ("nfl", "nhl") and (adj.get("internal_weight_research") or {}).get("hurt_elo_margin") is not None: w_model_a = 1.0      # both halves already count these players

    for side_key, team_abbr, is_home in (
        ("home_injury_details", home_abbr, True),
        ("away_injury_details", away_abbr, False),
    ):
        for det in (adj.get(side_key) or []):
            # The model already priced this player, however small his effect. Never add him again below at a generic value.
            priced.add((team_abbr, str(det.get("player") or "").strip().lower()))
            mp = float(det.get("miss_prob") or _status_miss_prob(det.get("status")))
            if not (0.20 <= mp <= 0.85):
                continue
            base_imp = float(det.get("base_impact") or 0.0) * float(det.get("baked_mult", 1.0))
            if base_imp < threshold:
                continue
            name = str(det.get("player") or "").strip()
            if not name:
                continue
            key = (team_abbr, name.lower())
            if key in seen:
                continue
            seen.add(key)
            pos = str(det.get("position") or "").upper()
            if det.get("off_impact") is not None and det.get("def_impact") is not None:
                off_imp = float(det["off_impact"])
                def_imp = float(det["def_impact"])
            else:
                off_imp, def_imp = _pos_off_def_split(sport, pos, base_imp)
            # Model A already subtracted applied_pts; blended projection has w_model_a * applied_pts baked in
            raw_applied = float(det.get("applied_pts", base_imp * mp))
            candidates.append({
                "player": name,
                "team": team_abbr,
                "is_home": is_home,
                "status": str(det.get("status") or "Questionable"),
                "p_out": round(mp, 3),
                "p_play": round(1.0 - mp, 3),
                "impact_pts": round(base_imp * w_model_a, 3),
                "off_impact": round(off_imp * w_model_a, 3),
                "def_impact": round(def_imp * w_model_a, 3),
                "applied_pts": round(raw_applied * w_model_a, 3),
                "baked_in_base": True,
                "ensemble_weight": round(w_model_a, 4),
            })

    inj_map = getattr(ctx, "injuries", None) or {}
    pos_map = _POS_FALLBACK_IMPACT.get(sport, {})
    for team_abbr, is_home in ((home_abbr, True), (away_abbr, False)):
        for item in (inj_map.get(team_abbr) or []):
            status = str(item.get("status") or "")
            mp = _status_miss_prob(status)
            if not (0.20 <= mp <= 0.85):
                continue
            name = str(item.get("player") or item.get("name") or "").strip()
            if not name:
                continue
            key = (team_abbr, name.lower())
            if key in seen or key in priced:
                continue
            pos = str(item.get("position") or "").upper()
            imp = float(item.get("impact_pts") or pos_map.get(pos, 0.0))
            if imp < threshold:
                continue
            seen.add(key)
            if item.get("off_impact") is not None and item.get("def_impact") is not None:
                off_imp = float(item["off_impact"])
                def_imp = float(item["def_impact"])
            else:
                off_imp, def_imp = _pos_off_def_split(sport, pos, imp)
            # Fallback ctx.injuries players were NOT baked into Model A's injury_details unless explicitly flagged
            baked = bool(item.get("baked_in_base", False))
            raw_applied = float(item.get("applied_pts", imp * mp)) if baked else 0.0
            candidates.append({
                "player": name,
                "team": team_abbr,
                "is_home": is_home,
                "status": status or "Questionable",
                "p_out": round(mp, 3),
                "p_play": round(1.0 - mp, 3),
                "impact_pts": round(imp * w_model_a, 3),
                "off_impact": round(off_imp * w_model_a, 3),
                "def_impact": round(def_imp * w_model_a, 3),
                "applied_pts": round(raw_applied * w_model_a, 3),
                "baked_in_base": baked,
                "ensemble_weight": round(w_model_a, 4),
            })

    candidates.sort(
        key=lambda c: c["impact_pts"] * math.sqrt(max(c["p_play"] * c["p_out"], 0.0)),
        reverse=True,
    )
    return candidates[:max_players]


def _quantile_bundle(arr: np.ndarray, weights: np.ndarray | None = None) -> dict[str, float]:
    qs = weighted_quantiles(arr.astype(float), weights, [0.05, 0.10, 0.25, 0.50, 0.75, 0.90, 0.95])
    return {
        "q05": round(float(qs[0]), 2),
        "p10": round(float(qs[1]), 2),
        "q10": round(float(qs[1]), 2),
        "p25": round(float(qs[2]), 2),
        "q25": round(float(qs[2]), 2),
        "p50": round(float(qs[3]), 2),
        "q50": round(float(qs[3]), 2),
        "p75": round(float(qs[4]), 2),
        "q75": round(float(qs[4]), 2),
        "p90": round(float(qs[5]), 2),
        "q90": round(float(qs[5]), 2),
        "q95": round(float(qs[6]), 2),
    }


def _game_input_from_projection(
    game: _Any,
    proj: _Any,
    *,
    margin_shift: float = 0.0,
    total_shift: float = 0.0,
    n_sims: int = 25_000,
    model_version: str = MODEL_VERSION,
    seed_suffix: str = "",
) -> GameInput:
    sport = str(getattr(game, "sport", getattr(proj, "sport", "nfl"))).upper()
    gid = f"{getattr(game, 'event_id', getattr(proj, 'event_id', 'game'))}{seed_suffix}"
    pm = float(proj.proj_margin_home or 0.0) + margin_shift
    pt = float(proj.proj_total or (6.0 if sport == "NHL" else 8.5 if sport == "MLB" else 220.0 if sport == "NBA" else 44.0)) + total_shift
    ph = getattr(proj, "proj_home_score", None)
    pa = getattr(proj, "proj_away_score", None)
    if sport in ("NHL", "MLB"):
        if ph is not None and pa is not None:
            mh = max(0.3, float(ph) + 0.5 * (total_shift + margin_shift))
            ma = max(0.3, float(pa) + 0.5 * (total_shift - margin_shift))
        else:
            mh = max(0.3, 0.5 * (pt + pm))
            ma = max(0.3, 0.5 * (pt - pm))
        # These are full-game scores. The simulation plays regulation first, then adds empty-net goals, overtime and extra innings itself,
        # so hand it regulation scores. Without this they were counted twice: +0.24 goals and +0.22 runs a game.
        if sport == "MLB":
            from models.distributions import mlb_game_distribution
            extra = mlb_game_distribution(mh, ma)["mean_total"] - mh - ma
            mh, ma = max(0.3, mh - 0.5 * extra), max(0.3, ma - 0.5 * extra)
        return GameInput(
            sport=sport, game_id=gid, mu_home=mh, mu_away=ma, is_full_game_total=True if sport == "NHL" else None,
            sigma_margin_mult=float(getattr(proj, "sigma_margin_mult", 1.0) or 1.0),
            sigma_total_mult=float(getattr(proj, "sigma_total_mult", 1.0) or 1.0),
            n_sims=n_sims, model_version=model_version,
        )
    return GameInput(
        sport=sport, game_id=gid, proj_margin_home=pm, proj_total=max(1.0, pt),
        sigma_margin_mult=float(getattr(proj, "sigma_margin_mult", 1.0) or 1.0),
        sigma_total_mult=float(getattr(proj, "sigma_total_mult", 1.0) or 1.0),
        n_sims=n_sims, model_version=model_version,
    )


def data_quality_prob_variance(data_quality: dict | None, sport: str, age_minutes: float = 0.0) -> float:
    """Map DataQuality dict to estimation variance on the probability scale."""
    dq = data_quality or {}
    q = min(max(float(dq.get("quality_score", dq.get("completeness", 1.0))), 0.0), 1.0)
    missing_fields = dq.get("missing_fields") or []
    fallbacks = dq.get("fallbacks") or dq.get("fallback_flags") or []
    missing_inj = any("injur" in str(f).lower() for f in missing_fields)
    n_eff = 20.0 if not fallbacks else max(4.0, 20.0 - 4.0 * len(fallbacks))
    v_pts = data_quality_variance(
        Q=q, age=max(0.0, float(age_minutes)), age_ref=120.0,
        missing_injury=missing_inj, n=n_eff, k=2.0,
        v_dq=4.0, v_stale=1.0, v_inj=1.5, v_small=0.5,
    )
    scale = 1.0 / (2.5 * 13.8)
    v_prob = v_pts * (scale ** 2)
    if dq.get("degraded"):
        v_prob *= 1.5
    return float(v_prob)


def _player_scenario_shifts(st: dict[str, _Any], plays: bool) -> tuple[float, float]:
    """Return (margin_shift, total_shift) for one player being in or out.

    Uses individual off_impact / def_impact:
      - Player playing adds (off_impact + def_impact) to team margin and (off_impact - def_impact) to game total
        relative to being out.
      - Backing out applied_pts cleanly prevents double-counting when the base model already priced expected absence.
    """
    sign = 1.0 if st["is_home"] else -1.0
    imp = float(st["impact_pts"])
    applied = float(st["applied_pts"])
    # Ratio of total-scoring delta to net margin impact: (off - def) / (off + def)
    off_imp = float(st.get("off_impact", 0.65 * imp))
    def_imp = float(st.get("def_impact", 0.35 * imp))
    tot_ratio = ((off_imp - def_imp) / imp) if imp > 1e-9 else 0.0
    if plays:
        # Recover whatever expected absence was already subtracted in base projection
        return sign * applied, tot_ratio * applied
    # Remaining impact not yet subtracted in base projection
    rem = imp - applied
    return -sign * rem, -tot_ratio * rem


def attach_simulation(
    game: _Any,
    proj: _Any,
    ctx: _Any | None = None,
    *,
    n_sims: int = 25_000,
    model_version: str | None = None,
) -> SimResult | None:
    """Run joint simulation & weighted scenario mixture, synchronizing proj to active_sim (V2.5 Priority 2)."""
    if not getattr(proj, "is_ready", False):
        return None
    t0 = _time.perf_counter()
    sport = str(getattr(game, "sport", getattr(proj, "sport", "nfl"))).upper()
    mver = model_version or str(getattr(proj, "model_name", "v2.5"))

    # Preserve pre-simulation point estimates for audit transparency
    if isinstance(proj.adjustments, dict) and "pre_sim_projection" not in proj.adjustments:
        proj.adjustments["pre_sim_projection"] = {
            "proj_margin_home": proj.proj_margin_home,
            "proj_total": proj.proj_total,
            "home_win_prob": proj.home_win_prob,
        }

    base_inp = _game_input_from_projection(game, proj, n_sims=n_sims, model_version=mver)
    base_sim = simulate_game(base_inp)
    base_ml = settle_moneyline(base_sim.home_scores, base_sim.away_scores, sport, "home")

    stars = extract_questionable_stars(game, proj, ctx, max_players=2)
    scenarios_out: list[dict[str, _Any]] = []
    scenario_var_between_prob = 0.0
    scenario_var_between_margin = 0.0
    mixture_summary: dict[str, _Any] | None = None
    active_sim: SimResult = base_sim

    if stars:
        n_scen = min(n_sims, 12_000)

        for st in stars:
            d_play_m, d_play_t = _player_scenario_shifts(st, plays=True)
            d_out_m, d_out_t = _player_scenario_shifts(st, plays=False)

            sim_play = simulate_game(_game_input_from_projection(
                game, proj, margin_shift=d_play_m, total_shift=d_play_t,
                n_sims=n_scen, model_version=mver, seed_suffix=f"|{st['player']}=in",
            ))
            sim_out = simulate_game(_game_input_from_projection(
                game, proj, margin_shift=d_out_m, total_shift=d_out_t,
                n_sims=n_scen, model_version=mver, seed_suffix=f"|{st['player']}=out",
            ))
            ml_play = settle_moneyline(sim_play.home_scores, sim_play.away_scores, sport, "home")
            ml_out = settle_moneyline(sim_out.home_scores, sim_out.away_scores, sport, "home")

            plays_block = {
                "proj_margin_home": round(float(sim_play.margin.mean()), 2),
                "proj_total": round(float(sim_play.total.mean()), 2),
                "home_win_prob": round(float(ml_play.p_cond), 4),
                "best_edge": None,
            }
            out_block = {
                "proj_margin_home": round(float(sim_out.margin.mean()), 2),
                "proj_total": round(float(sim_out.total.mean()), 2),
                "home_win_prob": round(float(ml_out.p_cond), 4),
                "best_edge": None,
            }
            p_mix_win = two_scenario_mixture(st["p_play"], ml_play.p_cond, ml_out.p_cond)
            mix_margin = st["p_play"] * plays_block["proj_margin_home"] + st["p_out"] * out_block["proj_margin_home"]
            mix_total = st["p_play"] * plays_block["proj_total"] + st["p_out"] * out_block["proj_total"]
            scenarios_out.append({
                "player": st["player"],
                "team": st["team"],
                "status": st["status"],
                "p_out": st["p_out"],
                "p_play": st["p_play"],
                "impact_pts": st["impact_pts"],
                "off_impact": st["off_impact"],
                "def_impact": st["def_impact"],
                "baked_in_base": st["baked_in_base"],
                "plays": plays_block,
                "out": out_block,
                "star_plays": plays_block,
                "star_out": out_block,
                "base": {
                    "proj_margin_home": round(float(base_sim.margin.mean()), 2),
                    "proj_total": round(float(base_sim.total.mean()), 2),
                    "home_win_prob": round(float(base_ml.p_cond), 4),
                },
                "mixture": {
                    "proj_margin_home": round(mix_margin, 2),
                    "proj_total": round(mix_total, 2),
                    "home_win_prob": round(p_mix_win, 4),
                },
            })

        grid = scenario_grid([(st["player"], st["p_play"]) for st in stars])
        sc_objs: list[Scenario] = []
        for sc_name, sc_w, state in grid:
            dm = 0.0
            dt = 0.0
            for st in stars:
                sm, stot = _player_scenario_shifts(st, plays=bool(state[st["player"]]))
                dm += sm
                dt += stot
            s_res = simulate_game(_game_input_from_projection(
                game, proj, margin_shift=dm, total_shift=dt,
                n_sims=n_scen, model_version=mver, seed_suffix=f"|{sc_name}",
            ))
            sc_objs.append(Scenario(sc_name, sc_w, s_res.home_scores, s_res.away_scores))

        mix = mix_availability_scenarios(sc_objs, sport=sport)
        scenario_var_between_prob = float(mix.probabilities["ml_home"]["var_between"])
        scenario_var_between_margin = float(mix.scores["margin"]["var"].between)

        # V2.5 Priority 2: active_sim IS the weighted scenario mixture!
        active_sim = SimResult(
            sport=sport,
            game_id=base_sim.game_id,
            home_scores=mix.pooled_home,
            away_scores=mix.pooled_away,
            seed=base_sim.seed,
            n_sims=int(len(mix.pooled_home)),
            antithetic=base_sim.antithetic,
            meta={**base_sim.meta, "scenario_mixture": True, "n_scenarios": len(sc_objs)},
            weights=mix.pooled_weights,
        )

        mixture_summary = {
            "weights": {k: round(float(v), 4) for k, v in mix.weights.items()},
            "base": {
                "proj_margin_home": round(float(base_sim.margin.mean()), 2),
                "proj_total": round(float(base_sim.total.mean()), 2),
                "home_win_prob": round(float(base_ml.p_cond), 4),
            },
            "mixture": {
                "proj_margin_home": round(float(mix.scores["margin"]["mean"]), 2),
                "proj_total": round(float(mix.scores["total"]["mean"]), 2),
                "home_win_prob": round(float(mix.probabilities["ml_home"]["p"]), 4),
                "var_between_margin": round(scenario_var_between_margin, 4),
                "var_between_win_prob": round(scenario_var_between_prob, 6),
            },
        }

    # Exact weighted quantiles & summary from active_sim (weighted mixture when stars exist)
    m_q = _quantile_bundle(active_sim.margin, weights=active_sim.weights)
    t_q = _quantile_bundle(active_sim.total, weights=active_sim.weights)
    active_ml = settle_moneyline(active_sim.home_scores, active_sim.away_scores, sport, "home", weights=active_sim.weights)
    summary = score_summary(active_sim.home_scores, active_sim.away_scores, weights=active_sim.weights)

    # V2.5 Priority 2: Guarantee mutual consistency across proj, active_sim, ML, spread, and total!
    active_margin_mean = float(summary["margin"]["mean"])
    active_total_mean = float(summary["total"]["mean"])
    p_home = float(active_ml.p_cond)
    proj.proj_margin_home = round(active_margin_mean, 2)
    proj.proj_total = round(active_total_mean, 2)
    proj.proj_home_score = round(float(summary["home"]["mean"]), 2)
    proj.proj_away_score = round(float(summary["away"]["mean"]), 2)
    proj.home_win_prob = round(p_home, 4)

    ens_all = (getattr(proj, "adjustments", None) or {}).get("ensemble") or {}
    v_epi_ens = float((ens_all.get("ml") or {}).get("v_epi", 0.0) or 0.0)
    v_epi = v_epi_ens + scenario_var_between_prob
    v_dq = data_quality_prob_variance(getattr(proj, "data_quality", None), sport)
    v_ale = probability_aleatoric(p_home)
    vd = predictive_variance(v_ale, v_epi, v_dq)

    sd_est = math.sqrt(max(vd.estimation, 0.0))
    z80 = 1.2815515655446004
    ci80 = [
        round(min(max(p_home - z80 * sd_est, 0.001), 0.999), 4),
        round(min(max(p_home + z80 * sd_est, 0.001), 0.999), 4),
    ]

    runtime_ms = round((_time.perf_counter() - t0) * 1000.0, 2)

    uncertainty_payload = {
        "source": "v2_3_simulation",
        "engine_version": "v2.5",
        "margin_home": m_q,
        "total": t_q,
        "home_win_prob_ci80": ci80,
        "v_aleatoric": round(vd.aleatoric, 6),
        "v_epistemic": round(vd.epistemic, 6),
        "v_data_quality": round(vd.data_quality, 6),
        "v_total": round(vd.total, 6),
        "v_estimation": round(vd.estimation, 6),
        "sd_estimation": round(sd_est, 5),
        "n_sims": int(active_sim.n_sims),
        "runtime_ms": runtime_ms,
        "corr_home_away": round(float(summary["corr_home_away"]), 4),
        "corr_margin_total": round(float(summary["corr_margin_total"]), 4),
        "scenario_mixture_active": bool(stars),
    }
    sim_payload = {
        "n_sims": int(active_sim.n_sims),
        "seed": int(active_sim.seed),
        "antithetic": bool(active_sim.antithetic),
        "runtime_ms": runtime_ms,
        "sim_home_win_prob": round(p_home, 4),
        "market_independent_prob": {
            "ml_home": round(p_home, 6),
            "ml_away": round(1.0 - p_home, 6),
            "ml_push": round(float(active_ml.p_push), 6),
        },
        "sim_ml_mc_se": round(float(active_ml.mc_se), 5),
        "margin_quantiles": m_q,
        "total_quantiles": t_q,
        "scenario_mixture_active": bool(stars),
        "scenario_mixture": mixture_summary,
    }

    proj.uncertainty = uncertainty_payload
    proj.scenarios = scenarios_out
    proj.simulation = sim_payload
    if isinstance(proj.adjustments, dict):
        proj.adjustments["v23_uncertainty"] = uncertainty_payload
        proj.adjustments["v23_scenarios"] = scenarios_out
        proj.adjustments["v23_simulation"] = sim_payload
    setattr(proj, "_sim_result", active_sim)
    return active_sim


# ---------------------------------------------------------------------------
# V2.5 Wave 2: Randomized-PIT Discrete Coverage & Per-Market Estimation Variance
# ---------------------------------------------------------------------------
def randomized_pit_coverage(
    actuals: Sequence[float],
    sim_draws: Sequence[np.ndarray],
    levels: Sequence[float] = (0.50, 0.80),
    seed: int = 42,
) -> dict[str, _Any]:
    """Evaluate discrete/continuous prediction interval calibration via Randomized PIT.

    For each game i with actual y_i and simulated draws S_i:
      U_i = P(S_i < y_i) + V_i * P(S_i == y_i),  V_i ~ Uniform(0, 1).
    Under a calibrated distribution, U_i ~ Uniform(0, 1) so central level L covers L exactly.
    Also reports inclusive quantile coverage alongside exact discrete nominal mass.
    """
    n = len(actuals)
    if n == 0:
        return {"n": 0, "levels": {}}
    rng = np.random.default_rng(seed)
    v = rng.uniform(0.0, 1.0, size=n)
    u = np.empty(n, dtype=float)
    out_levels: dict[str, dict[str, float]] = {}

    for i, (y, s) in enumerate(zip(actuals, sim_draws)):
        arr = np.asarray(s, dtype=float)
        u[i] = float(np.mean(arr < y) + v[i] * np.mean(arr == y))

    for lv in levels:
        lo_q = 0.5 * (1.0 - lv)
        hi_q = 1.0 - lo_q
        pit_cov = float(np.mean((u >= lo_q) & (u <= hi_q)))
        inc_hits = []
        nom_masses = []
        for y, s in zip(actuals, sim_draws):
            arr = np.asarray(s, dtype=float)
            ql, qh = float(np.quantile(arr, lo_q)), float(np.quantile(arr, hi_q))
            inc_hits.append(1.0 if (ql <= y <= qh) else 0.0)
            nom_masses.append(float(np.mean((arr >= ql) & (arr <= qh))))
        out_levels[f"{int(round(lv * 100))}%"] = {
            "target": round(lv, 4),
            "randomized_pit_coverage": round(pit_cov, 4),
            "inclusive_coverage": round(float(np.mean(inc_hits)), 4),
            "discrete_nominal_mass": round(float(np.mean(nom_masses)), 4),
        }
    return {
        "n": n,
        "pit_mean": round(float(np.mean(u)), 4),
        "pit_sd": round(float(np.std(u)), 4),
        "levels": out_levels,
    }


def _norm_pdf(z: float) -> float:
    return math.exp(-0.5 * z * z) / math.sqrt(2.0 * math.pi)


def market_estimation_variance(
    sport: str,
    market: str,
    proj_margin: float,
    proj_total: float,
    line: float | None = None,
    *,
    v_epi: float = 0.0,
    sigma2_param_margin: float | None = None,
    sigma2_param_total: float | None = None,
    sigma2_dq_score: float = 0.0,
    v_scen: float = 0.0,
    sigma_margin_mult: float = 1.0,
    sigma_total_mult: float = 1.0,
) -> dict[str, float]:
    """Compute per-market probability estimation variance Var(p_hat_k) (Priority 10).

    Strictly separates predictive event variance (sigma_event^2, used for intervals only)
    from probability estimation variance:
      Var(p_hat_k) = V_epi_k + V_param_k + V_dq_k + V_scen_k.

    Uses analytical Delta-method for continuous sports (NFL/NBA) and exact PMF finite
    differences for count sports (NHL/MLB) or NFL key numbers.
    """
    sp = sport.upper()
    mkt = market.lower()
    pri = PRIORS.get(sp, PRIORS["NFL"])

    # Default parameter estimation variances (rating shrinkage uncertainty in score units^2)
    default_param_m = {"NFL": 0.35, "NBA": 0.45, "NHL": 0.015, "MLB": 0.025}.get(sp, 0.35)
    default_param_t = {"NFL": 0.45, "NBA": 0.60, "NHL": 0.020, "MLB": 0.035}.get(sp, 0.45)
    s2_pm = default_param_m if sigma2_param_margin is None else max(0.0, float(sigma2_param_margin))
    s2_pt = default_param_t if sigma2_param_total is None else max(0.0, float(sigma2_param_total))
    s2_dq = max(0.0, float(sigma2_dq_score))

    if sp in ("NFL", "NBA"):
        sig_m = float(pri.get("sigma_margin", 13.5)) * sigma_margin_mult
        sig_t = float(pri.get("sigma_total", 13.5)) * sigma_total_mult
        if mkt == "moneyline":
            dp_dmu = _norm_pdf(proj_margin / max(sig_m, 1e-6)) / max(sig_m, 1e-6)
            s2_param_use = s2_pm
        elif mkt == "spread":
            s_h = 0.0 if line is None else float(line)
            dp_dmu = _norm_pdf((proj_margin + s_h) / max(sig_m, 1e-6)) / max(sig_m, 1e-6)
            s2_param_use = s2_pm
        else:  # total
            u = proj_total if line is None else float(line)
            dp_dmu = _norm_pdf((u - proj_total) / max(sig_t, 1e-6)) / max(sig_t, 1e-6)
            s2_param_use = s2_pt
    else:
        # Count sports (NHL / MLB): finite-difference sensitivity on count-sport PMF
        delta = 0.05
        alpha = float(pri.get("nb_dispersion_alpha", 100000.0 if sp == "NHL" else 4.0))
        kmax = int(pri.get("team_goal_truncation", pri.get("team_run_truncation", 20)))

        def _count_prob(m_val: float, t_val: float) -> float:
            mh = max(0.35, 0.5 * (t_val + m_val))
            ma = max(0.35, 0.5 * (t_val - m_val))
            ph = nb_pmf(mh, alpha, kmax)
            pa = nb_pmf(ma, alpha, kmax)
            joint = np.outer(ph, pa)
            ks = np.arange(kmax + 1)
            M = ks[:, None] - ks[None, :]
            T = ks[:, None] + ks[None, :]
            if mkt == "moneyline":
                p_w = float(joint[M > 0].sum() + 0.52 * joint[M == 0].sum())
                return p_w
            if mkt == "spread":
                s_h = -1.5 if line is None else float(line)
                return float(joint[(M + s_h) > 0].sum())
            u = proj_total if line is None else float(line)
            return float(joint[T > u].sum())

        if mkt in ("moneyline", "spread"):
            dp_dmu = (_count_prob(proj_margin + delta, proj_total) - _count_prob(proj_margin - delta, proj_total)) / (2.0 * delta)
            s2_param_use = s2_pm
        else:
            dp_dmu = (_count_prob(proj_margin, proj_total + delta) - _count_prob(proj_margin, proj_total - delta)) / (2.0 * delta)
            s2_param_use = s2_pt

    sens2 = dp_dmu * dp_dmu
    v_param = sens2 * s2_param_use
    v_dq = sens2 * s2_dq
    v_ep = max(0.0, float(v_epi))
    v_sc = max(0.0, float(v_scen))
    var_p = v_ep + v_param + v_dq + v_sc
    return {
        "var_p": round(var_p, 8),
        "v_epi": round(v_ep, 8),
        "v_param": round(v_param, 8),
        "v_dq": round(v_dq, 8),
        "v_scen": round(v_sc, 8),
        "dp_dmu": round(dp_dmu, 6),
    }


def conservative_ev_push(
    p_win: float,
    p_push: float,
    p_loss: float,
    decimal_odds: float,
    var_p: float,
    z: float = 1.0,
) -> dict[str, float]:
    """Conservative push-aware EV using lower probability bound p_cons = p_cond - z * sqrt(var_p)."""
    denom = max(1e-9, p_win + p_loss)
    p_cond = p_win / denom
    se = math.sqrt(max(0.0, float(var_p)))
    p_cons = min(max(p_cond - z * se, 1e-6), 1.0 - 1e-6)
    active = max(0.0, 1.0 - max(0.0, p_push))
    p_w_cons = p_cons * active
    p_l_cons = (1.0 - p_cons) * active
    b = decimal_odds - 1.0
    ev_cons = p_w_cons * b - p_l_cons
    return {
        "p_cons": round(p_cons, 6),
        "ev_conservative": round(ev_cons, 6),
        "se_p": round(se, 6),
    }
