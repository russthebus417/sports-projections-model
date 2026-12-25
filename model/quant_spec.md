# Quantitative Specification: 4-Sport Projections and Line-Discrepancy Alert Engine

Sports: NFL, NBA, NHL, MLB. Markets: spreads / puck line / run line, totals (O/U), moneylines. No player props.
Factors: injuries, weather, trends.

Status: design spec. **Every numeric default in this document and in `quant_defaults.json` is a starting prior to be calibrated on historical data. None of them is a backtest result, and no backtest has been run.**

Companion files:
- `/workspace/sports-model/quant_defaults.json`: all starting parameters.
- `/workspace/sports-model/verify_spec.py`: numerical checks of the formulas below (run `python3 verify_spec.py`).

Conventions
- Home team is H, away team is A. Margin `M = S_H - S_A`. Total `T = S_H + S_A`.
- A spread is written from the home side as `s_H`: the home team covers when `M + s_H > 0`. Example: home -3.5 means `s_H = -3.5`, and home covers if `M >= 4`.
- `Phi` is the standard normal CDF, `phi` its density. `logit(p) = ln(p/(1-p))`, `expit(x) = 1/(1+e^-x)`.
- Probabilities are clipped to `[1e-6, 1-1e-6]` before any logit.

---

## 0. Odds conversions

| From | To | Formula |
|---|---|---|
| American `a > 0` | Decimal `d` | `d = 1 + a/100` |
| American `a < 0` | Decimal `d` | `d = 1 + 100/|a|` |
| Decimal `d` | American | `a = 100(d-1)` if `d >= 2`; `a = -100/(d-1)` if `d < 2` |
| Decimal `d` | Implied probability (with vig) | `q = 1/d` |
| Probability `p` | Fair decimal | `d = 1/p` |

Net profit per unit staked on a win: `b = d - 1`.

Push-aware fair decimal price (stake refunded on push): set EV = 0,
`d_fair = 1 + P_loss / P_win = (1 - P_push) / P_win`.
With no push this reduces to `1/P_win`.

---

## 1. Scoring distributions and conversion to fair probabilities

### 1.1 Shared: team means from projected margin and total

If the projection produces a home margin `mu_M` and a total `mu_T`:

`mu_H = (mu_T + mu_M) / 2`,  `mu_A = (mu_T - mu_M) / 2`.

If it produces team rates directly (NHL goals, MLB runs), use those and derive `mu_M = mu_H - mu_A`, `mu_T = mu_H + mu_A`.

Discretized normal on the integers (continuity correction), used by NFL and NBA:

`f(k; mu, sigma) = Phi((k + 0.5 - mu)/sigma) - Phi((k - 0.5 - mu)/sigma)`,  `k in Z`.

Support: `|k| <= K_max` (NFL margin 80, NFL total 0..120; NBA margin 80, NBA total 120..330), then renormalize so the PMF sums to 1. Tail loss is < 1e-9 at these bounds.

### 1.2 Settlement identities (all sports)

For a bet on a side with decimal price `d`, where the outcome is win / push / loss:

- `EV = P_win * (d - 1) - P_loss`  (per unit staked; push returns the stake).
- Push-adjusted win probability: `p_cond = P_win / (P_win + P_loss)`.
- Edge vs market: `edge = p_cond_model - p_novig_market` (market two-way prices are already conditional on no push).
- Break-even conditional probability at price `d`: `p_be = 1/d`. The bet has positive EV iff `p_cond > p_be` (when the market price refunds pushes, which standard spreads and totals do).

For moneylines there is no push (NHL and MLB resolve ties in OT / extra innings; NBA cannot tie).

### 1.3 NFL

**Margin and total.** Baseline: `f_M(k) = f(k; mu_M, sigma_M)`, `f_T(t) = f(t; mu_T, sigma_T)`.
Starting priors: `sigma_M = 13.5`, `sigma_T = 10.0`. Optional heteroskedastic total: `sigma_T(mu_T) = sigma_T0 * (mu_T / 44)^gamma_T`, `gamma_T = 0.5` start, calibrate or set to 0.

**Key-number hybrid.** NFL final margins pile up on 3, 7, 6, 10, 14 (and secondarily 4, 1, 17, 13, 8) and are thin on 2, 5, 9, 12, 15. Build the margin PMF in three steps.

Step 1, multiplicative key weights on the baseline:
`g(k) = f_M(k) * w(|k|)`, with `w(j) = 1` for any `j` not listed.
Starting weights (priors, relative to the discretized normal):

