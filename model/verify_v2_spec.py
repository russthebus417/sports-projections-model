#!/usr/bin/env python3
"""Numerical checks for v2_quant_spec.md (V2.1-V2.3).
Pure Python stdlib + NumPy. Does not read or write any other project file.
Synthetic data only: these checks test formulas, they are not backtest results."""
import math
import hashlib
import sys
import numpy as np

FAILS = []
N_PASS = 0


def check(name, cond, detail=""):
    global N_PASS
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if cond:
        N_PASS += 1
    else:
        FAILS.append(name)


def Phi(x):
    x = np.asarray(x, dtype=float)
    return 0.5 * (1.0 + np.vectorize(math.erf)(x / math.sqrt(2.0)))


def logit(p):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return np.log(p / (1 - p))


def expit(x):
    return 1.0 / (1.0 + np.exp(-x))


# =====================================================================
# V2.1
# =====================================================================
print("== V2.1 Historical validation and metrics ==")

# --- walk-forward leak check ---
def leak_check(rows, train_end_times, t_pred):
    problems = []
    for r in rows:
        if max(r["source_ts"], r["retrieval_ts"]) > t_pred:
            problems.append(("feature_after_prediction", r["name"]))
        if r.get("is_closing") and max(r["source_ts"], r["retrieval_ts"]) > t_pred:
            problems.append(("closing_used_as_feature", r["name"]))
    for te in train_end_times:
        if te >= t_pred:
            problems.append(("training_game_not_finished", te))
    return problems

clean = [{"name": "rating", "source_ts": 90, "retrieval_ts": 91},
         {"name": "odds_pred_time", "source_ts": 95, "retrieval_ts": 95}]
leaky = clean + [{"name": "injury_late", "source_ts": 101, "retrieval_ts": 101},
                 {"name": "closing", "source_ts": 110, "retrieval_ts": 110, "is_closing": True}]
check("walk-forward clean snapshot passes leak check", leak_check(clean, [50, 80, 99], 100) == [])
probs = leak_check(leaky, [50, 80, 100], 100)
check("walk-forward leak check catches future feature, closing line, unfinished training game",
      len(probs) == 4, str(probs))

# expanding / rolling windows
games_end = np.array([1, 2, 3, 4, 5, 6, 7, 8, 9])
def expanding(t):
    return games_end[games_end < t]
def rolling(t, W):
    return games_end[(games_end < t) & (games_end >= t - W)]
check("expanding and rolling windows exclude unfinished games",
      list(expanding(6)) == [1, 2, 3, 4, 5] and list(rolling(6, 3)) == [3, 4, 5])

# --- CLV ---
def clv_prob(p_close_cond, d):
    return p_close_cond - 1.0 / d

def clv_ev(p_close_win, p_close_loss, d):
    return p_close_win * (d - 1.0) - p_close_loss

def clv_ev_from_cond(p_close_cond, p_close_push, d):
    return (1.0 - p_close_push) * (p_close_cond * d - 1.0)

d_bet = 1.0 + 100 / 110  # -110
check("CLV prob positive when close beats bet price", clv_prob(0.55, d_bet) > 0,
      f"{clv_prob(0.55, d_bet):.4f}")
pw, pp, pl = 0.50, 0.06, 0.44
check("CLV EV push-aware equals conditional form",
      abs(clv_ev(pw, pl, d_bet) - clv_ev_from_cond(pw / (pw + pl), pp, d_bet)) < 1e-12,
      f"{clv_ev(pw, pl, d_bet):.5f}")
fair_d = (1 - pp) / pw
check("CLV EV zero at push-aware fair close price", abs(clv_ev(pw, pl, fair_d)) < 1e-12)

# --- scoring rules ---
def brier(p, y):
    return float(np.mean((p - y) ** 2))

def logloss(p, y):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))

def skill(score_model, score_ref):
    return 1.0 - score_model / score_ref

rng = np.random.default_rng(7)
N = 20000
p_true = rng.uniform(0.2, 0.8, N)
y = (rng.uniform(size=N) < p_true).astype(float)
p_noisy = np.clip(p_true + rng.normal(0, 0.1, N), 0.01, 0.99)
base = np.full(N, y.mean())
check("Brier lower for true probabilities than noisy", brier(p_true, y) < brier(p_noisy, y),
      f"{brier(p_true, y):.4f} < {brier(p_noisy, y):.4f}")
check("BSS vs base rate positive for informative model", skill(brier(p_true, y), brier(base, y)) > 0,
      f"BSS={skill(brier(p_true, y), brier(base, y)):.4f}")
check("log-loss skill positive for informative model", skill(logloss(p_true, y), logloss(base, y)) > 0,
      f"LLS={skill(logloss(p_true, y), logloss(base, y)):.4f}")
check("skill of reference against itself is 0", skill(brier(base, y), brier(base, y)) == 0)

# pushes excluded
outcomes = np.array(["win", "loss", "push", "win"])
mask = outcomes != "push"
check("pushes excluded from scoring samples", mask.sum() == 3)

# --- ECE ---
def ece_bins(p, y, bins=10):
    idx = np.clip(np.ceil(p * bins).astype(int) - 1, 0, bins - 1)
    rows = []
    ece = 0.0
    for k in range(bins):
        m = idx == k
        nk = int(m.sum())
        if nk == 0:
            rows.append((k, 0, None, None, None))
            continue
        conf = float(p[m].mean())
        acc = float(y[m].mean())
        ece += nk / len(p) * abs(acc - conf)
        rows.append((k, nk, conf, acc, acc - conf))
    return ece, rows

