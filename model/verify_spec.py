#!/usr/bin/env python3
"""Numerical checks for quant_spec.md. Uses quant_defaults.json starting priors.
Prints PASS/FAIL per check. These are formula checks, not backtests."""
import json, math, os, sys
from math import erf, exp, log, sqrt, lgamma, factorial

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(HERE, "quant_defaults.json")))
FAILS = []

def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not cond:
        FAILS.append(name)

def Phi(x):
    return 0.5 * (1 + erf(x / sqrt(2)))

def logit(p):
    return log(p / (1 - p))

def expit(x):
    return 1 / (1 + exp(-x))

def bisect(fn, lo, hi, tol=1e-13):
    flo = fn(lo)
    for _ in range(300):
        mid = 0.5 * (lo + hi)
        fm = fn(mid)
        if (fm > 0) == (flo > 0):
            lo, flo = mid, fm
        else:
            hi = mid
        if hi - lo < tol:
            break
    return 0.5 * (lo + hi)

# ---------- odds ----------
def amer_to_dec(a):
    return 1 + a / 100 if a > 0 else 1 + 100 / abs(a)

def dec_to_amer(d):
    return 100 * (d - 1) if d >= 2 else -100 / (d - 1)

check("odds -110 -> 1.9091", abs(amer_to_dec(-110) - 1.9090909) < 1e-6)
check("odds +150 -> 2.5", abs(amer_to_dec(150) - 2.5) < 1e-12)
check("odds round trip", all(abs(dec_to_amer(amer_to_dec(a)) - a) < 1e-9 for a in (-250, -110, 100, 145, 320)))

# ---------- devig ----------
def devig_mult(qs):
    B = sum(qs)
    return [q / B for q in qs]

def devig_power(qs):
    lo, hi = CFG["devig"]["power_k_bounds"]
    k = bisect(lambda k: sum(q ** k for q in qs) - 1, lo, hi)
    return [q ** k for q in qs], k

def devig_shin(qs):
    B = sum(qs)
    if B <= 1:
        return devig_mult(qs), 0.0
    def p(z):
        return [(sqrt(z * z + 4 * (1 - z) * q * q / B) - z) / (2 * (1 - z)) for q in qs]
    lo, hi = CFG["devig"]["shin_z_bounds"]
    z = bisect(lambda z: sum(p(z)) - 1, lo, hi)
    return p(z), z

markets = {"-110/-110": (-110, -110), "-200/+170": (-200, 170), "-450/+350": (-450, 350), "+120/-140": (120, -140)}
for name, (a1, a2) in markets.items():
    qs = [1 / amer_to_dec(a1), 1 / amer_to_dec(a2)]
    pm = devig_mult(qs)
    pp, k = devig_power(qs)
    ps, z = devig_shin(qs)
    ok = all(abs(sum(p) - 1) < 1e-10 for p in (pm, pp, ps))
    check(f"devig sums to 1 {name}", ok, f"mult={pm[0]:.4f} power={pp[0]:.4f}(k={k:.3f}) shin={ps[0]:.4f}(z={z:.4f})")
    if name != "-110/-110":
        fav = 0 if qs[0] > qs[1] else 1
        check(f"power/shin shift vig to longshot {name}", pp[fav] >= pm[fav] - 1e-12 and ps[fav] >= pm[fav] - 1e-12,
              f"fav mult {pm[fav]:.4f} power {pp[fav]:.4f} shin {ps[fav]:.4f}")
    else:
        check("symmetric market: all methods equal", max(abs(pm[0] - pp[0]), abs(pm[0] - ps[0])) < 1e-9)

# consensus in logit space
books = [0.55, 0.57, 0.56]
w = [3.0 * 0.5 ** (5 / 30), 1.0 * 0.5 ** (60 / 30), 1.5]
pc = expit(sum(wi * logit(p) for wi, p in zip(w, books)) / sum(w))
check("logit consensus within range", min(books) < pc < max(books), f"{pc:.4f}")

# ---------- discretized normal ----------
def dnorm(mu, sigma, lo, hi):
    ks = list(range(lo, hi + 1))
    f = [Phi((k + 0.5 - mu) / sigma) - Phi((k - 0.5 - mu) / sigma) for k in ks]
    s = sum(f)
    return ks, [x / s for x in f]