| \|margin\| | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 12 | 13 | 14 | 17 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| w | 1.05 | 0.85 | 1.60 | 1.10 | 0.85 | 1.20 | 1.45 | 1.05 | 0.90 | 1.25 | 0.95 | 1.05 | 1.20 | 1.10 |

Step 2, local mass transfer (keeps the change local instead of draining the tails): renormalize is NOT done globally. Instead rescale `g` so that `sum_k g(k) = 1` is achieved by spreading the residual `r = 1 - sum_k g(k)` across non-key margins in proportion to their baseline mass:
`h(k) = g(k) + r * f_M(k) / sum_{j not adjusted} f_M(j)` for non-adjusted `k`, and `h(k) = g(k)` for adjusted `k`. If any `h(k) < 0`, fall back to plain global renormalization of `g`.

Step 3, restore the projected mean by exponential tilting:
`p_M(k) = h(k) * exp(theta * k) / Z(theta)`, `Z(theta) = sum_j h(j) exp(theta * j)`,
choosing `theta` by bisection so that `sum_k k * p_M(k) = mu_M`. Exponential tilting is the minimum-KL change that matches the mean, so key-number ratios are disturbed as little as possible.

Calibration of `w`: fit by maximum likelihood (or minimum chi-square) of observed final margins against this PMF on historical games, using each game's pregame projected `mu_M`. The weights above are placeholders only.

**Empirical push override (optional, recommended once calibrated).** For integer lines at key numbers, the push probability can be replaced by a shrunk empirical estimate:
`P_push(L) = (n_L / (n_L + k_push)) * P_emp(M = -s_H | line near L) + (k_push / (n_L + k_push)) * p_M(-s_H)`,
with `k_push = 200` games as a starting prior, where `P_emp` is the historical frequency of that exact margin for games whose closing spread was within 0.5 of `L`. After overriding, rescale the win and loss masses proportionally so the PMF still sums to 1:
`scale = (1 - P_push_new) / (1 - p_M(-s_H))`, applied to every `k != -s_H`.

**Spread settlement, home side at `s_H`:**
- `P_win = sum_{k: k + s_H > 0} p_M(k)`
- `P_push = p_M(-s_H)` if `s_H` is an integer, else 0
- `P_loss = sum_{k: k + s_H < 0} p_M(k)`
- Away side: swap win and loss.
- No-push conditional: `p_cond_home = P_win / (P_win + P_loss)`.

**Moneyline:** `P(home win) = sum_{k >= 1} p_M(k) + 0.5 * p_M(0)`. Ties are possible in the NFL but rare (well under 1% of games); the half-mass split is immaterial but keeps the two sides summing to 1. Books settle a tied moneyline as a push, so for pricing use `P_win = sum_{k>=1} p_M(k)`, `P_push = p_M(0)`, `P_loss = sum_{k<=-1} p_M(k)`.

**Total at line `u`:** `P_over = sum_{t > u} f_T(t)`, `P_push = f_T(u)` if `u` integer else 0, `P_under = sum_{t < u} f_T(t)`. Key totals (41, 37, 44, 47, 51, 33) get the same multiplicative-weight treatment with their own weights, all starting at 1.0 until calibrated (no assumed effect).

**Crossing a key number.** The point gap that matters is not linear. Define the cover-probability change from moving the line across a key:
`Delta_key = p_cond(line just past key) - p_cond(line just before key)`.
Because of the key mass, moving from -2.5 to -3.5 costs more probability than moving from -4.5 to -5.5. The alert logic in section 4 uses this: a model line and a market line on opposite sides of 3 or 7 is worth more than the same point gap elsewhere.

### 1.4 NBA

Baseline margin PMF `f_M(k) = f(k; mu_M, sigma_M)`, total `f_T(t) = f(t; mu_T, sigma_T)`.
Starting priors: `sigma_M = 12.0`, `sigma_T = 18.5`. Totals dispersion grows with pace; optional `sigma_T(mu_T) = sigma_T0 * (mu_T/228)^0.5`.

**No ties.** A final NBA margin is never 0 (overtime repeats until decided). Remove the continuity mass at 0 and redistribute it:
`p_M(0) = 0`, and for `k != 0`: `p_M(k) = f_M(k) + f_M(0) * f_M(k) / (1 - f_M(0))`.
Proportional redistribution pushes the mean away from zero in lopsided games (for example, removing 0.0325 of mass at `mu_M = 2.5` moves the mean to about 2.58), so always re-apply the exponential tilt of 1.3 step 3 afterwards so that `sum_k k p_M(k) = mu_M`.

