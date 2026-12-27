"""Discrete push-aware scoring distributions, shrinkage, and market-prior anchoring.

Implements quant_spec.md Sections 1 and 3 using quant_defaults.json starting priors.
Pure Python (stdlib math only) for zero-dependency reliability and speed.
"""
from __future__ import annotations

import json
import math
from functools import lru_cache
from math import erf, exp, lgamma, log, sqrt
from pathlib import Path
from typing import Any

import config

DEFAULTS_PATH = config.ROOT / "quant_defaults.json"


@lru_cache(maxsize=1)
def load_quant_defaults() -> dict[str, Any]:
    return json.loads(DEFAULTS_PATH.read_text(encoding="utf-8"))


def clip_prob(p: float) -> float:
    lo, hi = load_quant_defaults()["odds"]["probability_clip"]
    return min(max(float(p), lo), hi)


def Phi(x: float) -> float:
    return 0.5 * (1.0 + erf(x / sqrt(2.0)))


def logit(p: float) -> float:
    p = clip_prob(p)
    return log(p / (1.0 - p))


def expit(x: float) -> float:
    if x >= 0:
        z = exp(-x)
        return 1.0 / (1.0 + z)
    z = exp(x)
    return z / (1.0 + z)


def bisect(fn, lo: float, hi: float, tol: float = 1e-12, max_iter: int = 250) -> float:
    flo = fn(lo)
    for _ in range(max_iter):
        mid = 0.5 * (lo + hi)
        fm = fn(mid)
        if abs(fm) < tol or (hi - lo) < tol:
            return mid
        if (fm > 0) == (flo > 0):
            lo, flo = mid, fm
        else:
            hi = mid
    return 0.5 * (lo + hi)


# ---------------------------------------------------------------------------
# Weighting: Bayesian shrinkage & logit-space market-prior anchoring
# ---------------------------------------------------------------------------

def shrinkage(obs: float, n: float, prior: float, k: float) -> float:
    """Empirical Bayes shrinkage: (n/(n+k))*obs + (k/(n+k))*prior."""
    if n <= 0:
        return prior
    return (n * obs + k * prior) / (n + k)


def market_anchor_logit(
    p_model: float,
    p_market: float,
    sport: str,
    market: str,
    *,
    low_consensus_quality: bool = False,
    late_confirmed_news: bool = False,
    early_season: bool = False,
    weight_override: float | None = None,
) -> tuple[float, float]:
    """Blend model probability with prediction-time market consensus in logit space.

    Returns (p_blended, effective_w).
    """
    ma = load_quant_defaults()["weighting"]["market_anchor"]
    sp_key = sport.upper()
    mkt_key = market if market in ("moneyline", "spread", "total") else "spread"
    w = weight_override if weight_override is not None else ma["model_weight_w"].get(sp_key, {}).get(mkt_key, 0.25)
    if low_consensus_quality:
        w *= ma["low_consensus_quality_multiplier"]
    if late_confirmed_news:
        w *= ma["late_confirmed_news_multiplier"]
    if early_season:
        w *= ma["early_season_multiplier"]
    w = min(max(w, 0.0), ma["max_model_weight"])
    p_blend = expit(w * logit(p_model) + (1.0 - w) * logit(p_market))
    return clip_prob(p_blend), w


# ---------------------------------------------------------------------------
# Core discrete PMF primitives
# ---------------------------------------------------------------------------

def dnorm(mu: float, sigma: float, lo: int, hi: int) -> tuple[list[int], list[float]]:
    ks = list(range(lo, hi + 1))
    sigma = max(float(sigma), 1e-6)
    f = [max(0.0, Phi((k + 0.5 - mu) / sigma) - Phi((k - 0.5 - mu) / sigma)) for k in ks]
    s = sum(f)
    if s <= 0:
        idx = min(max(int(round(mu)) - lo, 0), len(ks) - 1)
        out = [0.0] * len(ks)
        out[idx] = 1.0
        return ks, out
    return ks, [x / s for x in f]


def _exp_tilt_to_mean(ks: list[int], h: list[float], target_mu: float) -> list[float]:
    """Exponentially tilt PMF h over ks so its mean equals target_mu."""
    if not ks:
        return h
    lo_k, hi_k = min(ks), max(ks)
    target = min(max(target_mu, lo_k + 1e-4), hi_k - 1e-4)

    def mean_of(theta: float) -> float:
        mx = max(theta * k for k in ks)
        z = [hi_ * exp(theta * k - mx) for hi_, k in zip(h, ks)]
        Z = sum(z)
        return sum(k * zi for k, zi in zip(ks, z)) / Z

    lo_t, hi_t = -1.0, 1.0
    if mean_of(lo_t) > target:
        lo_t = -3.0
    if mean_of(hi_t) < target:
        hi_t = 3.0
    theta = bisect(lambda t: mean_of(t) - target, lo_t, hi_t, tol=1e-11)
    mx = max(theta * k for k in ks)
    z = [hi_ * exp(theta * k - mx) for hi_, k in zip(h, ks)]
    Z = sum(z)
    return [zi / Z for zi in z]