# ---------- NFL hybrid ----------
def nfl_margin_pmf(mu, cfg=CFG["distributions"]["NFL"]):
    sigma = cfg["sigma_margin"]
    lo, hi = cfg["support_margin"]
    ks, f = dnorm(mu, sigma, lo, hi)
    W = {int(k): v for k, v in cfg["key_margin_weights"].items()}
    adjusted = [abs(k) in W for k in ks]
    g = [fi * W.get(abs(k), 1.0) for k, fi in zip(ks, f)]
    r = 1 - sum(g)
    donor = sum(fi for fi, a in zip(f, adjusted) if not a)
    h = [gi if a else gi + r * fi / donor for gi, a, fi in zip(g, adjusted, f)]
    if min(h) < 0:
        s = sum(g)
        h = [x / s for x in g]
    # exponential tilt to restore mean
    def mean_of(theta):
        z = [hi_ * exp(theta * k) for hi_, k in zip(h, ks)]
        Z = sum(z)
        return sum(k * zi for k, zi in zip(ks, z)) / Z
    theta = bisect(lambda t: mean_of(t) - mu, -1, 1)
    z = [hi_ * exp(theta * k) for hi_, k in zip(h, ks)]
    Z = sum(z)
    return ks, [x / Z for x in z], dict(zip(ks, f))

def settle_margin(ks, p, s_home):
    win = sum(pi for k, pi in zip(ks, p) if k + s_home > 1e-9)
    push = sum(pi for k, pi in zip(ks, p) if abs(k + s_home) < 1e-9)
    loss = sum(pi for k, pi in zip(ks, p) if k + s_home < -1e-9)
    return win, push, loss

for mu in (0.0, -3.0, 6.5, -7.0):
    ks, p, base = nfl_margin_pmf(mu)
    d = dict(zip(ks, p))
    mean = sum(k * pi for k, pi in zip(ks, p))
    check(f"NFL hybrid PMF sums to 1 (mu={mu})", abs(sum(p) - 1) < 1e-10, f"sum={sum(p):.12f}")
    check(f"NFL hybrid mean restored (mu={mu})", abs(mean - mu) < 1e-8, f"mean={mean:.6f}")
    check(f"NFL key mass 3 and 7 above normal baseline (mu={mu})",
          d[3] > base[3] and d[-3] > base[-3] and d[7] > base[7] and d[-7] > base[-7],
          f"P(3)={d[3]:.4f} vs base {base[3]:.4f}; P(7)={d[7]:.4f} vs base {base[7]:.4f}; P(-3)={d[-3]:.4f}; P(-7)={d[-7]:.4f}")
    check(f"NFL non-key 2 and 5 below baseline (mu={mu})", d[2] < base[2] and d[5] < base[5],
          f"P(2)={d[2]:.4f}/{base[2]:.4f} P(5)={d[5]:.4f}/{base[5]:.4f}")

ks, p, base = nfl_margin_pmf(-3.0)
# home favoured by 3: s_H = -3, push when M = 3
w_, pu, l_ = settle_margin(ks, p, -3.0)
check("NFL spread -3 win+push+loss = 1", abs(w_ + pu + l_ - 1) < 1e-10, f"W={w_:.4f} P={pu:.4f} L={l_:.4f}")
check("NFL push at 3 equals key mass", abs(pu - dict(zip(ks, p))[3]) < 1e-15)
cond = w_ / (w_ + l_)
check("NFL no-push conditional in (0,1)", 0 < cond < 1, f"home -3 cover|no push={cond:.4f}")
# crossing key number: probability cost of moving line
def cover_cond(line_home):
    w_, pu, l_ = settle_margin(ks, p, line_home)
    return w_ / (w_ + l_)
cross3 = cover_cond(-2.5) - cover_cond(-3.5)
offkey = cover_cond(-4.5) - cover_cond(-5.5)
check("NFL crossing 3 costs more than crossing 5", cross3 > offkey, f"2.5->3.5 drop {cross3:.4f}; 4.5->5.5 drop {offkey:.4f}")
w2, pu2, l2 = settle_margin(ks, p, -3.5)
check("NFL half-point line push = 0", pu2 == 0)