Overtime note: OT adds possessions, which slightly fattens both tails of the margin and adds points to the total for games that were tied after regulation. Starting treatment: inflate `sigma_M` by a factor `1 + c_OT * P(tie in regulation)` with `c_OT = 0.05`, and add `delta_T_OT * P(tie in regulation)` to `mu_T` with `delta_T_OT` calibrated (start 0, i.e. assume the team-rate model already reflects average OT). Both are priors.

Settlement is identical to NFL 1.3 (integer lines can push; half-point lines cannot). Moneyline: `P(home win) = sum_{k >= 1} p_M(k)`, no push.

### 1.5 NHL

**Regulation (60-minute) goals.** Model each team's regulation goals as Negative Binomial, independent given the game state (independence is an approximation; calibrate a correlation term only if residuals show it).

NB parameterization (mean `mu`, dispersion `alpha`): variance `= mu + mu^2 / alpha`.
`P(X = k) = Gamma(k + alpha) / (Gamma(alpha) k!) * (alpha / (alpha + mu))^alpha * (mu / (alpha + mu))^k`.
As `alpha -> infinity` this is Poisson. Starting prior `alpha_NHL = 25` (near-Poisson, slight overdispersion), fitted by maximum likelihood on regulation scores.

Regulation margin by convolution (this generalizes Skellam, which is the Poisson special case):
`P(M_reg = m) = sum_{a >= max(0, -m)} P(S_A = a) * P(S_H = a + m)`, `m = -12..12`.
Regulation total: `P(T_reg = t) = sum_{a=0}^{t} P(S_A = a) * P(S_H = t - a)`.
Truncate each team at 15 goals and renormalize.

**Tie resolution (regular season).** If tied after regulation: 5-minute 3-on-3 overtime; if still tied, shootout.
Let `pi_OT` = probability the game is decided in OT given a regulation tie, `pi_SO = 1 - pi_OT`. Starting prior `pi_OT = 0.60`.
Let `q_H` = probability home wins the tie-break given a regulation tie:
`q_H = expit( logit(q_home_base) + beta_OT * logit(p_reg_share) )`,
where `p_reg_share = P(H wins in regulation) / (P(H wins in regulation) + P(A wins in regulation))`, `q_home_base = 0.52`, `beta_OT = 0.35` (tie-breaks are closer to a coin flip than regulation). Clamp `q_H` to [0.35, 0.65]. All priors.
Playoffs: no shootout, repeated 20-minute 5-on-5 periods. Use `pi_OT = 1`, `pi_SO = 0`, and a separate `beta_OT_playoff` (start 0.6).

**Official final score.** An OT winner is credited with one goal; a shootout winner is also credited with one goal. So every game tied after regulation ends with final margin exactly +1 or -1 and final total `T_reg + 1`.

**Empty-net adjustment (regulation).** Trailing teams pull the goalie late, which converts some 1-goal regulation margins into 2-goal margins and adds goals to totals. Apply to the joint regulation distribution before tie resolution:
for each joint cell `(h, a)` with `|h - a| = 1`, move fraction `e_1to2` of its probability to the leading team's score +1 (making the margin 2), and fraction `e_1to3` to the leading team's score +2 (margin 3, rarer). Starting priors `e_1to2 = 0.30`, `e_1to3 = 0.03`. Cells with margin 2 are not moved further in the starting spec. Calibrate from regulation vs final score data; the fractions are placeholders.

**Two-way moneyline (includes OT/SO):**
`P(home win) = P(M_reg >= 1) + P(M_reg = 0) * q_H`
`P(away win) = 1 - P(home win)`. No push.

**Puck line (final score, includes OT/SO goal):**
Final margin PMF:
- `p_F(+1) = P(M_reg = +1) + P(M_reg = 0) * q_H`
- `p_F(-1) = P(M_reg = -1) + P(M_reg = 0) * (1 - q_H)`
- `p_F(m) = P(M_reg = m)` for `|m| >= 2`
- `p_F(0) = 0`

Home -1.5: `P_win = sum_{m >= 2} p_F(m)`, `P_loss = 1 - P_win`, no push.
Home +1.5: `P_win = sum_{m >= -1} p_F(m)`.
Integer puck lines (rare, e.g. -1): push when `M_F = 1`; use the settlement identities in 1.2.

