# Sports Projections Model V2 — Quantitative Specification for V2.1, V2.2 and V2.3

Scope: V2.1 historical validation and metrics, V2.2 independent model ensembles, V2.3 joint game simulations and calibrated uncertainty. NFL, NBA, NHL, MLB; moneyline, spread / puck line / run line, totals.

Dependencies: pure Python standard library and NumPy only. No SciPy, no scikit-learn. Every routine below is implemented and checked in `verify_v2_spec.py`.

Status: design specification. **Every numeric default here is a starting prior to be calibrated on historical data (directive Section 15). No backtest has been run for this document and no empirical result is claimed.** Synthetic checks in the verification script test formulas, not model performance.

Alignment with `V2_DIRECTIVE.md`:
- Section 9 names four model types: A statistical fundamentals, B player-based, C machine learning, D market-informed. This spec uses those names. The market-independent ensemble uses A, B and (only if it wins chronologically out of sample) C. D appears only in the separate market-informed projection.
- Section 11 targets about 50,000 simulations per matchup, subject to convergence and runtime benchmarks.
- Sections 13–14 require chronological walk-forward evaluation, closing odds only as a benchmark, and game-level or time-block bootstrap intervals.
- Section 16 keeps Watch, Actionable, Strong and Suspect, calibrated against historical reliability, with conservative EV and paper-tracking as the default for unvalidated models.
- Conventions follow V1 `quant_spec.md`: home margin `M = S_H - S_A`, total `T = S_H + S_A`, home spread `s_H` (negative = home favoured), home covers when `M + s_H > 0`. `Phi` / `Phi^-1` are the standard normal CDF and inverse. `logit(p) = ln(p/(1-p))`, `expit(x) = 1/(1+e^-x)`. Probabilities are clipped to `[1e-6, 1 - 1e-6]` before logs or logits.

---

## V2.1 Historical validation and metrics

### 1.1 Walk-forward protocol

**Timestamps.** Each game `g` has start time `t_start(g)`. Each prediction has a prediction timestamp `t_pred(g, h)` for horizon `h` (for example 24h, 6h, 1h before start). Every input record carries `source_timestamp` and `retrieval_timestamp` (directive Section 3). An input is usable only if

`available_at = max(source_timestamp, retrieval_timestamp) <= t_pred(g, h)`.

If a historical source has no reliable timestamp, it is marked "cannot be reconstructed" and the record is either excluded or replaced by a documented fallback with a data-quality penalty. It is never silently treated as known.

**Information set.** Ratings, rosters, injuries, probable starters, lineups, weather forecasts and odds snapshots are taken from the latest snapshot with `available_at <= t_pred`. Observed post-game weather is never used in place of the forecast available at `t_pred`.

**Windows.** Let games be ordered by `t_start`.
- Expanding window: training set for a prediction at `t` is `{g : t_end(g) < t}`, where `t_end` is the time the result became final.
- Rolling window: `{g : t - W <= t_end(g) < t}`, with `W` a starting prior (for example 2 seasons) chosen on validation data.
- Refit at fixed boundaries (for example weekly). Parameters fitted at boundary `b` use only games with `t_end < b`.

**Periods.** Split chronologically into training, validation and one final untouched test period. Hyperparameters, ensemble weights, calibration and alert thresholds are chosen on validation only. The test period is evaluated once per candidate version. No random splits.

**Stacking folds.** Ensemble weights for a validation block are fitted on out-of-fold predictions from earlier blocks only (see V2.2).

**Market references.**
- Prediction-time market: the consensus available at `t_pred`. This is the only market input allowed into Model D or market anchoring.
- Closing line: last valid pre-start consensus. Benchmark and CLV reference only.
- Circularity guard (Section 9): the price being evaluated for an alert must not be the same quote used as the market reference for that alert's edge. Use consensus excluding the evaluated book, or a sharp reference, and record which.

**Leak checks (automated, must pass before any result is reported).**
1. For every feature row: `available_at <= t_pred`.
2. For every training row used for a prediction at `t`: `t_end < t`.
3. No closing snapshot is joined into features unless `available_at <= t_pred`.
4. Identical game sets across compared models and markets; report sample size per sport, market and model, and flag any mismatch (directive Section 2 noted inconsistent sample sizes).
5. Re-running from stored snapshots reproduces stored predictions exactly.

### 1.2 Settlement and per-bet profit