def nb_pmf(mu: float, alpha: float, kmax: int) -> list[float]:
    mu = max(float(mu), 1e-4)
    alpha = max(float(alpha), 1e-3)
    out = []
    la = log(alpha / (alpha + mu))
    lm = log(mu / (alpha + mu))
    lga = lgamma(alpha)
    for k in range(kmax + 1):
        lp = lgamma(k + alpha) - lga - lgamma(k + 1) + alpha * la + k * lm
        out.append(exp(lp))
    s = sum(out)
    return [x / s for x in out]


def _joint_convolve(ph: list[float], pa: list[float]) -> dict[tuple[int, int], float]:
    return {(h, a): ph[h] * pa[a] for h in range(len(ph)) for a in range(len(pa))}


def _margins_from_joint(J: dict[tuple[int, int], float]) -> dict[int, float]:
    m: dict[int, float] = {}
    for (h, a), pr in J.items():
        m[h - a] = m.get(h - a, 0.0) + pr
    return m


# ---------------------------------------------------------------------------
# Sport distributions
# ---------------------------------------------------------------------------

def nfl_margin_pmf(mu: float, sigma_mult: float = 1.0) -> dict[int, float]:
    cfg = load_quant_defaults()["distributions"]["NFL"]
    sigma = cfg["sigma_margin"] * sigma_mult
    lo, hi = cfg["support_margin"]
    ks, f = dnorm(mu, sigma, lo, hi)
    W = {int(k): float(v) for k, v in cfg["key_margin_weights"].items()}
    adjusted = [abs(k) in W for k in ks]
    g = [fi * W.get(abs(k), 1.0) for k, fi in zip(ks, f)]
    r = 1.0 - sum(g)
    donor = sum(fi for fi, a in zip(f, adjusted) if not a)
    if donor > 0:
        h = [gi if a else gi + r * fi / donor for gi, a, fi in zip(g, adjusted, f)]
    else:
        s = sum(g)
        h = [x / s for x in g]
    if min(h) < 0:
        s = sum(g)
        h = [x / s for x in g]
    p = _exp_tilt_to_mean(ks, h, mu)
    return dict(zip(ks, p))


def nfl_total_pmf(mu: float, sigma_mult: float = 1.0) -> dict[int, float]:
    cfg = load_quant_defaults()["distributions"]["NFL"]
    sigma = cfg["sigma_total"] * sigma_mult
    lo, hi = cfg["support_total"]
    ks, f = dnorm(mu, sigma, lo, hi)
    return dict(zip(ks, f))


def nba_margin_pmf(mu: float, sigma_mult: float = 1.0) -> dict[int, float]:
    cfg = load_quant_defaults()["distributions"]["NBA"]
    sigma = cfg["sigma_margin"] * sigma_mult
    lo, hi = cfg["support_margin"]
    ks, f = dnorm(mu, sigma, lo, hi)
    idx0 = ks.index(0)
    f0 = f[idx0]
    denom = max(1.0 - f0, 1e-12)
    h = [0.0 if k == 0 else fi + f0 * fi / denom for k, fi in zip(ks, f)]
    p = _exp_tilt_to_mean(ks, h, mu)
    return dict(zip(ks, p))


def nba_total_pmf(mu: float, sigma_mult: float = 1.0) -> dict[int, float]:
    cfg = load_quant_defaults()["distributions"]["NBA"]
    sigma = cfg["sigma_total"] * sigma_mult
    lo, hi = cfg["support_total"]
    ks, f = dnorm(mu, sigma, lo, hi)
    return dict(zip(ks, f))


def total_shift(sport: str, mean_total: float) -> float:
    """Runs or goals to add per team so the projected total matches past scoring. Leaves the margin alone."""
    line = (load_quant_defaults().get("calibration") or {}).get("total_line", {}).get(sport.upper())
    if not line:
        return 0.0
    return (line[0] + line[1] * mean_total - mean_total) / 2.0


def total_slope(sport: str) -> float:
    """How much of a one-goal (or one-run) change in the raw total is left after total_shift()."""
    line = (load_quant_defaults().get("calibration") or {}).get("total_line", {}).get(sport.upper())
    return float(line[1]) if line else 1.0