**Totals (standard, include OT and the SO goal):**
`P(T_F = t) = P(T_reg = t, M_reg != 0) + P(T_reg = t - 1, M_reg = 0)`.
Over/under/push at line `u` from `T_F` exactly as in 1.3. Regulation-only (3-way) markets, if ever offered, use `T_reg` and `M_reg` directly and allow a tie outcome; they are out of scope unless requested.

**Regulation vs full-game inputs.** If a projected total is a full-game total, convert to regulation before building the distribution: `mu_T_reg = mu_T_full - P(M_reg = 0)`, solved by one or two fixed-point iterations since `P(M_reg = 0)` depends on the regulation means.

### 1.6 MLB

**Runs.** Each team's runs as Negative Binomial (runs cluster, so variance exceeds the mean more than in hockey), independent given starters and park as an approximation. Same NB formula as 1.5. Starting prior `alpha_MLB = 4.0` (variance about `mu + mu^2/4`), fit by maximum likelihood on 9-inning run totals. Truncate each team at 25 runs and renormalize.

Nine-inning distributions by convolution, as in NHL:
`P(M_9 = m)`, `P(T_9 = t)`, and the joint `P(S_H = h, S_A = a)`.
Note: if the home team leads after the top of the 9th, the bottom of the 9th is not played. This slightly lowers home runs in home wins. Starting spec ignores it inside the NB fit (the fitted `mu_H` absorbs the average effect); revisit if run-line calibration shows bias.

**Extra innings (Manfred rule: each extra inning starts with a runner on second).** If tied after 9, play extra innings until one team leads after a completed inning (home may walk off in the bottom half).

Tie-break winner probability:
`q_H = expit( logit(q_home_EI_base) + beta_EI * logit(p_9_share) )`,
`p_9_share = P(M_9 > 0) / (P(M_9 > 0) + P(M_9 < 0))`, starting `q_home_EI_base = 0.52`, `beta_EI = 0.30`, clamp [0.35, 0.65].

Extra runs: conditional on the game going to extras, the added runs `R_X = T_final - T_9` follow a distribution `rho(r)`, `r >= 1`, and the final margin is +/-`m_X` with `m_X >= 1`. Starting PMF, a prior to be replaced by empirical frequencies:
- Starting `rho`: `P(R_X = r)` = 0.42, 0.27, 0.16, 0.08, 0.04, 0.02, 0.01 for `r = 1..7` (mean about 2.1 added runs). Extra innings can also be scoreless before the deciding inning, so do not force at least one run per extra inning.
- Margin in extras: `P(m_X = 1 | extras) = 0.70`, `P(m_X = 2) = 0.20`, `P(m_X >= 3) = 0.10` (allocate >= 3 as 3), starting priors.

**Final distributions:**
- `P(home win) = P(M_9 > 0) + P(M_9 = 0) * q_H`; away = complement; no push.
- Final margin: `p_F(m) = P(M_9 = m)` for `|m| >= 1` from non-tied games, plus extras: for each extra margin `j`, add `P(M_9 = 0) * q_H * P(m_X = j)` at `+j` and `P(M_9 = 0) * (1 - q_H) * P(m_X = j)` at `-j`. `p_F(0) = 0`.
- Final total: `P(T_F = t) = P(T_9 = t, M_9 != 0) + sum_{r >= 1} P(T_9 = t - r, M_9 = 0) * rho(r)`.

**Run line +/-1.5:** home -1.5 wins iff `M_F >= 2`; home +1.5 wins iff `M_F >= -1`. No push on half-run lines. **Totals:** over/under/push from `T_F`; listed totals are usually x.5 but integer totals (push possible) occur.

**Seven-inning doubleheaders** (if scheduled): replace "after 9" with "after 7" and refit; flag such games.

---

## 2. Market devigging and consensus

Two-way market with decimal odds `d_1, d_2`. Raw implied `q_i = 1/d_i`, booksum `B = q_1 + q_2`, overround `B - 1`.

### 2.1 Multiplicative (proportional)
`p_i = q_i / B`.
Simple, but it removes vig in proportion to each side's implied probability, which tends to leave favourites slightly overstated and longshots understated when the favourite-longshot bias is present.