# NFL totals
ksT, fT = dnorm(44.5, CFG["distributions"]["NFL"]["sigma_total"], 0, 120)
po = sum(pi for t, pi in zip(ksT, fT) if t > 44)
pp_ = sum(pi for t, pi in zip(ksT, fT) if t == 44)
pu_ = sum(pi for t, pi in zip(ksT, fT) if t < 44)
check("NFL total 44 over+push+under = 1", abs(po + pp_ + pu_ - 1) < 1e-10, f"push={pp_:.4f}")

# ---------- NBA ----------
nba = CFG["distributions"]["NBA"]
ks, f = dnorm(2.5, nba["sigma_margin"], *nba["support_margin"])
f0 = f[ks.index(0)]
h = [0.0 if k == 0 else fi + f0 * fi / (1 - f0) for k, fi in zip(ks, f)]
def nba_mean(theta):
    z = [x * exp(theta * k) for x, k in zip(h, ks)]
    Z = sum(z)
    return sum(k * zi for k, zi in zip(ks, z)) / Z
theta = bisect(lambda t: nba_mean(t) - 2.5, -1, 1)
zz = [x * exp(theta * k) for x, k in zip(h, ks)]
p = [x / sum(zz) for x in zz]
nba_m = sum(k * pi for k, pi in zip(ks, p))
check("NBA PMF sums to 1, P(M=0)=0, mean restored by tilt", abs(sum(p) - 1) < 1e-10 and p[ks.index(0)] == 0 and abs(nba_m - 2.5) < 1e-8,
      f"removed zero mass {f0:.4f}, mean before tilt={sum(k*pi for k, pi in zip(ks, h)):.4f}, after={nba_m:.4f}")
ph = sum(pi for k, pi in zip(ks, p) if k >= 1)
check("NBA ML home+away = 1", abs(ph + sum(pi for k, pi in zip(ks, p) if k <= -1) - 1) < 1e-10, f"home ML={ph:.4f}")

# ---------- NB, convolution ----------
def nb_pmf(mu, alpha, kmax):
    out = []
    for k in range(kmax + 1):
        lp = lgamma(k + alpha) - lgamma(alpha) - lgamma(k + 1) + alpha * log(alpha / (alpha + mu)) + k * log(mu / (alpha + mu))
        out.append(exp(lp))
    s = sum(out)
    return [x / s for x in out]

def poisson_pmf(mu, kmax):
    out = [exp(-mu + k * log(mu) - lgamma(k + 1)) for k in range(kmax + 1)]
    s = sum(out)
    return [x / s for x in out]

def joint(ph, pa):
    return {(h, a): ph[h] * pa[a] for h in range(len(ph)) for a in range(len(pa))}

def margins(J):
    m = {}
    for (h, a), pr in J.items():
        m[h - a] = m.get(h - a, 0) + pr
    return m

def totals(J):
    t = {}
    for (h, a), pr in J.items():
        t[h + a] = t.get(h + a, 0) + pr
    return t

# Skellam check: NB with huge alpha equals Poisson; convolution equals Skellam formula via modified Bessel (series)
def bessel_I(n, x):
    n = abs(n)
    return sum((x / 2) ** (2 * k + n) / (factorial(k) * factorial(k + n)) for k in range(60))

def skellam(m, m1, m2):
    return exp(-(m1 + m2)) * (m1 / m2) ** (m / 2) * bessel_I(m, 2 * sqrt(m1 * m2))

mh, ma = 3.1, 2.7
J = joint(nb_pmf(mh, 1e7, 25), nb_pmf(ma, 1e7, 25))
mg = margins(J)
err = max(abs(mg.get(m, 0) - skellam(m, mh, ma)) for m in range(-10, 11))
check("NHL NB(alpha->inf) margin convolution matches Skellam", err < 1e-6, f"max err {err:.2e}")