Bet at decimal price `d`, `b = d - 1`. Outcome `o in {win, push, loss}`. Flat-stake profit per unit: `r = b` if win, `0` if push, `-1` if loss.

Model probabilities `P_win, P_push, P_loss`. No-push conditional probability `p_cond = P_win / (P_win + P_loss)`.
Push-aware EV per unit: `EV = P_win * b - P_loss`.

### 1.3 Closing-line value

Let `p_close_cond` be the closing no-vig probability of the bet side, conditional on no push, at the same line. If the closing line differs from the bet line, convert the close to the bet line with the calibrated sport distribution (V1 Section 1) and record `line_converted = true`; if conversion is impossible, exclude the bet from CLV and report the exclusion count.

- Probability-space CLV: `CLV_prob = p_close_cond - 1/d`. Also report the market-to-market version `p_close_cond - p_bet_time_novig_cond`, which removes the vig paid at bet time.
- EV-space (price-adjusted) CLV, push-aware, using closing probabilities `P_close_win, P_close_loss` for the bet line:
  `CLV_EV = P_close_win * b - P_close_loss`.
  If only conditional closing probabilities and a push probability are available: `CLV_EV = (1 - P_close_push) * (p_close_cond * d - 1)`.
- Report mean, median, share positive, and breakdowns required by Section 14. CLV is a process metric; positive CLV on a small sample is not proof of profit.

### 1.4 Proper scoring rules

Binary outcome `y = 1` if the evaluated side won. Pushes are excluded from Brier, log-loss and calibration, and the excluded count is reported. Evaluate moneyline on home win; evaluate spread/total on the side's cover/over conditional on no push, with `p = p_cond`.

- Brier score: `BS = (1/N) sum_i (p_i - y_i)^2`.
- Brier skill score: `BSS = 1 - BS_model / BS_ref`, with `ref` = closing no-vig probability (primary) or V1 on the identical sample (secondary).
- Log-loss (cross-entropy): `LL = -(1/N) sum_i [y_i ln p_i + (1 - y_i) ln(1 - p_i)]`.
- Log-loss skill: `LLS = 1 - LL_model / LL_ref`, same references.
- Also report MAE and RMSE of projected margin and total, prediction bias (mean projected minus actual), and distribution coverage: share of outcomes inside central 50%, 80% and 95% predictive intervals from the joint simulation, compared with nominal.

### 1.5 Calibration: 10-bin ECE and reliability diagnostics

Equal-width bins `B_k = ((k-1)/10, k/10]`, `k = 1..10` (first bin includes 0). For bin `k`: `n_k`, mean prediction `conf_k`, observed frequency `acc_k`.

`ECE = sum_k (n_k / N) |acc_k - conf_k|`.
Also report maximum calibration error `MCE = max_k |acc_k - conf_k|` over bins with `n_k >= n_min` (start `n_min = 30`), and equal-count (decile) bins as a secondary view.

Reliability diagnostics per bin: `n_k`, `conf_k`, `acc_k`, gap `acc_k - conf_k`, and Wilson 95% interval for `acc_k`:
`center = (acc + z^2/(2n)) / (1 + z^2/n)`, `half = z sqrt(acc(1-acc)/n + z^2/(4n^2)) / (1 + z^2/n)`, `z = 1.96`.
Calibration slope and intercept: fit `y ~ Bernoulli(expit(a + c logit(p)))` by Newton–Raphson (IRLS) in NumPy; ideal `a = 0`, `c = 1`.

### 1.6 ROI and yield

- Flat-stake ROI: `ROI = sum_i r_i / N_bets`, counting pushes as bets with zero profit (also report ROI per settled non-push bet as secondary).
- Yield is the same quantity expressed per unit staked; for variable stakes `yield = sum stake_i * r_i / sum stake_i`.
- Kelly ROI: bankroll growth from simulated fractional-Kelly staking with the exposure limits in V2.3, `B_final / B_start - 1`, plus per-bet yield on staked amounts.
- Report by edge bucket (starting EV buckets: <0, 0–1.5%, 1.5–3%, 3–5%, 5–8%, 8–12%, >12% suspect) and by tier (Watch, Actionable, Strong, Suspect), and by every breakdown in Section 14. Every bucket reports `N`, ROI, and a cluster-bootstrap interval. Buckets under a minimum sample (start 100 bets) are labelled "insufficient sample".

### 1.7 Equity curve, drawdown and bet-level risk