### 2.2 Power
Find `k` such that `q_1^k + q_2^k = 1`, then `p_i = q_i^k`.
Solve by bisection on `k in [0.01, 100]`. If `B > 1` then `k > 1`; if `B < 1` (arbitrage or stale side) then `k < 1`; if `B = 1` then `k = 1`.
Since `q_i < 1`, raising to `k > 1` shrinks the smaller `q` by a larger relative factor (`q^{k-1}` is smaller for smaller `q`), so more vig is removed from the longshot. That matches the usual favourite-longshot direction.

### 2.3 Shin
Insider-trading model with parameter `z in [0, 1)`:
`p_i(z) = ( sqrt( z^2 + 4 (1 - z) q_i^2 / B ) - z ) / ( 2 (1 - z) )`.
Choose `z` so that `p_1(z) + p_2(z) = 1`, by bisection on `[0, 0.4]`.
At `z = 0`: `p_i = q_i / sqrt(B)`, and the sum is `sqrt(B)`. So if `B > 1` the root has `z > 0`; if `B <= 1`, set `z = 0` and normalize multiplicatively.
Two-outcome closed form is not required; bisection to 1e-12 is exact enough and generalizes to more outcomes.

### 2.4 Recommendation
- **Primary: Power** for moneylines and alternate lines, where prices are often asymmetric and favourite-longshot bias matters.
- **Multiplicative** is acceptable for tight, symmetric spreads and totals (-110/-110 or close), where all three methods agree to well under 0.5 percentage points.
- **Shin** as a cross-check. If `|p_power - p_shin| > 0.01` on a side, flag the market as method-sensitive and use the more conservative (lower) edge.
- Always devig within a single book (both sides from the same book at the same timestamp). Never pair one book's side with another book's other side.

### 2.5 Sharp consensus
For each book `b` quoting the market, compute its no-vig `p_b` (Power).
Aggregate in logit space:
`logit(p_cons) = sum_b w_b logit(p_b) / sum_b w_b`.
Weight `w_b = s_b * tau_b * l_b`:
- `s_b`: sharpness weight. Starting: designated sharp books (e.g. Pinnacle, Circa) 3.0; major market-making books 1.5; retail books 1.0. Calibrate by each book's closing-line accuracy.
- `tau_b = 0.5 ^ (age_b / h_stale)`: staleness, `age_b` in minutes since the quote updated. `h_stale = 30` minutes pregame (start), `10` within 2 hours of start.
- `l_b`: limit/liquidity factor, `min(1, limit_b / limit_ref)` if limits are known, else 1.
- Drop a book if `age_b > max_age` (start 180 minutes pregame, 30 minutes within 2 hours of start) or if its two sides are timestamped more than 60 seconds apart.
- Require at least 2 books; with 1 book, use it but mark consensus quality "low".
- Outlier guard: drop a book whose `logit(p_b)` is more than 0.35 from the weighted median logit (about 8 probability points near 50%), and record it.

Consensus for spreads/totals: the consensus line is the modal line among sharp books; devig each book at that same line only. Books on a different line are converted to the consensus line with the sport's distribution (section 1) before aggregating, or excluded. Starting rule: exclude off-line books unless fewer than 2 books quote the modal line.

---

## 3. Weighting, blending and factor hooks

### 3.1 Recency weighting vs season and preseason
For a team metric `x` observed in game `g`, with age `a_g` in games (0 = most recent) or days:
`w_g = 0.5 ^ (a_g / h)`,  `x_rec = sum_g w_g x_g / sum_g w_g`.
Starting half-lives `h` (in team games): NFL 6, NBA 15, NHL 15, MLB 25. Days-based alternative: NFL 45, NBA 25, NHL 25, MLB 30.

Blend recency, full current season, and preseason prior:
`x_team = lambda_r * x_rec + lambda_s * x_season + lambda_p * x_pre`, `lambda_r + lambda_s + lambda_p = 1`.
Preseason weight decays with games played `n`: `lambda_p = k_pre / (n + k_pre)`, then split the remainder `1 - lambda_p` as `lambda_r = (1 - lambda_p) * rho`, `lambda_s = (1 - lambda_p) * (1 - rho)`, starting `rho = 0.5`.
Starting `k_pre` (games): NFL 6, NBA 15, NHL 15, MLB 30.