def nhl_game_distribution(mu_home: float, mu_away: float, playoff: bool = False) -> dict[str, Any]:
    """NHL NB regulation convolution + empty-net goal shift + OT/SO tie-break."""
    cfg = load_quant_defaults()["distributions"]["NHL"]
    K = cfg["team_goal_truncation"]
    alpha = cfg["nb_dispersion_alpha"]
    J = _joint_convolve(nb_pmf(mu_home, alpha, K), nb_pmf(mu_away, alpha, K))
    s = sum(J.values())
    J = {k: v / s for k, v in J.items()}

    e2 = cfg["empty_net_1_to_2_fraction"]
    e3 = cfg["empty_net_1_to_3_fraction"]
    J2 = dict(J)
    for (h, a), pr in J.items():
        if abs(h - a) == 1:
            lead_home = h > a
            J2[(h, a)] -= pr * (e2 + e3)
            for frac, add in ((e2, 1), (e3, 2)):
                key = (h + add, a) if lead_home else (h, a + add)
                J2[key] = J2.get(key, 0.0) + pr * frac

    mreg = _margins_from_joint(J2)
    treg_tie: dict[int, float] = {}
    treg_notie: dict[int, float] = {}
    for (h, a), pr in J2.items():
        tgt = treg_tie if h == a else treg_notie
        tgt[h + a] = tgt.get(h + a, 0.0) + pr

    ptie = mreg.get(0, 0.0)
    pos = sum(v for k, v in mreg.items() if k > 0)
    neg = sum(v for k, v in mreg.items() if k < 0)
    pshare = clip_prob(pos / max(pos + neg, 1e-12))
    beta = cfg["tiebreak_strength_beta_playoff"] if playoff else cfg["tiebreak_strength_beta"]
    q = expit(logit(cfg["tiebreak_home_base"]) + beta * logit(pshare))
    q_lo, q_hi = cfg["tiebreak_home_clamp"]
    q = min(max(q, q_lo), q_hi)

    ml_home = clip_prob(pos + ptie * q)
    pF = {m: v for m, v in mreg.items() if m != 0}
    pF[1] = pF.get(1, 0.0) + ptie * q
    pF[-1] = pF.get(-1, 0.0) + ptie * (1.0 - q)

    tF = dict(treg_notie)
    add_g = cfg["ot_or_so_added_goals"]
    for t, pr in treg_tie.items():
        tF[t + add_g] = tF.get(t + add_g, 0.0) + pr

    mean_margin = sum(m * pr for m, pr in pF.items())
    mean_total = sum(t * pr for t, pr in tF.items())
    return {
        "ml_home": ml_home,
        "ptie": ptie,
        "q_home": q,
        "margin_pmf": pF,
        "total_pmf": tF,
        "mean_margin": mean_margin,
        "mean_total": mean_total,
    }


def mlb_game_distribution(mu_home: float, mu_away: float) -> dict[str, Any]:
    """MLB NB 9-inning convolution + Manfred runner extra-innings resolution."""
    cfg = load_quant_defaults()["distributions"]["MLB"]
    K = cfg["team_run_truncation"]
    alpha = cfg["nb_dispersion_alpha"]
    J = _joint_convolve(nb_pmf(mu_home, alpha, K), nb_pmf(mu_away, alpha, K))
    s = sum(J.values())
    J = {k: v / s for k, v in J.items()}

    m9 = _margins_from_joint(J)
    ptie = m9.get(0, 0.0)
    pos = sum(v for k, v in m9.items() if k > 0)
    neg = sum(v for k, v in m9.items() if k < 0)
    pshare = clip_prob(pos / max(pos + neg, 1e-12))
    q = expit(logit(cfg["extra_innings_home_base"]) + cfg["extra_innings_strength_beta"] * logit(pshare))
    q_lo, q_hi = cfg["extra_innings_home_clamp"]
    q = min(max(q, q_lo), q_hi)

    mp = {int(k) if k != "3plus" else 3: float(v) for k, v in cfg["extra_innings_margin_probs"].items()}
    pF = {m: v for m, v in m9.items() if m != 0}
    for j, pj in mp.items():
        pF[j] = pF.get(j, 0.0) + ptie * q * pj
        pF[-j] = pF.get(-j, 0.0) + ptie * (1.0 - q) * pj

    rho_raw = {int(k): float(v) for k, v in cfg["extra_runs_pmf"].items()}
    rs = sum(rho_raw.values())
    rho = {r: v / rs for r, v in rho_raw.items()}

    tF: dict[int, float] = {}
    for (h, a), pr in J.items():
        if h != a:
            tF[h + a] = tF.get(h + a, 0.0) + pr
        else:
            for r, rr in rho.items():
                tF[h + a + r] = tF.get(h + a + r, 0.0) + pr * rr

    ml_home = clip_prob(pos + ptie * q)
    mean_margin = sum(m * pr for m, pr in pF.items())
    mean_total = sum(t * pr for t, pr in tF.items())
    return {
        "ml_home": ml_home,
        "ptie": ptie,
        "q_home": q,
        "margin_pmf": pF,
        "total_pmf": tF,
        "mean_margin": mean_margin,
        "mean_total": mean_total,
    }