Equity after bet `j` in chronological order (settle ties by start time, then game id): `E_j = E_{j-1} + stake_j * r_j`, `E_0 = B_start`. For flat staking use `stake_j = 1`.

- Running peak `Peak_j = max_{0<=i<=j} E_i`.
- Drawdown `DD_j = (Peak_j - E_j) / Peak_j` for bankroll curves; for flat-stake cumulative profit curves, express drawdown in units staked, `Peak_j - E_j`, because the denominator can be near zero.
- Maximum drawdown `MDD = max_j DD_j`.
- Drawdown duration: length of the longest underwater spell, counted as the number of consecutive equity observations (after each bet) that sit strictly below the preceding peak, and the elapsed days over that spell; report the longest. If never recovered by the end, report "unrecovered" with the length to the end.
- Bet-level Sharpe-style ratio: `SR = mean(x_j) / sd(x_j)`, where `x_j` is per-bet return on stake. Optional scaled version `SR * sqrt(n_bets_per_season)` using the average bets per season; state which is reported.
- Sortino-style ratio: `SoR = mean(x_j) / DD_dev`, `DD_dev = sqrt( (1/N) sum_j min(x_j - tau, 0)^2 )`, target `tau = 0`.

### 1.8 Paired bootstrap significance tests

Comparisons are paired on identical games.

Statistics:
- `Delta_LL = LL_model - LL_ref` (negative = model better). Per-game contribution `d_i = ll_model,i - ll_ref,i`.
- `Delta_BS = BS_model - BS_ref`, `d_i = (p_m,i - y_i)^2 - (p_r,i - y_i)^2`.
- Mean CLV: `d_i = CLV_i`.
- ROI difference vs a reference strategy on the same games, or ROI itself: `d_i = r_i` (flat) .

**Cluster bootstrap by date (default).** Let clusters `c = 1..C` be slates (sport-local calendar dates; for tests spanning sports use date, or date × sport if slates are independent). Cluster sums `S_c = sum_{i in c} d_i`, counts `n_c`.
For replicate `b = 1..B`:
1. Draw `C` cluster indices uniformly with replacement.
2. `theta*_b = sum_c S*_c / sum_c n*_c`.
This keeps all games on the same slate together, preserving within-slate correlation.

Game-level bootstrap (resample games) is allowed only as a secondary comparison and must be labelled as ignoring slate correlation.

Starting `B = 10,000`, fixed seed recorded with results.

**Intervals.** Percentile interval: `[q_{alpha/2}, q_{1-alpha/2}]` of `theta*`, `alpha = 0.05`. Optionally BCa is not required.

**p-values (null-centered bootstrap).** Let `theta_hat` be the observed statistic and `theta*_c,b = theta*_b - theta_hat`.
- Two-sided `H0: theta = 0`: `p = (1 + #{b : |theta*_c,b| >= |theta_hat|}) / (B + 1)`.
- One-sided `H1: theta > 0` (for CLV or ROI): `p = (1 + #{b : theta*_c,b >= theta_hat}) / (B + 1)`.
- One-sided `H1: theta < 0` (for Delta log-loss or Delta Brier, where negative favours the model): `p = (1 + #{b : theta*_c,b <= theta_hat}) / (B + 1)`.

Pre-register the direction before looking at test results. Report effect size, interval, p-value, `N`, `C`, and number of seasons. Multiple comparisons across sports, markets and tiers: report all, and apply Holm correction within each family when making pass/fail claims.

---

## V2.2 Independent model ensembles

### 2.1 Sub-models

Per sport, market-independent members:
- **A — Statistical fundamentals:** team efficiency (NFL EPA/success rate, NBA possession ratings, NHL xG, MLB team run rates), opponent adjusted, recency weighted, shrunk.
- **B — Player-based:** expected participation, individual impact, rotations/lines, starting QB/goalie/pitcher, matchup quality.
- **C — Machine learning:** regularized regression first; gradient boosting only if available without violating dependency constraints or if separately approved. Retained only if it improves chronological out-of-sample log-loss.
- **D — Market-informed:** timestamped vig-free consensus at prediction time. Used only in the market-informed projection.

Independence check: members are "genuinely independent" only if their out-of-sample errors are not near-duplicates. Report pairwise error correlation `corr(p_m - y, p_l - y)` on validation data; if `> 0.95` (start), treat them as one member or drop the weaker. Always publish market-independent and market-informed outputs side by side.