Opponent adjustment: express game metrics relative to opponent strength (e.g. EPA/play minus opponent's season defensive EPA allowed), iteratively if needed. Home/away splits only through a single home-advantage term per sport, shrunk heavily.

### 3.2 Bayesian shrinkage for small samples
`x_shrunk = (n / (n + k)) * x_obs + (k / (n + k)) * mu_0`,
where `n` is the sample size in the metric's natural units and `mu_0` is the prior mean (league average, or the team's preseason projection early in the season).
`k` is the prior strength: roughly `k = sigma_within^2 / sigma_between^2`. Starting priors:

| Metric | Unit of n | k (start) |
|---|---|---|
| NFL offensive/defensive EPA per play | plays | 250 |
| NFL success rate | plays | 200 |
| NBA offensive/defensive rating | possessions | 1500 |
| NHL 5v5 xGF/60 share | minutes | 600 |
| NHL goaltender GSAx per 60 | shots faced | 900 |
| MLB team wRC+ / pitching FIP-type | plate appearances | 500 |
| MLB starting pitcher | batters faced | 300 |

### 3.3 Market-prior anchoring
After injuries and weather are applied to the model, anchor to the sharp no-vig consensus:
`logit(p_blend) = w * logit(p_model) + (1 - w) * logit(p_mkt)`.
`w` is the weight on the model. Starting weights (priors):

| Sport | Moneyline | Spread / puck / run line | Total |
|---|---|---|---|
| NFL | 0.25 | 0.25 | 0.25 |
| NBA | 0.25 | 0.25 | 0.30 |
| NHL | 0.30 | 0.30 | 0.30 |
| MLB | 0.30 | 0.30 | 0.30 |

Market tier adjustments (multiplicative on `w`, then cap `w <= 0.5`):
- Consensus quality low (one book, or stale): multiply `w` by 0.6.
- Confirmed late information the market may not have fully absorbed (lineup/goalie/QB news within the last 30 minutes): multiply `w` by 1.25, and record the reason.
- Early season (before the preseason prior has decayed below 0.5): multiply `w` by 0.8.

Equivalent point-space anchor for the projection itself, used to produce blended lines:
`mu_blend = w * mu_model + (1 - w) * mu_mkt`, where `mu_mkt` is the market line for spreads, or for moneylines the margin implied by inverting the sport's distribution at `p_mkt`. For NFL, invert with the key-number PMF, not the plain normal.

Important: the market used for anchoring must be the price available at prediction time, never the close.

### 3.4 Injury hook (applied before building the distribution)
For each player `i`, value `v_i` = expected contribution above replacement per game, in the sport's scoring units (points, goals, runs), split into offensive value `v_i_off` and defensive value `v_i_def` where relevant.
Status probability of missing the game, `m_i`:
Out 1.00, Doubtful 0.75, Questionable / Game-time decision 0.50, Probable 0.10, Available 0.00 (starting mapping; calibrate from historical status-to-played rates).
Baseline absence already reflected in the team rating: `m_i_base` (share of rating-window games the player missed, weighted by recency).
Team adjustment:
`Delta_team_off = - sum_i v_i_off * (m_i - m_i_base)`, `Delta_team_def = - sum_i v_i_def * (m_i - m_i_base)`.
Apply:
- `mu_H' = mu_H + Delta_H_off + Delta_A_def` (away defense worse means home scores more)
- `mu_A' = mu_A + Delta_A_off + Delta_H_def`
- Margin and total follow from the team means.
Sport notes: NFL starting QB dominates `v_i`; NHL starting goalie is valued in goals saved vs the backup; MLB starting pitcher in runs prevented vs replacement, plus lineup scratches. Cap any single team's total injury adjustment at a sport cap (start: NFL 10 points, NBA 15, NHL 1.5 goals, MLB 2.5 runs) and flag if the cap binds.

### 3.5 Weather hook (outdoor NFL and MLB; skip domes and closed retractable roofs)
`mu_T' = mu_T * PF + b_wind * max(0, wind_mph - wind_0) + b_temp * (temp_F - temp_ref) + b_precip * precip_index + b_snow * snow_flag`
- `PF`: park factor for MLB (1.0 = neutral; 1.0 for NFL).
- Starting priors, NFL totals: `wind_0 = 10`, `b_wind = -0.15` points per mph above 10, `temp_ref = 60`, `b_temp = 0.02` per degree F (cold lowers scoring slightly), `b_precip = -0.5` per unit precip index (0..1), `b_snow = -1.5`.
- Starting priors, MLB totals: `PF` from park factors, `b_temp = 0.03` runs per degree F above `temp_ref = 70`, wind effect depends on direction relative to the field (out to center positive, in negative): `b_wind_out = +0.08`, `b_wind_in = -0.08` runs per mph above 5; rain delay risk `b_precip = -0.2`.
- Variance: `sigma' = sigma * (1 + g_wind * max(0, wind_mph - wind_0))`, `g_wind = 0.005` start. NHL and NBA: no weather hook.
- Weather also shifts margins slightly through style (wind hurts passing teams more); starting coefficient 0, add only if calibrated.