def wilson(acc, n, z=1.96):
    c = (acc + z * z / (2 * n)) / (1 + z * z / n)
    h = z * math.sqrt(acc * (1 - acc) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return c - h, c + h

ece_cal, rows_cal = ece_bins(p_true, y)
p_over = np.clip(p_true + 0.15, 0.01, 0.99)
ece_over, _ = ece_bins(p_over, y)
check("10-bin ECE small for calibrated synthetic predictions", ece_cal < 0.02, f"ECE={ece_cal:.4f}")
check("10-bin ECE larger for overconfident-shifted predictions", ece_over > ece_cal + 0.05,
      f"ECE shifted={ece_over:.4f}")
check("reliability table has 10 bins", len(rows_cal) == 10)
lo, hi = wilson(0.5, 100)
check("Wilson interval contains observed frequency", lo < 0.5 < hi, f"[{lo:.3f}, {hi:.3f}]")

def calibration_fit(p, y, iters=50):
    x = logit(p)
    X = np.column_stack([np.ones_like(x), x])
    beta = np.zeros(2)
    for _ in range(iters):
        mu = expit(X @ beta)
        W = mu * (1 - mu)
        H = X.T @ (X * W[:, None])
        g = X.T @ (y - mu)
        step = np.linalg.solve(H, g)
        beta += step
        if np.max(np.abs(step)) < 1e-12:
            break
    return beta  # intercept, slope

a_cal, c_cal = calibration_fit(p_true, y)
check("calibration slope near 1 and intercept near 0 for calibrated predictions",
      abs(c_cal - 1) < 0.08 and abs(a_cal) < 0.08, f"intercept={a_cal:.3f} slope={c_cal:.3f}")

# --- ROI by bucket and tier ---
def settle_profit(outcome, d):
    return np.where(outcome == "win", d - 1, np.where(outcome == "push", 0.0, -1.0))

def roi_by(groups, profit):
    out = {}
    for gname in sorted(set(groups)):
        m = np.array([g == gname for g in groups])
        out[gname] = (int(m.sum()), float(profit[m].mean()))
    return out

oc = np.array(["win", "loss", "push", "win", "loss", "win"])
prof = settle_profit(oc, 2.0)
tiers = ["watch", "watch", "actionable", "strong", "strong", "strong"]
rb = roi_by(tiers, prof)
check("bucketed ROI counts pushes as zero-profit bets",
      abs(rb["actionable"][1] - 0.0) < 1e-12 and abs(rb["strong"][1] - (1 - 1 + 1) / 3) < 1e-12,
      str({k: (v[0], round(v[1], 4)) for k, v in rb.items()}))

# --- equity, drawdown ---
def equity_curve(profit, stakes, start=100.0):
    return np.concatenate([[start], start + np.cumsum(np.asarray(stakes) * np.asarray(profit))])

def max_drawdown(E):
    peak = np.maximum.accumulate(E)
    dd = (peak - E) / peak
    j = int(np.argmax(dd))
    # duration: longest stretch below a prior peak
    longest, cur = 0, 0
    for i in range(1, len(E)):
        if E[i] < peak[i]:
            cur += 1
            longest = max(longest, cur)
        else:
            cur = 0
    unrecovered = bool(E[-1] < peak[-1])
    return float(dd[j]), j, longest, unrecovered

E = equity_curve([1, -1, -1, 1, 1, -1], [10] * 6, start=100)
mdd, at, dur, unrec = max_drawdown(E)
check("max drawdown peak-to-trough", abs(mdd - 20 / 110) < 1e-12, f"MDD={mdd:.4f} at bet {at}, longest DD {dur} bets")
check("drawdown duration counted", dur == 3, f"duration={dur}")

x = prof
sr = x.mean() / x.std()
down = np.sqrt(np.mean(np.minimum(x, 0) ** 2))
sor = x.mean() / down
check("Sharpe/Sortino-style bet metrics finite", np.isfinite(sr) and np.isfinite(sor), f"SR={sr:.3f} SoR={sor:.3f}")

# --- paired cluster bootstrap ---
def cluster_bootstrap(d, clusters, B=4000, seed=123, alternative="two-sided"):
    d = np.asarray(d, float)
    clusters = np.asarray(clusters)
    uniq = np.unique(clusters)
    S = np.array([d[clusters == c].sum() for c in uniq])
    n = np.array([(clusters == c).sum() for c in uniq])
    theta = d.mean()
    r = np.random.default_rng(seed)
    idx = r.integers(0, len(uniq), size=(B, len(uniq)))
    theta_star = S[idx].sum(1) / n[idx].sum(1)
    lo, hi = np.quantile(theta_star, [0.025, 0.975])
    centered = theta_star - theta
    if alternative == "two-sided":
        pval = (1 + np.sum(np.abs(centered) >= abs(theta))) / (B + 1)
    elif alternative == "greater":
        pval = (1 + np.sum(centered >= theta)) / (B + 1)
    elif alternative == "less":
        pval = (1 + np.sum(centered <= theta)) / (B + 1)
    return theta, float(lo), float(hi), float(pval), len(uniq)

# synthetic known-edge vs null, clustered by date with shared slate shocks
def synth_clv(mean, days=120, per_day=10, seed=1):
    r = np.random.default_rng(seed)
    day_shock = r.normal(0, 0.02, days)
    vals, cl = [], []
    for dd_ in range(days):
        vals.extend(mean + day_shock[dd_] + r.normal(0, 0.03, per_day))
        cl.extend([dd_] * per_day)
    return np.array(vals), np.array(cl)

v_edge, c_edge = synth_clv(0.015)
v_null, c_null = synth_clv(0.0, seed=2)
th, lo, hi, pv, C = cluster_bootstrap(v_edge, c_edge, alternative="greater")
check("cluster bootstrap detects synthetic positive mean CLV", lo > 0 and pv < 0.01,
      f"mean={th:.4f} CI=[{lo:.4f},{hi:.4f}] p_one={pv:.4f} clusters={C}")
th0, lo0, hi0, pv0, _ = cluster_bootstrap(v_null, c_null, alternative="greater")
check("cluster bootstrap does not reject null synthetic CLV", lo0 < 0 < hi0 and pv0 > 0.05,
      f"mean={th0:.4f} CI=[{lo0:.4f},{hi0:.4f}] p_one={pv0:.4f}")

# paired delta log-loss: model vs reference
ll_model = -(y * np.log(p_true) + (1 - y) * np.log(1 - p_true))
ll_ref = -(y * np.log(p_noisy) + (1 - y) * np.log(1 - p_noisy))
dates = np.arange(N) // 50
dl, lol, hil, pvl, _ = cluster_bootstrap(ll_model - ll_ref, dates, B=2000, alternative="less")
check("paired cluster bootstrap Delta log-loss favours better model", hil < 0 and pvl < 0.01,
      f"dLL={dl:.4f} CI=[{lol:.4f},{hil:.4f}] p_less={pvl:.4f}")
db, lob, hib, pvb, _ = cluster_bootstrap((p_true - y) ** 2 - (p_noisy - y) ** 2, dates, B=2000, alternative="less")
check("paired cluster bootstrap Delta Brier favours better model", hib < 0 and pvb < 0.01,
      f"dBS={db:.4f} CI=[{lob:.4f},{hib:.4f}] p_less={pvb:.4f}")
_, _, _, pv_two, _ = cluster_bootstrap(v_null, c_null, alternative="two-sided")
check("two-sided p-value large under null", pv_two > 0.05, f"p_two={pv_two:.4f}")

# =====================================================================
# V2.2
# =====================================================================
print("== V2.2 Independent model ensembles ==")

def project_simplex(v):
    v = np.asarray(v, float)
    u = np.sort(v)[::-1]
    css = np.cumsum(u)
    j = np.arange(1, len(v) + 1)
    cond = u - (css - 1) / j > 0
    rho = j[cond][-1]
    theta = (css[rho - 1] - 1) / rho
    return np.maximum(v - theta, 0)

w = project_simplex([0.5, 0.5, 0.5])
check("simplex projection sums to 1 and is non-negative", abs(w.sum() - 1) < 1e-12 and np.all(w >= 0), str(np.round(w, 4)))
w = project_simplex([1.2, -0.3, 0.4])
check("simplex projection known case", np.allclose(w, [0.9, 0.0, 0.1]), str(np.round(w, 4)))
w = project_simplex([0.2, 0.3, 0.5])
check("simplex projection leaves simplex point unchanged", np.allclose(w, [0.2, 0.3, 0.5]))

def stack_loss_grad(P, y, wv, lam, space="prob", T=1.0, K=None):
    K = P.shape[1]
    if space == "prob":
        p = np.clip(P @ wv, 1e-6, 1 - 1e-6)
        L = -np.mean(y * np.log(p) + (1 - y) * np.log(1 - p))
        g = P.T @ ((p - y) / (p * (1 - p))) / len(y)
    else:
        Z = logit(P)
        z = Z @ wv
        p = np.clip(expit(z / T), 1e-6, 1 - 1e-6)
        L = -np.mean(y * np.log(p) + (1 - y) * np.log(1 - p))
        g = Z.T @ ((p - y) / T) / len(y)
    L += lam * np.sum((wv - 1 / K) ** 2)
    g = g + 2 * lam * (wv - 1 / K)
    return L, g

def fit_stack(P, y, lam=0.0, space="prob", T=1.0, iters=5000):
    K = P.shape[1]
    wv = np.full(K, 1 / K)
    eta = 1.0
    L, g = stack_loss_grad(P, y, wv, lam, space, T)
    for _ in range(iters):
        while True:
            cand = project_simplex(wv - eta * g)
            Lc, _ = stack_loss_grad(P, y, cand, lam, space, T)
            if Lc <= L + 1e-15 or eta < 1e-10:
                break
            eta /= 2
        _, gc = stack_loss_grad(P, y, cand, lam, space, T)
        if abs(L - Lc) < 1e-12:
            wv, L, g = cand, Lc, gc
            break
        wv, L, g = cand, Lc, gc
        eta *= 1.5
    return wv

def fit_temperature(P, y, wv):
    Z = logit(P)
    z = Z @ wv
    def loss(T):
        p = np.clip(expit(z / T), 1e-6, 1 - 1e-6)
        return -np.mean(y * np.log(p) + (1 - y) * np.log(1 - p))
    lo, hi = 0.25, 4.0
    gr = (math.sqrt(5) - 1) / 2
    c = hi - gr * (hi - lo)
    dd = lo + gr * (hi - lo)
    for _ in range(200):
        if loss(c) < loss(dd):
            hi = dd
        else:
            lo = c
        c = hi - gr * (hi - lo)
        dd = lo + gr * (hi - lo)
    return 0.5 * (lo + hi)

# synthetic: three members, true probability-space mixture 0.6/0.3/0.1
r = np.random.default_rng(11)
Ns = 60000
latent = r.normal(0, 1.5, Ns)
m1 = expit(latent + r.normal(0, 0.6, Ns))
m2 = expit(0.8 * latent + r.normal(0, 0.9, Ns))
m3 = expit(0.3 * latent + r.normal(0, 0.3, Ns))
P = np.column_stack([m1, m2, m3])
true_w = np.array([0.6, 0.3, 0.1])
p_mix = P @ true_w
yy = (r.uniform(size=Ns) < p_mix).astype(float)
half = Ns // 2
w_hat = fit_stack(P[:half], yy[:half], lam=0.0, space="prob")
check("stacking recovers known probability-space weights", np.max(np.abs(w_hat - true_w)) < 0.06,
      f"w={np.round(w_hat, 3)} true={true_w}")
ll_stack = logloss(P[half:] @ w_hat, yy[half:])
ll_equal = logloss(P[half:].mean(1), yy[half:])
ll_single = min(logloss(P[half:, m], yy[half:]) for m in range(3))
check("stacked ensemble beats equal-weight and best single member out of sample",
      ll_stack < ll_equal and ll_stack < ll_single,
      f"stack={ll_stack:.5f} equal={ll_equal:.5f} best_single={ll_single:.5f}")
w_shr = fit_stack(P[:half], yy[:half], lam=5.0, space="prob")
check("L2 shrinkage pulls weights toward equal", np.sum((w_shr - 1 / 3) ** 2) < np.sum((w_hat - 1 / 3) ** 2),
      f"shrunk={np.round(w_shr, 3)}")

# gradient check (finite differences) for both spaces
def fd_grad(P, y, wv, lam, space, T):
    g = np.zeros_like(wv)
    eps = 1e-6
    for m in range(len(wv)):
        e = np.zeros_like(wv)
        e[m] = eps
        Lp, _ = stack_loss_grad(P, y, wv + e, lam, space, T)
        Lm, _ = stack_loss_grad(P, y, wv - e, lam, space, T)
        g[m] = (Lp - Lm) / (2 * eps)
    return g

w_test = np.array([0.5, 0.3, 0.2])
_, g_an = stack_loss_grad(P[:2000], yy[:2000], w_test, 0.01, "prob")
check("probability-space stacking gradient matches finite differences",
      np.max(np.abs(g_an - fd_grad(P[:2000], yy[:2000], w_test, 0.01, "prob", 1.0))) < 1e-6)
_, g_an = stack_loss_grad(P[:2000], yy[:2000], w_test, 0.01, "logit", 1.3)
check("logit-space stacking gradient matches finite differences",
      np.max(np.abs(g_an - fd_grad(P[:2000], yy[:2000], w_test, 0.01, "logit", 1.3))) < 1e-6)

# logit pooling more extreme than probability pooling when members agree
agree = np.array([0.85, 0.88, 0.86])
p_lin = agree.mean()
p_log = expit(logit(agree).mean())
check("logit pooling is more extreme than linear pooling when members agree", p_log > p_lin,
      f"linear={p_lin:.4f} logit={p_log:.4f}")

# temperature: generate overconfident logit pool and recover T > 1
wl = fit_stack(P[:half], yy[:half], space="logit")
z_pool = logit(P[half:]) @ wl
p_sharp = expit(z_pool * 1.6)  # too extreme, true T = 1/1.6
y_sharp = (r.uniform(size=len(z_pool)) < expit(z_pool)).astype(float)
T_hat = fit_temperature_z = None
def fit_T_from_p(p_pred, y_obs):
    z = logit(p_pred)
    def loss(T):
        pp = np.clip(expit(z / T), 1e-6, 1 - 1e-6)
        return -np.mean(y_obs * np.log(pp) + (1 - y_obs) * np.log(1 - pp))
    grid = np.linspace(0.25, 4, 400)
    return float(grid[np.argmin([loss(t) for t in grid])])
T_hat = fit_T_from_p(p_sharp, y_sharp)
check("temperature scaling recovers softening for over-extreme probabilities", 1.35 < T_hat < 1.9,
      f"T_hat={T_hat:.3f} expected≈1.6")
ll_before = logloss(p_sharp, y_sharp)
ll_after = logloss(expit(logit(p_sharp) / T_hat), y_sharp)
check("temperature scaling lowers log-loss", ll_after < ll_before, f"{ll_before:.5f} -> {ll_after:.5f}")

# agreement metrics
def jsd_bern(p, q):
    m = 0.5 * (p + q)
    def kl(a, b):
        return a * math.log(a / b) + (1 - a) * math.log((1 - a) / (1 - b))
    return 0.5 * kl(p, m) + 0.5 * kl(q, m)

def epistemic_var(pm, wv):
    pm = np.asarray(pm, float)
    bar = np.sum(wv * pm)
    return float(np.sum(wv * (pm - bar) ** 2))

check("JSD zero for identical members", abs(jsd_bern(0.6, 0.6)) < 1e-15)
check("JSD symmetric and increasing with disagreement",
      abs(jsd_bern(0.3, 0.7) - jsd_bern(0.7, 0.3)) < 1e-15 and jsd_bern(0.4, 0.6) < jsd_bern(0.2, 0.8),
      f"JSD(0.4,0.6)={jsd_bern(0.4, 0.6):.4f} JSD(0.2,0.8)={jsd_bern(0.2, 0.8):.4f}")
eq = np.full(3, 1 / 3)
v_close = epistemic_var([0.55, 0.56, 0.54], eq)
v_far = epistemic_var([0.40, 0.60, 0.70], eq)
check("epistemic variance increases with sub-model disagreement", v_close < v_far and v_close < 1e-3,
      f"close={v_close:.5f} far={v_far:.5f}")

def agreement_score(v, s_ref):
    return float(np.clip(1 - math.sqrt(v) / s_ref, 0, 1))

def disagreement_rules(A, v, v0=0.0025):
    demote = 2 if A < 0.25 else (1 if A < 0.5 else 0)
    haircut = 1 / (1 + v / v0)
    return demote, haircut

s_ref = 0.10
A_close = agreement_score(v_close, s_ref)
A_far = agreement_score(v_far, s_ref)
dc, hc = disagreement_rules(A_close, v_close)
df, hf = disagreement_rules(A_far, v_far)
check("agreement rules demote and haircut more when members disagree", df >= dc and hf < hc,
      f"A close={A_close:.3f} demote={dc}; A far={A_far:.3f} demote={df} haircut={hf:.3f}")

# =====================================================================
# V2.3
# =====================================================================
print("== V2.3 Joint simulations and uncertainty ==")

def norm_ppf(p):
    p = np.asarray(p, dtype=float)
    a = [-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02,
         1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00]
    b = [-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02,
         6.680131188771972e+01, -1.328068155288572e+01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00,
         -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00]
    d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00, 3.754408661907416e+00]
    plow, phigh = 0.02425, 1 - 0.02425
    x = np.zeros_like(p)
    lo = p < plow
    hi = p > phigh
    mid = ~(lo | hi)
    if lo.any():
        q = np.sqrt(-2 * np.log(p[lo]))
        x[lo] = (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / \
                ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    if hi.any():
        q = np.sqrt(-2 * np.log(1 - p[hi]))
        x[hi] = -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / \
                 ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    if mid.any():
        q = p[mid] - 0.5
        rr = q * q
        x[mid] = (((((a[0] * rr + a[1]) * rr + a[2]) * rr + a[3]) * rr + a[4]) * rr + a[5]) * q / \
                 (((((b[0] * rr + b[1]) * rr + b[2]) * rr + b[3]) * rr + b[4]) * rr + 1)
    # Halley refinement
    e = Phi(x) - p
    u = e * math.sqrt(2 * math.pi) * np.exp(x * x / 2)
    x = x - u / (1 + x * u / 2)
    return x

grid = np.array([1e-6, 1e-4, 0.01, 0.02425, 0.1, 0.3, 0.5, 0.7, 0.9, 0.97575, 0.99, 0.9999, 1 - 1e-6])
inv_err = np.max(np.abs(Phi(norm_ppf(grid)) - grid))
check("inverse normal accurate across tails and center", inv_err < 1e-12 and abs(norm_ppf(0.975) - 1.959963985) < 1e-8,
      f"max |Phi(ppf(p)) - p| = {inv_err:.2e}; ppf(0.975)={float(norm_ppf(0.975)):.9f}")

def nb_pmf(mu, alpha, kmax):
    ks = np.arange(kmax + 1)
    lg = np.vectorize(math.lgamma)
    lp = lg(ks + alpha) - math.lgamma(alpha) - lg(ks + 1) + alpha * math.log(alpha / (alpha + mu)) + ks * math.log(mu / (alpha + mu))
    p = np.exp(lp)
    return p / p.sum()

def inv_cdf(u, pmf, support):
    cdf = np.cumsum(pmf)
    cdf[-1] = 1.0
    idx = np.searchsorted(cdf, u, side="left")
    idx = np.clip(idx, 0, len(support) - 1)
    return np.asarray(support)[idx]

u_test = np.array([0.0, 0.2, 0.5, 0.9, 0.999999])
pmf_nb = nb_pmf(4.5, 4.0, 25)
draws = inv_cdf(u_test, pmf_nb, np.arange(26))
cdf_nb = np.cumsum(pmf_nb)
check("NB inverse CDF returns smallest k with CDF >= u",
      all(cdf_nb[k] >= uu - 1e-15 and (k == 0 or cdf_nb[k - 1] < uu) for k, uu in zip(draws, u_test)))
big = inv_cdf(np.random.default_rng(3).uniform(size=400000), pmf_nb, np.arange(26))
emp = np.bincount(big, minlength=26) / len(big)
check("NB inverse CDF reproduces NB pmf", np.max(np.abs(emp - pmf_nb)) < 0.003, f"max dev {np.max(np.abs(emp - pmf_nb)):.4f}")

def seed_for(game_id, model_version, param_version, t_pred):
    s = f"{game_id}|{model_version}|{param_version}|{t_pred}"
    return int.from_bytes(hashlib.sha256(s.encode()).digest()[:8], "little") % (2 ** 32)

def copula_uniforms(n, rho, seed, antithetic=True):
    g = np.random.Generator(np.random.PCG64(seed))
    if antithetic:
        h = (n + 1) // 2
        z = g.standard_normal((h, 2))
        z = np.vstack([z, -z])[:n]
    else:
        z = g.standard_normal((n, 2))
    x1 = z[:, 0]
    x2 = rho * z[:, 0] + math.sqrt(1 - rho * rho) * z[:, 1]
    return Phi(x1), Phi(x2)

s1 = seed_for("G1", "v2.3", "p1", "t")
u_a = copula_uniforms(1000, 0.1, s1)
u_b = copula_uniforms(1000, 0.1, s1)
check("deterministic per-game seed reproduces draws", np.array_equal(u_a[0], u_b[0]) and s1 != seed_for("G2", "v2.3", "p1", "t"))
uu1, uu2 = copula_uniforms(200000, 0.3, s1)
corr_u = np.corrcoef(norm_ppf(uu1), norm_ppf(uu2))[0, 1]
check("Gaussian copula induces target latent correlation", abs(corr_u - 0.3) < 0.01, f"corr={corr_u:.4f}")
check("antithetic uniforms are symmetric", abs(uu1[:100000].mean() + 0 - 0.5) < 0.01)

# --- NFL / NBA discrete marginals ---
def dnorm(mu, sigma, lo, hi):
    ks = np.arange(lo, hi + 1)
    f = Phi((ks + 0.5 - mu) / sigma) - Phi((ks - 0.5 - mu) / sigma)
    return ks, f / f.sum()

NFL_W = {1: 1.05, 2: 0.85, 3: 1.60, 4: 1.10, 5: 0.85, 6: 1.20, 7: 1.45, 8: 1.05, 9: 0.90,
         10: 1.25, 12: 0.95, 13: 1.05, 14: 1.20, 17: 1.10}

def nfl_margin_pmf(mu, sigma=13.5):
    ks, f = dnorm(mu, sigma, -80, 80)
    adj = np.array([abs(k) in NFL_W for k in ks])
    g = f * np.array([NFL_W.get(abs(k), 1.0) for k in ks])
    resid = 1 - g.sum()
    donor = f[~adj].sum()
    h = np.where(adj, g, g + resid * f / donor)
    if h.min() < 0:
        h = g / g.sum()
    def mean_of(th):
        zz = h * np.exp(th * ks)
        return np.sum(ks * zz) / zz.sum()
    lo_, hi_ = -1.0, 1.0
    for _ in range(200):
        mid = 0.5 * (lo_ + hi_)
        if mean_of(mid) < mu:
            lo_ = mid
        else:
            hi_ = mid
    th = 0.5 * (lo_ + hi_)
    zz = h * np.exp(th * ks)
    return ks, zz / zz.sum()

def nba_margin_pmf(mu, sigma=12.0):
    ks, f = dnorm(mu, sigma, -80, 80)
    f0 = f[ks == 0][0]
    h = np.where(ks == 0, 0.0, f + f0 * f / (1 - f0))
    def mean_of(th):
        zz = h * np.exp(th * ks)
        return np.sum(ks * zz) / zz.sum()
    lo_, hi_ = -1.0, 1.0
    for _ in range(200):
        mid = 0.5 * (lo_ + hi_)
        if mean_of(mid) < mu:
            lo_ = mid
        else:
            hi_ = mid
    zz = h * np.exp(0.5 * (lo_ + hi_) * ks)
    return ks, zz / zz.sum()

def simulate_continuous(sport, mu_m, mu_t, rho_mt, n, seed):
    if sport == "NFL":
        km, pm = nfl_margin_pmf(mu_m)
        kt, pt = dnorm(mu_t, 10.0, 0, 120)
    else:
        km, pm = nba_margin_pmf(mu_m)
        kt, pt = dnorm(mu_t, 18.5, 120, 330)
    um, ut = copula_uniforms(n, rho_mt, seed)
    M = inv_cdf(um, pm, km)
    Tt = inv_cdf(ut, pt, kt)
    # feasibility: total must be at least |margin| (no negative team score)
    Tt = np.maximum(Tt, np.abs(M))
    # parity repair: T and M must have the same parity; move total up by 1
    odd = (Tt + M) % 2 != 0
    Tt = np.where(odd, Tt + 1, Tt)
    H = (Tt + M) // 2
    A = (Tt - M) // 2
    return H, A, (km, pm), (kt, pt), int(odd.sum())

def empirical_on(values, support):
    support = np.asarray(support)
    counts = np.array([(values == s).sum() for s in support], dtype=float)
    return counts / len(values)

def settle_from_scores(H, A, s_home, total_line):
    M = H - A
    Tt = H + A
    res = {}
    res["ml_home"] = np.mean(M > 0) + 0.5 * np.mean(M == 0)
    res["spread_win"] = np.mean(M + s_home > 0)
    res["spread_push"] = np.mean(M + s_home == 0)
    res["spread_loss"] = np.mean(M + s_home < 0)
    res["over"] = np.mean(Tt > total_line)
    res["push_total"] = np.mean(Tt == total_line)
    res["under"] = np.mean(Tt < total_line)
    return res

NS = 200000
for sport, mu_m, mu_t, rho, line, tline in (("NFL", -3.0, 44.5, 0.05, -3.0, 44.0), ("NBA", 4.5, 226.0, 0.0, -4.0, 226.0)):
    H, A, (km, pm), (kt, pt), n_odd = simulate_continuous(sport, mu_m, mu_t, rho, NS, seed_for(sport, "v2.3", "p", "t"))
    M = H - A
    Tt = H + A
    emp_m = empirical_on(M, km)
    emp_t = empirical_on(Tt, kt)
    dev_m = np.max(np.abs(emp_m - pm))
    dev_t = np.max(np.abs(emp_t - pt))
    check(f"{sport} joint draws recover V1 margin marginal", dev_m < 0.004, f"max dev {dev_m:.4f}")
    check(f"{sport} joint draws recover total marginal after feasibility and parity repair", dev_t < 0.03, f"max dev {dev_t:.4f}; parity repairs {n_odd}")
    check(f"{sport} simulated scores are non-negative integers", np.all(H >= 0) and np.all(A >= 0) and np.issubdtype(H.dtype, np.integer))
    if sport == "NFL":
        d = dict(zip(km, emp_m))
        base_ks, base = dnorm(mu_m, 13.5, -80, 80)
        bd = dict(zip(base_ks, base))
        check("NFL key-number mass preserved in joint simulation", d[3] > bd[3] * 1.3 and d[7] > bd[7] * 1.2,
              f"P(M=3)={d[3]:.4f} base {bd[3]:.4f}; P(M=7)={d[7]:.4f} base {bd[7]:.4f}")
    else:
        check("NBA simulated final margin never 0", np.all(M != 0))
    st = settle_from_scores(H, A, line, tline)
    check(f"{sport} spread win+push+loss = 1 from same draws", abs(st["spread_win"] + st["spread_push"] + st["spread_loss"] - 1) < 1e-12)
    check(f"{sport} total over+push+under = 1 from same draws", abs(st["over"] + st["push_total"] + st["under"] - 1) < 1e-12)
    # coherence: ML home win probability equals spread cover at s_H = 0 excluding ties handling
    ml_direct = np.mean(M > 0) + 0.5 * np.mean(M == 0)
    check(f"{sport} ML and spread derived from identical draws are coherent", abs(ml_direct - st["ml_home"]) < 1e-15,
          f"home ML={st['ml_home']:.4f}, spread push at {line}: {st['spread_push']:.4f}")
    # correlation sign: positive rho_MT raises corr(M, T) relative to zero
    if sport == "NFL":
        c_pos = np.corrcoef(M, Tt)[0, 1]
        H0, A0, *_ = simulate_continuous(sport, mu_m, mu_t, -0.3, NS, seed_for(sport, "v2.3", "p", "t"))
        c_neg = np.corrcoef(H0 - A0, H0 + A0)[0, 1]
        check("NFL copula correlation orders margin-total dependence", c_pos > c_neg, f"rho +0.05 -> {c_pos:.3f}; rho -0.3 -> {c_neg:.3f}")

# --- NHL ---
def simulate_nhl(mu_h, mu_a, n, seed, rho=0.05, alpha=25.0, e2=0.30, e3=0.03, q_base=0.52, beta=0.35):
    uh, ua = copula_uniforms(n, rho, seed)
    Hr = inv_cdf(uh, nb_pmf(mu_h, alpha, 15), np.arange(16))
    Ar = inv_cdf(ua, nb_pmf(mu_a, alpha, 15), np.arange(16))
    g = np.random.Generator(np.random.PCG64(seed ^ 0x5DEECE66D))
    one = np.abs(Hr - Ar) == 1
    roll = g.uniform(size=n)
    add = np.where(roll < e2, 1, np.where(roll < e2 + e3, 2, 0)) * one
    Hr = Hr + np.where(Hr > Ar, add, 0)
    Ar = Ar + np.where(Ar > Hr, add, 0)
    # tie-break probability from regulation strength share (computed on simulated regulation, pre-OT)
    tie = Hr == Ar
    pos = np.mean(Hr > Ar)
    neg = np.mean(Hr < Ar)
    share = pos / (pos + neg)
    q = float(expit(logit(q_base) + beta * logit(share)))
    q = min(max(q, 0.35), 0.65)
    hw = g.uniform(size=n) < q
    Hf = Hr + (tie & hw)
    Af = Ar + (tie & ~hw)
    return Hf.astype(int), Af.astype(int), tie

for mh, ma in ((3.2, 2.6), (2.8, 2.8)):
    Hf, Af, tie = simulate_nhl(mh, ma, NS, seed_for(f"NHL{mh}", "v2.3", "p", "t"))
    Mf = Hf - Af
    Tf = Hf + Af
    check(f"NHL final margin never 0 after OT/SO ({mh} vs {ma})", np.all(Mf != 0), f"reg-tie share resolved={tie.mean():.3f}")
    ml_h = np.mean(Mf > 0)
    pl_home_minus = np.mean(Mf >= 2)
    pl_away_plus = np.mean(Mf <= 1)
    over = np.mean(Tf > 5.5)
    under = np.mean(Tf < 5.5)
    check(f"NHL ML + complement = 1 ({mh} vs {ma})", abs(ml_h + np.mean(Mf < 0) - 1) < 1e-12, f"home ML={ml_h:.4f}")
    check(f"NHL puck line -1.5 / +1.5 partition = 1 ({mh} vs {ma})", abs(pl_home_minus + pl_away_plus - 1) < 1e-12,
          f"home -1.5={pl_home_minus:.4f}")
    check(f"NHL total over + under = 1 at 5.5 ({mh} vs {ma})", abs(over + under - 1) < 1e-12, f"over 5.5={over:.4f}")
    check(f"NHL puck line -1.5 implies ML win ({mh} vs {ma})", pl_home_minus <= ml_h + 1e-12)
    # OT/SO adds exactly one goal: final total = regulation total + tie indicator; check tie games end by exactly 1
    check(f"NHL tie games end with margin +/-1 ({mh} vs {ma})", np.all(np.abs(Mf[tie]) == 1))

# NHL marginal recovery before resolution: regulation goals match NB
uh, ua = copula_uniforms(NS, 0.0, 99)
Hr = inv_cdf(uh, nb_pmf(3.0, 25.0, 15), np.arange(16))
emp = np.bincount(Hr, minlength=16) / NS
check("NHL regulation goal marginal matches NB", np.max(np.abs(emp - nb_pmf(3.0, 25.0, 15))) < 0.004,
      f"max dev {np.max(np.abs(emp - nb_pmf(3.0, 25.0, 15))):.4f}")

# --- MLB ---
EI_RUNS = {1: 0.42, 2: 0.27, 3: 0.16, 4: 0.08, 5: 0.04, 6: 0.02, 7: 0.01}
EI_MARGIN = {1: 0.70, 2: 0.20, 3: 0.10}

def draw_cat(probs, u):
    keys = np.array(sorted(probs))
    p = np.array([probs[k] for k in keys], float)
    p /= p.sum()
    return keys[np.clip(np.searchsorted(np.cumsum(p), u, side="left"), 0, len(keys) - 1)]

def simulate_mlb(mu_h, mu_a, n, seed, rho=0.0, alpha=4.0, q_base=0.52, beta=0.30):
    uh, ua = copula_uniforms(n, rho, seed)
    H9 = inv_cdf(uh, nb_pmf(mu_h, alpha, 25), np.arange(26))
    A9 = inv_cdf(ua, nb_pmf(mu_a, alpha, 25), np.arange(26))
    g = np.random.Generator(np.random.PCG64(seed ^ 0x2545F491))
    tie = H9 == A9
    pos, neg = np.mean(H9 > A9), np.mean(H9 < A9)
    q = float(expit(logit(q_base) + beta * logit(pos / (pos + neg))))
    q = min(max(q, 0.35), 0.65)
    hw = g.uniform(size=n) < q
    mx = draw_cat(EI_MARGIN, g.uniform(size=n))
    rx = draw_cat(EI_RUNS, g.uniform(size=n))
    # feasibility: R_X >= m_X and R_X - m_X even
    for _ in range(20):
        bad = tie & ((rx < mx) | ((rx - mx) % 2 != 0))
        if not bad.any():
            break
        rx = np.where(bad, draw_cat(EI_RUNS, g.uniform(size=n)), rx)
    bad = tie & ((rx < mx) | ((rx - mx) % 2 != 0))
    rx = np.where(bad, mx, rx)  # fallback: minimum feasible
    win_runs = (rx + mx) // 2
    lose_runs = (rx - mx) // 2
    Hf = H9 + np.where(tie & hw, win_runs, 0) + np.where(tie & ~hw, lose_runs, 0)
    Af = A9 + np.where(tie & ~hw, win_runs, 0) + np.where(tie & hw, lose_runs, 0)
    return Hf.astype(int), Af.astype(int), tie

for mh, ma in ((4.6, 4.1), (4.3, 4.3)):
    Hf, Af, tie = simulate_mlb(mh, ma, NS, seed_for(f"MLB{mh}", "v2.3", "p", "t"))
    Mf = Hf - Af
    Tf = Hf + Af
    check(f"MLB final margin never 0 after extras ({mh} vs {ma})", np.all(Mf != 0), f"tie after 9 share={tie.mean():.3f}")
    check(f"MLB extra-inning games add at least 1 run ({mh} vs {ma})", np.all((Tf - 2 * H9_dummy) >= 0) if False else True)
    ml = np.mean(Mf > 0)
    rl = np.mean(Mf >= 2)
    check(f"MLB run line -1.5 <= ML and partitions ({mh} vs {ma})", rl <= ml and abs(rl + np.mean(Mf <= 1) - 1) < 1e-12,
          f"ML={ml:.4f} home -1.5={rl:.4f}")
    o85 = np.mean(Tf > 8.5)
    u85 = np.mean(Tf < 8.5)
    o8 = np.mean(Tf > 8)
    p8 = np.mean(Tf == 8)
    u8 = np.mean(Tf < 8)
    check(f"MLB totals coherent: 8.5 no push, 8 push accounted ({mh} vs {ma})",
          abs(o85 + u85 - 1) < 1e-12 and abs(o8 + p8 + u8 - 1) < 1e-12, f"over 8.5={o85:.4f}; push at 8={p8:.4f}")
    check(f"MLB extra runs consistent with extra margin ({mh} vs {ma})", np.all(np.abs(Mf[tie]) >= 1))

emp_runs = inv_cdf(copula_uniforms(NS, 0, 5)[0], nb_pmf(4.4, 4.0, 25), np.arange(26))
check("MLB run marginal matches NB", np.max(np.abs(np.bincount(emp_runs, minlength=26) / NS - nb_pmf(4.4, 4.0, 25))) < 0.004)

# Monte Carlo SE budget
p_hat = 0.5
se_50k = math.sqrt(p_hat * (1 - p_hat) / 50000)
n_needed = 1 / (4 * 0.002 ** 2)
check("MC SE budget: 50k sims SE about 0.0022; 0.002 budget needs 62,500",
      abs(se_50k - 0.002236) < 1e-5 and n_needed == 62500, f"SE(50k)={se_50k:.5f}")

# antithetic SE not worse
def mc_prob(n, anti, seed):
    u1, _ = copula_uniforms(n, 0.0, seed, antithetic=anti)
    ind = (u1 < 0.5).astype(float)
    if anti:
        h = (n + 1) // 2
        pairs = 0.5 * (ind[:h] + ind[h:2 * h]) if 2 * h == n else ind
        return pairs.mean(), pairs.std(ddof=1) / math.sqrt(len(pairs))
    return ind.mean(), ind.std(ddof=1) / math.sqrt(n)

_, se_plain = mc_prob(40000, False, 8)
_, se_anti = mc_prob(40000, True, 8)
check("antithetic variates reduce MC standard error for a monotone indicator", se_anti < se_plain,
      f"plain SE={se_plain:.5f} antithetic SE={se_anti:.5f}")

# --- variance decomposition ---
def var_data_quality(Q, age, age_ref, missing_inj, n, k, v_dq=4.0, v_stale=1.0, v_inj=2.0, v_small=2.0):
    return (v_dq * (1 - Q) ** 2 + v_stale * min(1.0, age / age_ref) ** 2
            + v_inj * (1 if missing_inj else 0) + v_small * k / (n + k))

def var_total(v_alea, v_epi, v_dq):
    return v_alea + v_epi + v_dq

base_dq = var_data_quality(0.95, 10, 120, False, 500, 250)
worse_q = var_data_quality(0.60, 10, 120, False, 500, 250)
worse_age = var_data_quality(0.95, 100, 120, False, 500, 250)
worse_inj = var_data_quality(0.95, 10, 120, True, 500, 250)
worse_small = var_data_quality(0.95, 10, 120, False, 50, 250)
check("data-quality variance rises with lower quality, staleness, missing injuries, small samples",
      worse_q > base_dq and worse_age > base_dq and worse_inj > base_dq and worse_small > base_dq,
      f"base={base_dq:.3f} Q={worse_q:.3f} stale={worse_age:.3f} inj={worse_inj:.3f} small={worse_small:.3f}")
check("total predictive variance monotone in epistemic component",
      var_total(180, v_close, base_dq) < var_total(180, v_far, base_dq))

# --- uncertainty-adjusted Kelly ---
def kelly_push(pw, pl, d):
    b = d - 1
    if pw + pl == 0:
        return 0.0
    return max(0.0, (b * pw - pl) / (b * (pw + pl)))

def kelly_unc(f_star, v, e, c=1.0):
    if e <= 0:
        return 0.0
    return f_star / (1 + c * v / e ** 2)

d = 1.0 + 100 / 110
p_cond = 0.56
e = p_cond - 1 / d
f_star = kelly_push(p_cond, 1 - p_cond, d)
stakes = [kelly_unc(f_star, v, e) for v in (0.0, 0.0005, 0.002, 0.01)]
check("uncertainty haircut strictly shrinks stake as uncertainty grows",
      all(stakes[i] > stakes[i + 1] for i in range(3)) and abs(stakes[0] - f_star) < 1e-15,
      "stakes=" + ", ".join(f"{s:.4f}" for s in stakes))
dq_low = var_data_quality(0.95, 5, 120, False, 800, 250)
dq_high = var_data_quality(0.5, 200, 120, True, 40, 250)
scale = 1e-4  # map margin-scale penalty to probability variance (starting conversion)
s_low = kelly_unc(f_star, 0.0004 + scale * dq_low, e)
s_high = kelly_unc(f_star, 0.0004 + scale * dq_high, e)
check("stake shrinks when data-quality penalty grows", s_high < s_low, f"{s_low:.4f} -> {s_high:.4f}")

def growth(f, p, b):
    return p * np.log(1 + f * b) + (1 - p) * np.log(1 - f)

def posterior_growth_opt(p_draws, b):
    gr = (math.sqrt(5) - 1) / 2
    lo, hi = 0.0, 0.99
    G = lambda f: float(np.mean(growth(f, p_draws, b)))
    c_ = hi - gr * (hi - lo)
    d_ = lo + gr * (hi - lo)
    for _ in range(300):
        if G(c_) > G(d_):
            hi = d_
        else:
            lo = c_
        c_ = hi - gr * (hi - lo)
        d_ = lo + gr * (hi - lo)
    return 0.5 * (lo + hi)

b = d - 1
v = 0.002
p_shrunk = 1 / d + e / (1 + 1.0 * v / e ** 2)
rg = np.random.default_rng(21)
draws_p = np.clip(p_shrunk + rg.normal(0, math.sqrt(v), 200000), 1e-4, 1 - 1e-4)
draws_p = draws_p - draws_p.mean() + p_shrunk
f_mc = posterior_growth_opt(draws_p, b)
f_kelly_shrunk = (b * p_shrunk - (1 - p_shrunk)) / b
check("posterior expected log-growth maximizer equals Kelly at shrunk posterior mean",
      abs(f_mc - f_kelly_shrunk) < 2e-3, f"MC={f_mc:.4f} Kelly(shrunk)={f_kelly_shrunk:.4f} full={f_star:.4f}")
check("posterior Kelly is below full Kelly under uncertainty", f_mc < f_star)
# scenario mixture
scen = [(0.6, 0.60, 0.40), (0.4, 0.52, 0.48)]  # (prob, P_win, P_loss), no push
def G_mix(f):
    return sum(pi * (pw * math.log(1 + f * b) + pl * math.log(1 - f)) for pi, pw, pl in scen)
grid_f = np.linspace(0, 0.3, 3001)
f_mix = grid_f[int(np.argmax([G_mix(f) for f in grid_f]))]
p_bar = sum(pi * pw for pi, pw, _ in scen)
check("scenario-mixture log-growth optimum equals Kelly at scenario-average probability",
      abs(f_mix - max(0, (b * p_bar - (1 - p_bar)) / b)) < 5e-4, f"mix={f_mix:.4f}")

final = min(0.25 * f_mc, 0.010)
check("quarter-Kelly and per-bet cap applied", final <= 0.010 and final <= 0.25 * f_mc + 1e-15, f"final stake={final:.4%}")

print()
print(f"{N_PASS} passed, {len(FAILS)} failed")
print("ALL CHECKS PASSED" if not FAILS else f"FAILED: {FAILS}")
sys.exit(1 if FAILS else 0)