Weights are learned separately by sport, market, prediction horizon bucket and data-completeness bucket, with hierarchical shrinkage toward the sport-market weights when a bucket is small.

### 2.2 Stacking objectives

Inputs: out-of-fold predicted probabilities `p_{i,m}` for game `i`, member `m = 1..K`, outcome `y_i`.

**Probability-space pooling:** `p_i(w) = sum_m w_m p_{i,m}`.

**Logit-space pooling with temperature:**
`z_i(w) = sum_m w_m logit(p_{i,m})`, `p_i(w, T) = expit(z_i(w) / T)`, `T > 0`.

Weights lie on the simplex: `w_m >= 0`, `sum_m w_m = 1`.

Objective (mean log-loss plus shrinkage toward equal weights):
`L(w, T) = -(1/N) sum_i [y_i ln p_i + (1 - y_i) ln(1 - p_i)] + lambda * sum_m (w_m - 1/K)^2`.
Optional Dirichlet-style penalty `-alpha * sum_m ln w_m` (keeps weights strictly positive). Starting priors: `lambda = 0.01` on the mean-loss scale, to be calibrated; `alpha = 0`.

Why logit pooling with temperature is preferred for extreme probabilities: a linear probability average is pulled toward the middle, so a member that is confidently right gets diluted, and the pooled probability is bounded by the members' range in a way that understates strong agreement. Logit pooling behaves like combining independent log-odds evidence and is more extreme than any single member when members agree, which suits moneylines with heavy favourites. That extra extremeness can overshoot, so `T` recalibrates it: `T > 1` softens, `T < 1` sharpens. Choose between probability and logit pooling by validation log-loss; keep the simpler one if not clearly better.

### 2.3 Gradients

Let `e_i = p_i - y_i`.

Probability pooling:
`dL/dw_m = (1/N) sum_i [e_i / (p_i (1 - p_i))] * p_{i,m} + 2 lambda (w_m - 1/K)`.

Logit pooling, `p_i = expit(z_i / T)`:
`d ln p_i / d z_i` terms give `dLL_i / dz_i = e_i / T`, so
`dL/dw_m = (1/N) sum_i (e_i / T) * logit(p_{i,m}) + 2 lambda (w_m - 1/K)`.
With `T = exp(tau)`: `d(z_i/T)/d tau = -z_i / T`, so
`dL/d tau = (1/N) sum_i e_i * (-z_i / T)`.

### 2.4 Projection onto the simplex (Duchi et al., 2008)

For vector `v`:
1. Sort `v` descending: `u_1 >= u_2 >= ... >= u_K`.
2. `rho = max{ j : u_j - (sum_{i<=j} u_i - 1)/j > 0 }`.
3. `theta = (sum_{i<=rho} u_i - 1) / rho`.
4. `w_m = max(v_m - theta, 0)`.

### 2.5 Optimizer: projected gradient descent

1. Initialize `w = (1/K, ..., 1/K)`, `tau = 0` (so `T = 1`).
2. Step `w <- project_simplex(w - eta * grad_w)`. For logit pooling also `tau <- tau - eta_T * dL/d tau`, with `tau` clipped to `[ln 0.25, ln 4]`.
3. Step size `eta`: start 1.0, backtracking (halve while the objective increases). Stop when the objective improvement is below `1e-10` or after 5,000 iterations.

Alternative with the same solution: softmax parameterization `w = softmax(theta)` with Adam or damped Newton on `theta` (and `tau`). Projected gradient is the reference implementation because the projection is exact and dependency-free.

Temperature can also be fitted after weights, as a 1-D convex search on `tau`, alternating with weight updates.

### 2.6 Agreement and disagreement

For a game and market, member probabilities `p_m` (market-independent members only) and ensemble `p_ens`.

- Epistemic variance across sub-models: `V_epi = sum_m w_m (p_m - p_bar)^2`, `p_bar = sum_m w_m p_m`.
- Pairwise logit spread: `S_logit = max_m logit(p_m) - min_m logit(p_m)`. Weighted logit SD: `sqrt(sum_m w_m (logit(p_m) - l_bar)^2)`.
- Jensen–Shannon divergence for two Bernoulli members, `m = (p + q)/2`:
  `JSD(p, q) = 0.5 KL(p || m) + 0.5 KL(q || m)`, `KL(a || b) = a ln(a/b) + (1-a) ln((1-a)/(1-b))`, natural log (max `ln 2`).
  Ensemble JSD: weighted average of pairwise JSD, or generalized `JSD = H(sum_m w_m p_m) - sum_m w_m H(p_m)` with binary entropy `H`. Both are 0 when members agree.