---

## 4. Alerts, sizing, backtesting

### 4.1 Edge measures
For a candidate bet at decimal price `d`:
- `EV = P_win (d - 1) - P_loss` using blended, push-aware probabilities.
- `edge = p_cond_blend - p_novig_cons`.
- Point gap: `gap = |mu_blend_line_equiv - market_line|` in points (NFL, NBA), goals (NHL), runs (MLB), where `mu_blend_line_equiv` is the fair line from the blended distribution (the line where `p_cond = 0.5`).
- Key-number cross (NFL): true if the fair line and market line are on opposite sides of 3 or 7 (spreads), or of a calibrated key total.

### 4.2 Alert tiers (starting thresholds, priors)

| Tier | Min EV | Min edge | Min gap NFL spread | NBA spread | NHL puck line | MLB run line | Min gap totals NFL / NBA / NHL / MLB |
|---|---|---|---|---|---|---|---|
| Watch | 1.5% | 1.5 pts prob | 0.5 | 1.0 | 0.15 | 0.15 | 1.0 / 2.0 / 0.20 / 0.20 |
| Actionable | 3.0% | 2.5 pts prob | 1.0 | 1.5 | 0.25 | 0.25 | 1.5 / 3.0 / 0.30 / 0.35 |
| Strong | 5.0% | 4.0 pts prob | 1.5 | 2.5 | 0.40 | 0.40 | 2.5 / 4.5 / 0.45 / 0.50 |

Rules:
- A tier requires EV AND edge AND gap all at or above that tier's minimum. Moneylines use EV and edge only (no point gap), plus the requirement that the model and market disagree in the same direction as the edge.
- NFL key-number cross of 3 or 7: promote by one tier if the tier's EV and edge are met but the gap is short by no more than 0.5 points.
- Consensus quality low: demote one tier.
- Method-sensitive devig (`|p_power - p_shin| > 0.01`): demote one tier.
- **Sanity cap:** if EV > 12% (spreads/totals) or > 15% (moneylines, longshots), do not alert. Quarantine as "suspect: possible stale feed, wrong line, or missing injury/lineup news" and require a data check.
- Line moved: if the bet price is worse than the consensus by more than 1.5 probability points, recompute EV at the bet price; alert only if it still qualifies.

### 4.3 Fractional Kelly with pushes
Full Kelly fraction of bankroll:
`f* = (b * P_win - P_loss) / (b * (P_win + P_loss))`, `b = d - 1`.
No push: `f* = (b * P_win - P_loss) / b = (P_win (b + 1) - 1) / b`, the standard formula.
If `f* <= 0`, stake 0.
Stake fraction: `f = kappa * f*`, default `kappa = 0.25` (quarter Kelly).
Caps (starting): per bet `<= 1.0%` of bankroll; per slate (all bets settling the same day) `<= 5.0%`; per team/game correlated group `<= 1.5%`. If the slate cap binds, scale that slate's stakes proportionally.
Use the blended probability, and the actual available price. Never size from a quarantined suspect edge.

### 4.4 Backtesting and calibration
All evaluation is walk-forward and out-of-sample. No results exist yet; nothing below is a reported result.

**Protocol**
- Order games by start time. For each prediction, fit or update parameters using only games finished before the prediction timestamp, and use only information (lines, injuries, weather forecasts) timestamped before it.
- Refit cadence: weekly, or every N games; record it.
- Tune thresholds and weights on earlier seasons, evaluate on later seasons never used for tuning. Report by sport, market and season.
- Keep the closing line out of model inputs. Use it only as the evaluation benchmark.
- Record every alert with the price and timestamp it was generated at.

**CLV (closing line value)**
- Probability space: `CLV_prob = p_close_novig(side) - p_bet_novig(side)`, using the same devig method for both. Positive means the market moved toward our side.
- Price / EV space: `CLV_EV = p_close_win * (d_bet - 1) - p_close_loss`, with closing probabilities push-aware. Positive means the bet price beat the fair close.
- Report mean CLV, share of bets with positive CLV, and CLV by tier.