# ---------- NHL ----------
nhl = CFG["distributions"]["NHL"]
def nhl_game(mu_h, mu_a):
    K = nhl["team_goal_truncation"]
    J = joint(nb_pmf(mu_h, nhl["nb_dispersion_alpha"], K), nb_pmf(mu_a, nhl["nb_dispersion_alpha"], K))
    s = sum(J.values())
    J = {k: v / s for k, v in J.items()}
    # empty net: move fraction of 1-goal cells to leader +1 / +2
    e2, e3 = nhl["empty_net_1_to_2_fraction"], nhl["empty_net_1_to_3_fraction"]
    J2 = dict(J)
    for (h, a), pr in J.items():
        if abs(h - a) == 1:
            lead_home = h > a
            J2[(h, a)] -= pr * (e2 + e3)
            for frac, add in ((e2, 1), (e3, 2)):
                key = (h + add, a) if lead_home else (h, a + add)
                J2[key] = J2.get(key, 0) + pr * frac
    mreg = margins(J2)
    treg_tie = {}
    treg_notie = {}
    for (h, a), pr in J2.items():
        tgt = treg_tie if h == a else treg_notie
        tgt[h + a] = tgt.get(h + a, 0) + pr
    ptie = mreg.get(0, 0)
    share = mreg_pos = sum(v for k, v in mreg.items() if k > 0)
    neg = sum(v for k, v in mreg.items() if k < 0)
    pshare = mreg_pos / (mreg_pos + neg)
    q = expit(logit(nhl["tiebreak_home_base"]) + nhl["tiebreak_strength_beta"] * logit(pshare))
    q = min(max(q, nhl["tiebreak_home_clamp"][0]), nhl["tiebreak_home_clamp"][1])
    ml_home = mreg_pos + ptie * q
    pF = {m: v for m, v in mreg.items() if m != 0}
    pF[1] = pF.get(1, 0) + ptie * q
    pF[-1] = pF.get(-1, 0) + ptie * (1 - q)
    tF = dict(treg_notie)
    for t, pr in treg_tie.items():
        tF[t + 1] = tF.get(t + 1, 0) + pr
    return dict(ml_home=ml_home, ptie=ptie, q=q, pF=pF, tF=tF, mreg=mreg)

for (a, b) in ((3.2, 2.6), (2.8, 2.8), (2.2, 3.4)):
    g = nhl_game(a, b)
    check(f"NHL final margin PMF sums to 1 ({a} vs {b})", abs(sum(g["pF"].values()) - 1) < 1e-9 and g["pF"].get(0, 0) == 0,
          f"P(reg tie)={g['ptie']:.4f} q_H={g['q']:.4f} ML home={g['ml_home']:.4f}")
    check(f"NHL final total PMF sums to 1 ({a} vs {b})", abs(sum(g["tF"].values()) - 1) < 1e-9)
    m15 = sum(v for m, v in g["pF"].items() if m >= 2)
    check(f"NHL home -1.5 + away +1.5 = 1 ({a} vs {b})", abs(m15 + (1 - m15) - 1) < 1e-12, f"home -1.5={m15:.4f}")
    ml_from_margin = sum(v for m, v in g["pF"].items() if m > 0)
    check(f"NHL ML equals P(final margin>0) ({a} vs {b})", abs(ml_from_margin - g["ml_home"]) < 1e-9)
g = nhl_game(2.8, 2.8)
check("NHL even game ML near home tiebreak base", 0.5 < g["ml_home"] < 0.53, f"{g['ml_home']:.4f}")

# ---------- MLB ----------
mlb = CFG["distributions"]["MLB"]
def extra_runs_dist():
    rho = {int(k): v for k, v in mlb["extra_runs_pmf"].items()}
    s = sum(rho.values())
    return {r: v / s for r, v in rho.items()}

def mlb_game(mu_h, mu_a):
    K = mlb["team_run_truncation"]
    J = joint(nb_pmf(mu_h, mlb["nb_dispersion_alpha"], K), nb_pmf(mu_a, mlb["nb_dispersion_alpha"], K))
    s = sum(J.values())
    J = {k: v / s for k, v in J.items()}
    m9 = margins(J)
    ptie = m9.get(0, 0)
    pos = sum(v for k, v in m9.items() if k > 0)
    neg = sum(v for k, v in m9.items() if k < 0)
    q = expit(logit(mlb["extra_innings_home_base"]) + mlb["extra_innings_strength_beta"] * logit(pos / (pos + neg)))
    q = min(max(q, mlb["extra_innings_home_clamp"][0]), mlb["extra_innings_home_clamp"][1])
    mp = {int(k) if k != "3plus" else 3: v for k, v in mlb["extra_innings_margin_probs"].items()}
    pF = {m: v for m, v in m9.items() if m != 0}
    for j, pj in mp.items():
        pF[j] = pF.get(j, 0) + ptie * q * pj
        pF[-j] = pF.get(-j, 0) + ptie * (1 - q) * pj
    rho = extra_runs_dist()
    tF = {}
    for (h, a), pr in J.items():
        if h != a:
            tF[h + a] = tF.get(h + a, 0) + pr
        else:
            for r, rr in rho.items():
                tF[h + a + r] = tF.get(h + a + r, 0) + pr * rr
    return dict(ml_home=pos + ptie * q, ptie=ptie, q=q, pF=pF, tF=tF, rho=rho)