- Agreement score: `A = 1 - sqrt(V_epi) / s_ref`, clipped to [0, 1], where `s_ref` is the validation 90th percentile of `sqrt(V_epi)` for that sport and market (starting rule).

**Disagreement rules (starting priors, calibrate per Section 16):**
- `A < 0.5`: demote one tier. `A < 0.25`: demote two tiers, minimum Watch, and mark "model disagreement".
- Sizing haircut: `h_agree = 1 / (1 + V_epi / v_0)`, starting `v_0 = 0.0025` (probability variance). Multiply the stake by `h_agree`.
- Disagreement also enters epistemic variance in V2.3.

---

## V2.3 Joint game simulations and calibrated uncertainty

### 3.1 Principle

Simulate final scores `(H_f, A_f)` jointly. Every market probability is computed from the same draws:
`P(home win) = mean(H_f > A_f)`, spread/total win/push/loss from `M_f = H_f - A_f` and `T_f = H_f + A_f`. Because all markets come from one joint distribution, they are mutually consistent: no combination of derived prices can create an internal arbitrage, and `P_win + P_push + P_loss = 1` for every line.

### 3.2 Normal inverse and Gaussian copula

**Inverse normal (Acklam's approximation, relative error < 1.15e-9):** standard published coefficients.

`a = [-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02, 1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00]`
`b = [-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02, 6.680131188771972e+01, -1.328068155288572e+01]`
`c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00, -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00]`
`d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00, 3.754408661907416e+00]`

For `p < 0.02425`: `q = sqrt(-2 ln p)`, `x = (((((c1 q + c2) q + c3) q + c4) q + c5) q + c6) / ((((d1 q + d2) q + d3) q + d4) q + 1)`.
For `p > 1 - 0.02425`: same with `q = sqrt(-2 ln(1-p))` and negate `x`.
Central region: `q = p - 0.5`, `r = q^2`, `x = (((((a1 r + a2) r + a3) r + a4) r + a5) r + a6) q / (((((b1 r + b2) r + b3) r + b4) r + b5) r + 1)`.
Optional refinement: one Halley step using `Phi` from `math.erf`.

**Correlated uniforms.** Draw independent standard normals `Z1, Z2`.
`X1 = Z1`, `X2 = rho X1 + sqrt(1 - rho^2) Z2` (Cholesky of `[[1, rho], [rho, 1]]`).
`U1 = Phi(X1)`, `U2 = Phi(X2)`. Then `U1, U2` are uniform with Gaussian-copula dependence `rho`.

### 3.3 Continuous sports (NFL, NBA): correlated scores with V1 marginals

Parameterize either `(H, A)` with correlation `rho_HA`, or `(M, T)` with correlation `rho_MT`. Relationship when `Var(H) = Var(A)`: `rho_MT = 0`; in general
`Cov(M, T) = Var(H) - Var(A)`, `Var(M) = Var(H) + Var(A) - 2 Cov(H, A)`, `Var(T) = Var(H) + Var(A) + 2 Cov(H, A)`.
Shared pace raises `rho_HA` and therefore total variance. Starting priors: `rho_HA` NFL 0.05, NBA 0.15, calibrate from residual correlation of team scores.

**Rank-preserving mapping onto V1 discrete marginals (keeps key numbers):**
1. Draw copula uniforms `(U_M, U_T)` with dependence `rho_MT` (or derive `M, T` from `H, A` draws and take their normal CDF values).
2. `M_d = F_M^{-1}(U_M)` where `F_M` is the V1 discrete margin PMF (NFL key-number hybrid, NBA tie-free PMF). `T_d = F_T^{-1}(U_T)` from the V1 discrete total PMF.
3. Because `U` is uniform, the marginal distribution of `M_d` equals the V1 PMF exactly (up to Monte Carlo error), including key-number masses. The copula keeps the rank dependence between margin and total.

**Feasibility and parity repair.** Integer, non-negative scores require `T_d >= |M_d|` and `T_d + M_d` even.
1. If `T_d < |M_d|`, set `T_d = |M_d|`.
2. If `T_d + M_d` is odd, set `T_d = T_d + 1` (moving up keeps `T_d >= |M_d|`).
3. `H = (T_d + M_d)/2`, `A = (T_d - M_d)/2`.

Both steps move only totals, so the margin marginal, including NFL key-number masses, is untouched. They perturb the total marginal slightly, mostly at low totals; the verification reports the deviation (about 0.003 maximum bin deviation for NFL and 0.002 for NBA at 200,000 draws with the starting priors). If calibration shows the total distortion matters, replace steps 1–2 with a joint discrete model that samples `M` first and `T` from the conditional distribution restricted to feasible totals of the same parity.

### 3.4 Discrete count sports (NHL, MLB)

**Negative binomial inverse CDF by lookup table.** Build `pmf(k)` for `k = 0..k_max` (V1 truncation: NHL 15, MLB 25), normalize, cumulative `cdf(k)`. `F^{-1}(u) = min{k : cdf(k) >= u}` via `numpy.searchsorted`.

**NHL, per simulated game:**
1. Copula uniforms `(U_H, U_A)` with `rho_HA` (start 0.05).
2. Regulation goals `H_r = F_NB,H^{-1}(U_H)`, `A_r = F_NB,A^{-1}(U_A)`.
3. Empty net: if `|H_r - A_r| = 1`, with probability `e_1to2` add 1 goal to the leader, with probability `e_1to3` add 2 (V1 priors 0.30 and 0.03).
4. If still tied: with probability `q_H` (V1 tie-break formula) home wins, else away; add 1 goal to the winner (OT or shootout both credit one goal).
5. Output `(H_f, A_f)`. Full-game ML, puck line and totals are settled from these.

**MLB, per simulated game:**
1. Copula uniforms, NB inverse for nine-inning runs (approximation; the skipped bottom of the 9th when home leads is absorbed in fitted means, as in V1).
2. If tied after 9: home wins extras with probability `q_H`; draw extra margin `m_X` from V1 margin probabilities (0.70 / 0.20 / 0.10) and extra runs `R_X` from the V1 `rho` PMF, with `R_X >= m_X` and `R_X - m_X` even (winner's extra runs `= (R_X + m_X)/2`, loser's `= (R_X - m_X)/2`). If a draw violates this, redraw `R_X` conditional on feasibility.
3. Output final scores.

### 3.5 Variance reduction and seeds

- Deterministic seed per game: `seed = int.from_bytes(sha256(f"{game_id}|{model_version}|{param_version}|{t_pred}").digest()[:8], "little") % (2**32)`, using `numpy.random.Generator(numpy.random.PCG64(seed))`. Same inputs reproduce the same probabilities.
- Antithetic variates: for each base draw `(Z1, Z2)`, also use `(-Z1, -Z2)`. Estimate probabilities as the average over both halves. Report Monte Carlo SE from paired antithetic means: for pair means `m_j`, `SE = sd(m_j) / sqrt(N_pairs)`.

### 3.6 Simulation count

For an estimated probability `p`, `SE = sqrt(p (1 - p) / N_eff)`. To target `SE <= epsilon`: `N >= p(1-p) / epsilon^2 <= 1/(4 epsilon^2)`.
Starting budget `epsilon = 0.002`: `N >= 62,500` worst case without variance reduction. Directive target 50,000 gives `SE <= 0.00224` at `p = 0.5`. With antithetic pairs, use measured SE and stop when SE is below budget, with `N` between 20,000 and 100,000. More simulations reduce Monte Carlo noise only; they do not improve predictive accuracy (Section 11).

### 3.7 Predictive variance decomposition

For a target quantity `X` (margin, total, or a market probability):

`Var_total = Var_aleatoric + Var_epistemic + Var_data_quality`.

- **Aleatoric:** irreducible outcome variance. Margin/total: variance of the simulated distribution, `Var_sim(X)`. Probability: `p (1 - p)` for the event.
- **Epistemic:** uncertainty about the projection. Combine sub-model disagreement and parameter uncertainty:
  `Var_epistemic = Var_w(mu_m) + Var_param`,
  where `Var_w(mu_m) = sum_m w_m (mu_m - mu_bar)^2` across member projections of `X`, and `Var_param` is the bootstrap variance of the projection from resampling training games by date cluster and refitting (start 200 refits). On the probability scale, use `V_epi` from V2.2 plus the bootstrap variance of `p`.
- **Data quality:** explicit penalty, not estimated from outcomes:
  `Var_data_quality = v_dq * (1 - Q)^2 + v_stale * min(1, age / age_ref)^2 + v_inj * I_missing_injury + v_small * k / (n + k)`,
  where `Q in [0, 1]` is the data-quality score, `age` is the age of the key input, `I_missing_injury = 1` if injury information is missing (missing is not "healthy"), and `k/(n+k)` is the remaining shrinkage share for small samples. Starting priors on the margin-points scale (NFL): `v_dq = 4`, `v_stale = 1`, `v_inj = 2`, `v_small = 2`; scale per sport by baseline variance ratios and calibrate. On the probability scale use separate priors starting at one tenth of those values divided by 100.

Monotonicity: each component is non-decreasing in its drivers, so `Var_total` cannot fall when disagreement, staleness, missing injuries or small samples worsen.

**Intervals.** Predictive interval for margin: `mu +/- z * sqrt(Var_total)` with the simulated distribution's shape; probability interval: `p +/- z sqrt(Var_epistemic + Var_data_quality)` on the probability scale, clipped to (0, 1). Check coverage in backtests (1.4).

**Conservative EV.** Use the lower end of the probability interval, `p_cons`, to compute `EV_cons = P_win_cons b - P_loss_cons`, keeping push probability. Display both EV and conservative EV (Section 16).

### 3.8 Uncertainty-adjusted fractional Kelly

Push-aware full Kelly (V1): `f* = (b P_win - P_loss) / (b (P_win + P_loss))`, equivalently standard Kelly on `p_cond`: `f* = (b p_cond - (1 - p_cond)) / b`.

**Why uncertainty shrinks the stake.** If `p` is the true probability, expected log growth is linear in `p`, so integrating a posterior of `p` gives Kelly at the posterior mean. Shrinkage comes from estimation error combined with selection and from the asymmetry of log growth, and in practice from shrinking the estimated edge toward the market. Define the edge over break-even `e = p_cond - 1/d`, and estimation variance `v = Var(p_cond)` from the epistemic and data-quality components.

Second-order / Baker–McHale-style haircut:
`f_unc = f* / (1 + c * v / e^2)`, with starting `c = 1`.
As `v` rises or `|e|` falls, the stake shrinks. If `e <= 0`, stake 0.

**Posterior log-growth maximization (primary, exact for a given posterior).** Draw `p^(s)`, `s = 1..S`, from the posterior of `p_cond` (start `S = 2,000`), with posterior mean equal to the shrunk estimate
`p_shrunk = 1/d + e / (1 + c v / e^2)` (same shrinkage as above, applied to probability), and posterior variance `v`.
For candidate `f`, `G(f) = (1/S) sum_s [p^(s) ln(1 + f b) + (1 - p^(s)) ln(1 - f)]`.
Maximize over `f in [0, 0.99]` by golden-section search. Because `G` depends on the draws only through their mean, the maximizer equals Kelly at the posterior mean; the value of the MC form is that it extends directly to mixtures over availability scenarios (directive Section 4), where each scenario has its own `P_win, P_push, P_loss`:
`G(f) = sum_scenarios pi_s [P_win,s ln(1 + f b) + P_push,s ln(1) + P_loss,s ln(1 - f)]`.

**Final stake.**
`f_final = min(kappa * f_unc_or_MC * h_agree, cap_bet)`, `kappa = 0.25` (quarter Kelly).
Then enforce per-game correlated cap (start 1.5%) and per-day cap (start 5%), scaling proportionally within the day if needed. Suspect/quarantined signals get stake 0. Unvalidated models are paper-tracked only.

---

## Defaults summary (starting priors, not calibrated)

| Item | Start |
|---|---|
| Bootstrap replicates | 10,000, cluster by date |
| ECE bins | 10 equal-width; n_min 30 for MCE |
| Minimum bucket sample | 100 bets |
| Stacking shrinkage lambda | 0.01 |
| Error-correlation duplicate threshold | 0.95 |
| Disagreement demotion | A < 0.5 one tier; A < 0.25 two tiers |
| Agreement haircut v_0 | 0.0025 |
| rho_HA | NFL 0.05, NBA 0.15, NHL 0.05, MLB 0.00 |
| Simulations | target 50,000; SE budget 0.002; bounds 20,000–100,000 |
| Kelly fraction | 0.25 |
| Uncertainty constant c | 1.0 |
| Per-bet / per-game / per-day caps | 1.0% / 1.5% / 5.0% |