**Brier score** (binary outcomes; exclude pushes, and report how many were excluded):
`BS = (1/N) sum_i (p_i - y_i)^2`.
**Brier skill score** vs a reference (primary reference: sharp closing no-vig probability; secondary: base rate):
`BSS = 1 - BS_model / BS_ref`.

**Log-loss:**
`LL = -(1/N) sum_i [ y_i ln p_i + (1 - y_i) ln(1 - p_i) ]`, with `p_i` clipped to [1e-6, 1-1e-6].

**Calibration / ECE:** bin predictions into `B = 10` equal-width or equal-count bins.
`ECE = sum_b (n_b / N) * | acc_b - conf_b |`, where `acc_b` is the observed frequency and `conf_b` the mean predicted probability in bin `b`. Also plot reliability curves and report calibration slope/intercept from regressing outcomes on `logit(p)` (slope 1, intercept 0 is ideal).

**Also report:** ROI with confidence intervals by bootstrap over games (not individual correlated bets), number of bets, maximum drawdown, and results split by alert tier. Compare blended vs raw model vs market so the value of anchoring is visible.

---

## 5. Pipeline order
1. Ingest schedules, results, odds snapshots, injuries, weather.
2. Team ratings: recency weighting, season/preseason blend, shrinkage (3.1, 3.2).
3. Project team means, margin and total.
4. Injury adjustments (3.4), then weather (3.5).
5. Build sport distribution (section 1), apply OT/SO/extra-innings resolution, produce win/push/loss for each offered line.
6. Devig each book (section 2), build sharp consensus.
7. Anchor model to market (3.3), recompute probabilities from blended projections where anchoring is done in point space.
8. Compute EV, edge, gap; apply tiers, sanity cap and demotions (4.2).
9. Size qualifying alerts with fractional Kelly and caps (4.3).
10. Log everything for walk-forward evaluation (4.4).

---

## 6. Fit with the existing scaffold (read-only review, nothing in the scaffold was changed)

- `data/types.py` `MarketLine.spread_home` uses the same convention as this spec: negative means home favoured, and home covers when `M + spread_home > 0`.
- `markets/odds.py` already implements American/decimal conversion, multiplicative, additive, power and Shin devig, matching section 2. `devig_power` falls back to multiplicative if any implied probability is outside (0, 1), and renormalizes its output, which is harmless. Its search caps `k` at 10; that is fine for normal two-way holds.
- `markets/odds.py` `spread_cover_prob` and `total_over_prob` use a continuous normal with no continuity correction, no push mass and no NFL key numbers. Replace them with the discrete PMFs in section 1 for integer lines and NFL spreads.
- `markets/kelly.py` `expected_value(prob, price) = prob * d - 1` and `kelly_fraction = (b p - q) / b` are correct **when `prob` is the no-push conditional probability** `p_cond = P_win / (P_win + P_loss)`. Passing unconditional `P_win` on a line that can push understates EV. `stake_fraction` caps at `config.KELLY_MAX_STAKE = 0.02`; this spec proposes a 1.0% per-bet cap plus a 5% slate cap. Chief of Staff should pick one.
- `markets/discrepancy.py` currently compares one book at a time, uses a single threshold per sport (`spread_edge_pts`, `total_edge_pts`, `ml_edge_prob`, `min_ev = 0.02`), defaults missing prices to -110, and does not devig spread or total prices before comparing. Section 2.5 consensus, section 4.2 tiers and the sanity cap extend it. Scaffold `margin_sd`/`total_sd`: NFL 13.2/10.2, NBA 12.0/18.0, NHL 2.3/2.1, MLB 3.1/3.2. This spec uses NFL 13.5/10.0 and NBA 12.0/18.5 as starting priors; NHL and MLB use NB dispersion instead of a normal SD, so the scaffold NHL/MLB SDs are only rough fallbacks.
- `models/adjustments.py` injury, weather and trend adjustments currently record summaries without changing projections. Section 3.4 and 3.5 give the formulas to fill them in. Map scaffold statuses "Injured Reserve", "IR", "PUP", "Suspension" to Out (1.00) and "Day-To-Day" to Questionable (0.50).
- `config.py` venue roofs: apply weather for "open"; for "retractable" only when open; "dome" skip; "canopy" (SoFi) is open-sided, so apply wind at a reduced factor (start 0.5) and skip precipitation.