# ---------------------------------------------------------------------------
# Settlement helpers (exact win / push / loss)
# ---------------------------------------------------------------------------

def settle_spread(margin_pmf: dict[int, float], spread_home: float) -> tuple[float, float, float]:
    """Return (p_home_win, p_push, p_home_loss) for home spread 'spread_home'.

    Convention: home covers when margin + spread_home > 0.
    """
    win = push = loss = 0.0
    for k, pr in margin_pmf.items():
        v = k + spread_home
        if v > 1e-9:
            win += pr
        elif v < -1e-9:
            loss += pr
        else:
            push += pr
    return win, push, loss


def settle_total(total_pmf: dict[int, float], line: float) -> tuple[float, float, float]:
    """Return (p_over, p_push, p_under) for total line."""
    over = push = under = 0.0
    for t, pr in total_pmf.items():
        v = t - line
        if v > 1e-9:
            over += pr
        elif v < -1e-9:
            under += pr
        else:
            push += pr
    return over, push, under


def settle_moneyline(margin_pmf: dict[int, float], sport: str) -> tuple[float, float, float]:
    """Return (p_home_win, p_tie_push, p_home_loss)."""
    win = sum(pr for k, pr in margin_pmf.items() if k > 0)
    loss = sum(pr for k, pr in margin_pmf.items() if k < 0)
    push = margin_pmf.get(0, 0.0) if sport.lower() == "nfl" else 0.0
    return win, push, loss


def conditional_win_prob(p_win: float, p_loss: float) -> float:
    denom = p_win + p_loss
    if denom <= 0:
        return 0.5
    return clip_prob(p_win / denom)


def game_pmfs(
    sport: str,
    proj_margin_home: float,
    proj_total: float,
    *,
    proj_home_score: float | None = None,
    proj_away_score: float | None = None,
    sigma_margin_mult: float = 1.0,
    sigma_total_mult: float = 1.0,
) -> dict[str, Any]:
    """Build sport-appropriate discrete margin_pmf, total_pmf, and ml_home."""
    sp = sport.lower()
    if sp == "nfl":
        m_pmf = nfl_margin_pmf(proj_margin_home, sigma_mult=sigma_margin_mult)
        t_pmf = nfl_total_pmf(proj_total, sigma_mult=sigma_total_mult)
        w, p, l = settle_moneyline(m_pmf, "nfl")
        return {"margin_pmf": m_pmf, "total_pmf": t_pmf, "ml_home": conditional_win_prob(w, l),
                "ml_wpl": (w, p, l)}
    if sp == "nba":
        m_pmf = nba_margin_pmf(proj_margin_home, sigma_mult=sigma_margin_mult)
        t_pmf = nba_total_pmf(proj_total, sigma_mult=sigma_total_mult)
        w, p, l = settle_moneyline(m_pmf, "nba")
        return {"margin_pmf": m_pmf, "total_pmf": t_pmf, "ml_home": clip_prob(w),
                "ml_wpl": (w, 0.0, l)}
    if sp in ("nhl", "mlb"):
        if proj_home_score is not None and proj_away_score is not None:
            mu_h, mu_a = proj_home_score, proj_away_score
        else:
            mu_h = max(0.5, 0.5 * (proj_total + proj_margin_home))
            mu_a = max(0.5, 0.5 * (proj_total - proj_margin_home))
        d = nhl_game_distribution(mu_h, mu_a) if sp == "nhl" else mlb_game_distribution(mu_h, mu_a)
        return {"margin_pmf": d["margin_pmf"], "total_pmf": d["total_pmf"], "ml_home": d["ml_home"],
                "ml_wpl": (d["ml_home"], 0.0, 1.0 - d["ml_home"])}
    ks, f = dnorm(proj_margin_home, 10.0 * sigma_margin_mult, -60, 60)
    m_pmf = dict(zip(ks, f))
    ks_t, f_t = dnorm(proj_total, 10.0 * sigma_total_mult, 0, 200)
    t_pmf = dict(zip(ks_t, f_t))
    w, p, l = settle_moneyline(m_pmf, sp)
    return {"margin_pmf": m_pmf, "total_pmf": t_pmf, "ml_home": conditional_win_prob(w, l),
            "ml_wpl": (w, p, l)}