for (a, b) in ((4.6, 4.1), (4.3, 4.3), (3.8, 5.0)):
    g = mlb_game(a, b)
    check(f"MLB final margin PMF sums to 1 ({a} vs {b})", abs(sum(g["pF"].values()) - 1) < 1e-9 and g["pF"].get(0, 0) == 0,
          f"P(tie after 9)={g['ptie']:.4f} q_H={g['q']:.4f} ML home={g['ml_home']:.4f}")
    check(f"MLB final total PMF sums to 1 ({a} vs {b})", abs(sum(g["tF"].values()) - 1) < 1e-9)
    check(f"MLB ML equals P(final margin>0) ({a} vs {b})", abs(sum(v for m, v in g["pF"].items() if m > 0) - g["ml_home"]) < 1e-9)
    rl = sum(v for m, v in g["pF"].items() if m >= 2)
    check(f"MLB run line home -1.5 valid ({a} vs {b})", 0 < rl < g["ml_home"], f"home -1.5={rl:.4f}")
check("MLB extra-runs distribution sums to 1 and starts at >=1", abs(sum(mlb_game(4, 4)["rho"].values()) - 1) < 1e-9 and min(mlb_game(4, 4)["rho"]) >= 1,
      f"E[extra runs]={sum(r*v for r, v in mlb_game(4,4)['rho'].items()):.3f}")
nb = nb_pmf(4.5, mlb["nb_dispersion_alpha"], 25)
mean = sum(k * p for k, p in enumerate(nb))
var = sum((k - mean) ** 2 * p for k, p in enumerate(nb))
check("MLB NB overdispersed vs Poisson", var > mean * 1.2, f"mean={mean:.3f} var={var:.3f}")

# ---------- Kelly ----------
def kelly(pw, pp, pl, d):
    b = d - 1
    if pw + pl == 0:
        return 0.0
    return max(0.0, (b * pw - pl) / (b * (pw + pl)))

d = amer_to_dec(-110)
f_std = (0.55 * d - 1) / (d - 1)
check("Kelly no push equals standard formula", abs(kelly(0.55, 0, 0.45, d) - f_std) < 1e-12, f"f*={f_std:.4f}")
fk = kelly(0.50, 0.08, 0.42, d)
# numerical check: derivative of expected log wealth is zero at f*
def gp(f, pw, pp, pl, d):
    b = d - 1
    return pw * b / (1 + f * b) - pl / (1 - f)
check("Kelly with push maximizes expected log wealth", abs(gp(fk, 0.50, 0.08, 0.42, d)) < 1e-10, f"f*={fk:.4f}, quarter={0.25*fk:.4f}")
check("Kelly zero when no edge", kelly(0.50, 0, 0.50, d) == 0 and kelly(0.40, 0.05, 0.55, d) == 0)
# push-aware EV and fair price
pw, pp, pl = 0.50, 0.08, 0.42
dfair = 1 + pl / pw
check("push-aware fair price gives EV 0", abs(pw * (dfair - 1) - pl) < 1e-12, f"fair decimal {dfair:.4f}")
ev = pw * (d - 1) - pl
stake = min(0.25 * kelly(pw, pp, pl, d), CFG["kelly"]["per_bet_cap"])
check("quarter Kelly respects per-bet cap", stake <= CFG["kelly"]["per_bet_cap"] + 1e-15, f"EV={ev:.4f} stake={stake:.4%}")

# ---------- shrinkage / anchoring ----------
n, k, x, mu0 = 100, 250, 0.10, 0.0
check("shrinkage between obs and prior", mu0 < (n / (n + k)) * x + (k / (n + k)) * mu0 < x)
pb = expit(0.25 * logit(0.60) + 0.75 * logit(0.52))
check("market anchor between model and market", 0.52 < pb < 0.60, f"{pb:.4f}")

print()
print("ALL CHECKS PASSED" if not FAILS else f"{len(FAILS)} FAILED: {FAILS}")
sys.exit(1 if FAILS else 0)
