# Sports Projections Model V2.5 — Wave 2 Quantitative Diagnosis & Specification

Scope: Read-only empirical diagnosis and implementation-ready Wave 2 specification covering `V25_DIRECTIVE.md` Priorities 8 (NBA ML Error Diagnosis), 10 (NHL Wide Intervals & V2.3 Uncertainty-Kelly Diagnosis + Per-Market Uncertainty Separation), and 9 (Pure-NumPy Independent ML Challengers + Nested Chronological Validation).

Constraints: Pure Python stdlib + NumPy / Pandas only (no `scipy`, `scikit-learn`, or `xgboost`). Every diagnostic number below was measured directly from `/workspace/sports-model/output/hist_cache/`, `backtest_v22_report.json`, `backtest_v23_report.json`, and read-only execution of `backtest/runner_v22.py` + `models/simulator.py` across the 2,209 OOS games (NFL 320, NBA 505, NHL 418, MLB 966). All proposed Wave 2 defaults are labeled as **starting priors** to be tuned strictly inside nested chronological validation folds — never on the untouched test split.

---

## 1. NBA ML Error Diagnosis & Wave 2 Fixes (Priority 8)

### 1.1 Headline Gap (505 OOS Games, Jan 1 – Mar 15 2026)

| Metric | V2.2 Ensemble (`p_ens`) | Model A (`pA`) | Model B Elo (`pB`) | Close Proxy (`p_close`) | Gap (`p_ens - close`) |
|---|---:|---:|---:|---:|---:|
| Brier Score | **0.2163** (0.2137 w/ 75/25 blend) | 0.2190 | 0.2156 | **0.2009** | **+0.0154** (+0.0128) |
| Log-Loss | **0.6231** | 0.6293 | 0.6209 | **0.5888** | **+0.0343** |
| Calibration Slope | **1.434** | **1.635** | 1.067 | **0.996** | Under-confident (+0.438) |
| Calibration Intercept | -0.107 | -0.112 | -0.079 | -0.091 | Slight home over-prediction |
| Home Win Rate | 54.78% | 54.33% | 55.48% | 55.90% | Actual = 54.06% |
| Projected Margin Mean / SD | **+1.725 / 4.889** | +1.657 | +1.850 | **+2.142 / 7.764** | **SD compressed 0.63x** |
| Residual `(act - pred)` Mean / SD | **-0.815 / 15.053** | -0.746 / 15.101 | -0.939 / 15.078 | -1.231 / 14.212 | Actual margin SD = 16.498 |

### 1.2 Four Empirical Root Causes

1. **Root Cause 1 — Severe Margin Compression & Under-Confidence (`slope = 1.434`, `SD(bm) = 4.89` vs market `SD(-spread) = 7.76`):**
   - Model projected margins correlate strongly with closing spreads (`r = 0.867`), yet their dispersion is compressed to **63%** of market spread dispersion due to heavy Bayesian shrinkage (`k = 1500` possessions), recency decay, and an assumed `sigma_margin = 14.5` when converting compressed margins to ML probabilities.
   - **Calibration by Probability Decile (`p_ens`):**
     - `[0.2, 0.3]` (`n=20`): `p_ens = 0.263`, `p_close = 0.165`, `actual = 0.100` (gap `-0.163`)
     - `[0.3, 0.4]` (`n=50`): `p_ens = 0.354`, `p_close = 0.284`, `actual = 0.280` (gap `-0.074`)
     - `[0.4, 0.5]` (`n=117`): `p_ens = 0.451`, `p_close = 0.428`, `actual = 0.402` (gap `-0.049`)
     - `[0.5, 0.6]` (`n=145`): `p_ens = 0.554`, `p_close = 0.568`, `actual = 0.552` (gap `-0.003`)
     - `[0.6, 0.7]` (`n=98`): `p_ens = 0.649`, `p_close = 0.709`, `actual = 0.724` (gap `+0.076`)
     - `[0.7, 0.8]` (`n=64`): `p_ens = 0.748`, `p_close = 0.824`, `actual = 0.812` (gap `+0.065`)
     - `[0.8, 0.9]` (`n=11`): `p_ens = 0.827`, `p_close = 0.916`, `actual = 0.636` (small sample)
     - `p_ens` **never** emits `< 0.20` or `>= 0.90`!
   - **Favorite/Underdog Strength Split (`max(p_close, 1-p_close)`):**
     - Toss-up `50–58%` (`n=114`): `BS_ens = 0.2556` vs `BS_cl = 0.2482` (`+0.0075`, `|bm - mkt| = 2.26` pts)
     - Moderate Fav `58–68%` (`n=145`): `0.2450` vs `0.2301` (`+0.0149`, `2.88` pts)
     - Strong Fav `68–80%` (`n=134`): `0.1986` vs `0.1784` (`+0.0202`, `3.90` pts)
     - Heavy Fav `80%+` (`n=112`): `0.1603` vs `0.1419` (`+0.0184`, `5.34` pts)
   - **Margin-to-ML Normal SD Sweep on `bm -> Phi(bm / sd)`:**
     - At `sd = 14.5`: Brier = `0.2174`, LL = `0.6256`, slope = `1.558`
     - At `sd = 12.0`: Brier = `0.2152`, LL = `0.6207`, slope = `1.280`
     - At `sd = 10.0`: Brier = `0.2140`, LL = `0.6188`, slope = `1.056`
     - **Key insight:** Because the empirical residual SD of `act_m - bm` is `15.05`, the right fix is NOT artificially shrinking `sigma_margin` to `10.0` (which would break spread/interval calibration!), but **un-compressing `bm` itself** (fixing player/injury/rest signal + reducing over-shrinkage) so `SD(bm)` approaches ~`7.0–7.5` while `sigma_margin` stays calibrated to residual SD (`~14.2–14.5`).

2. **Root Cause 2 — Silent Injury-Archive Join Failure (`0 / 505` Games Received Historical Injury Adjustments!):**
   - `advanced.nba_injury_report_archive(2026)` contains **156,290 rows** covering **515 games** in Jan 1 – Mar 15 2026, with `team` stored as full team names (`"Golden State Warriors"`, `"Miami Heat"`, etc.).
   - `backtest/runner_v22.py` maps `t_norm = norm_team("nba", str(tm))`, which returns `"GOLDEN STATE WARRIORS"`, `"MIAMI HEAT"`, etc. — whereas `nba_df["abbr_home"]` / `abbr_away` uses 3-letter codes (`"GSW"`, `"MIA"`).
   - **Result:** `inj_by_date_team.get((gdate, h_ab))` silently returned `[]` on **100% of the 505 OOS NBA games**!
   - When properly matched via integer `game_id` (`n = 494` matched games):
     - Superstar Out (`max_impact >= 3.0`, `n=368`): `BS_ens = 0.2204` vs `BS_cl = 0.2065` (`+0.0139`)
     - Key Starter Out (`1.5 <= imp < 3.0`, `n=82`): `BS_ens = 0.2238` vs `BS_cl = 0.2027` (`+0.0211`)
     - No Star Out (`< 1.5`, `n=44`): `BS_ens = 0.1860` vs `BS_cl = 0.1741` (`+0.0119`)
   - And across the **`|p_ens - p_close| >= 15%` slice (`n = 96` games, 19% of slate)** — where missing star/lineup news dominates — `BS_ens = 0.2059` vs `BS_cl = 0.1455` (**`+0.0604` Brier gap, accounting for 75% of the entire `0.0154` deficit!**).

3. **Root Cause 3 — Back-to-Back (B2B) & Rest Differential Under-Adjustment:**
   - Equal rest, non-B2B (`n=243`): `BS_ens = 0.2126` vs `BS_cl = 0.2066` (**gap only `+0.0060`**, residual margin `-0.45` pts).
   - Home B2B (`0` days rest, `n=92`): `BS_ens = 0.2320` vs `BS_cl = 0.2029` (**gap `+0.0291`**, residual margin **`-2.54` pts**!).
   - Away B2B (`0` days rest, `n=100`): `BS_ens = 0.2287` vs `BS_cl = 0.2057` (**gap `+0.0231`**, residual margin **`-1.91` pts**!).
   - Both B2B (`n=31`): `BS_ens = 0.2264` vs `BS_cl = 0.1837` (**gap `+0.0427`**).
   - Home rest advantage `>= 2` days (`n=23`): `BS_ens = 0.2447` vs `BS_cl = 0.1830` (**gap `+0.0616`**, residual `-2.55` pts).

4. **Root Cause 4 — Monthly / Late-Season Tanking & HCA Drift:**
   - `2026-01` (`n=224`): gap `+0.0102` (resid `-0.28` pts); `2026-02` (`n=166`): gap **`+0.0223`** (resid **`-2.54` pts** — post-trade-deadline / All-Star roster turnover & tanking); `2026-03` (`n=115`): gap `+0.0155` (resid `+0.63` pts).
   - Home-court advantage: `bm` mean `+1.725` vs actual `+0.911` (residual `-0.815` pts), while market `-spread` mean was `+2.142` (actual home win rate `54.06%` vs `p_ens 54.78%`). HCA is mildly overstated in 2026 (`~1.5` pts prior vs `~1.0–1.2` empirical), but this is minor compared to Roots 1–3.

### 1.3 Prioritized Wave 2 Fixes for NBA ML (Ordered by Expected Brier Impact)

1. **Fix Injury Archive Team-Abbreviation / `game_id` Join & Wire Player-Level Minutes Redistribution (Expected Brier gain: `-0.005` to `-0.008`):**
   - Join archived injuries via `int(float(game_id))` + `team_id` / `home_team_abbr` / `away_team_abbr` (never raw full-name `team` string). Add a regression assertion that `n_matched_injury_games > 0` in NBA backtests.
   - Apply net absence delta `Delta_m = -sum_i impact_i * (m_i - m_{i,base}) * (min_i / 48)` using separate offensive and defensive impacts, enforcing `sum(expected_minutes) = 240` per team with usage/minutes redistribution to active rotation players.
2. **Un-Compress Team Margin Ratings + Fit Temperature `T < 1` on Validation Fold (Expected Brier gain: `-0.003` to `-0.005`):**
   - Lower NBA rating shrinkage prior from `k = 1500` possessions to starting prior `k = 800` (tune on inner CV fold over `{500, 800, 1100, 1500}`), keep opponent-adjusted net rating (75/25 full-season/recency blend), and verify `SD(bm)` rises from `4.89` toward `6.5–7.5` and calibration slope moves from `1.434` toward `1.00`.
3. **Add Explicit Rest / B2B & Travel Margin Terms (Expected Brier gain: `-0.002` to `-0.003`):**
   - Starting priors (fit via Ridge / inner CV): Home B2B `-1.8` pts, Away B2B `+1.5` pts (for home margin), 3-in-4 nights `±0.7` pts, rest differential capped at `±2` days.
4. **Calibrate Residual Margin SD to `sigma_margin ≈ 14.2–14.5` AFTER Un-Compression:**
   - Once `bm` is un-compressed and injuries/B2B are active, re-estimate `sigma_margin = SD(act_m - bm)` strictly on the training fold. Do not distort `sigma_margin` to compensate for compressed ratings.

---

## 2. NHL Wide Intervals & V2.3 Uncertainty-Kelly Diagnosis (Priority 10)

### 2.1 NHL Overcoverage Diagnosis (`61.7% / 85.9%` Margin, `67.2% / 92.3%` Total vs 50% / 80%)

Empirical measurements on the 418 OOS NHL games (`431` scheduled eval games for raw score stats):

| Quantity | Empirical Actual / Residual | V2.3 Simulator (Current) | Calibrated Simulator (Proposed) |
|---|---:|---:|---:|
| Mean Final Total | **6.395** (`bt = 6.219`) | **6.484** (`+0.265` over `bt`!) | **6.173** (from `bt - 0.28`, unbiased when `bt` unbiased) |
| Total SD (Residual `act_t - bt`) | **2.275** (raw `act_t` SD = 2.267) | **2.684** (**+18% SD / +39% Var!**) | **2.308** (within 1.5% of empirical!) |
| Margin SD (Residual `act_m - bm`) | **2.536** (raw `act_m` SD = 2.585) | **2.672** (+5.4% SD) | **2.623** |
| Team Dispersion `Var(S)/Mean(S)` | **H = 0.959, A = 0.889** (slightly under-dispersed vs Poisson 1.0) | NB `alpha = 25` (`~1.12`, **+12% overdispersed**) | **Poisson (`alpha -> inf`)** (`1.00`) |
| Team Score Correlation `corr(H, A)` | **-0.1196** (negative!) | `rho_ha = +0.05` (wrong sign!) | **`rho_ha = -0.10`** (starting prior) |
| Inclusive `[q25, q75]` / `[q10, q90]` | — | M: **61.7% / 86.6%** (nom mass 66.0%) | T: **67.9% / 92.3%** (nom 59.9%) | M: 61.0% (nom 65.4%) / 86.1% | T: 63.9% (nom 60.7%) / 88.0% |
| **Randomized-PIT 50% / 80% Cov** | Target: **50.0% / 80.0%** | M: 53.6% / 82.1% | T: **59.3% / 84.9%** | **M: 51.4% / 79.2% | T: 52.6% / 77.5%** |

**Three Exact Root Causes of NHL Overcoverage:**
1. **Double-Counting Empty-Net & OT/SO Goals (`runner_v23.py`):** `bt` (`6.219`) is already a full-game projected total, yet `runner_v23.py` passes `mh = 0.5*(bt+bm), ma = 0.5*(bt-bm)` as **60-minute regulation** means into `_simulate_nhl`. The simulator then adds empty-net goals (`e_1to2 = 0.30, e_1to3 = 0.03` on 1-goal regulation leads, ~`+0.11` goals) AND OT/SO (+1 goal on ~16.5% ties, `+0.165` goals), inflating `sim_t_mean` by `+0.265` goals and adding extra variance.
   - **Fix:** Convert full-game `bt` to regulation total before NB sampling via 2-step fixed point:
     $$mu_{T,	ext{reg}} = mu_{T,	ext{full}} - P_{	ext{tie}}(mu_{	ext{reg}}) - P(|M_{	ext{reg}}|=1)cdot(e_{1	o 2} + 2 e_{1	o 3})$$
     (approx. `mu_T_full - 0.28` at league-average scoring).
2. **Wrong Score Correlation Sign & Excess NB Overdispersion:** Empirical NHL score correlation is **`-0.1196`** (score effects & trailing-team asymmetry), and single-team goal variance-to-mean ratios are `0.959` (home) and `0.889` (away) — **not** overdispersed! Using `alpha = 25` (+12% variance) and `rho_ha = +0.05` inflated `Var(T) = Var(H) + Var(A) + 2 Cov(H, A)` to `7.20` vs empirical `5.18` (+39% excess variance).
   - **Fix (starting priors to calibrate on train split):** `nb_dispersion_alpha = 1e5` (Poisson limit), `rho_ha = -0.10`, `e_1to2 = 0.22`, `e_1to3 = 0.02`. This drops `sim_t_sd` from `2.684` to **`2.308`** (vs empirical `2.275`).
3. **Discrete Integer Quantile Lumpiness (Measurement Artifact):** Because NHL margins (`P(|M|=1) = 42.6%`) and totals (`IQR = 3` goals, `[5, 8]`) are small integers, an inclusive interval `[q_25, q_75]` mathematically contains **60%–66% nominal mass**, not 50%.
   - **Fix:** Evaluate discrete interval calibration with **Randomized PIT (Probability Integral Transform)**:
     $$U_i = F_{	ext{sim}}(y_i - 1) + V_i cdot p_{	ext{sim}}(y_i), quad V_i stackrel{	ext{i.i.d.}}{sim} 	ext{Uniform}(0, 1)$$
     For a calibrated discrete distribution, $U_i sim 	ext{Uniform}(0, 1)$, so $P(0.25 le U_i le 0.75) = 0.50$ and $P(0.10 le U_i le 0.90) = 0.80$ exactly. Under the calibrated NHL parameters, Randomized-PIT coverage hits **51.4% / 79.2%** (margin) and **52.6% / 77.5%** (total)! Also report inclusive coverage alongside its *exact discrete nominal mass* $mathbb{E}[F(q_{	ext{hi}}) - F(q_{	ext{lo}} - 1)]$.

---

### 2.2 V2.3 Uncertainty-Kelly Collapse Diagnosis (NFL `+11.29%` → `-1.30%`, Negative Across All 4 Sports)

**Empirical Decomposition (V2.2 Quarter-Kelly vs V2.3 Uncertainty-Kelly on Identical 2,209 OOS Games):**

| Sport | V2.2 Qual Bets | V2.2 Flat ROI | V2.2 QK (Greedy Asc) | V2.2 QK (Greedy Desc) | V2.2 QK (Proportional) | V2.3 Qual Bets | V2.3 Flat ROI | V2.3 Unc-Kelly (Prop) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **NFL** | 343 | **-5.99%** | **+11.29%** | **-14.36%** | **-5.90%** | 340 (343) | -7.48% (-9.41%) | **-1.30%** (-3.35%) |
| **NBA** | 501 | **-8.05%** | -13.38% | — | — | 517 | -8.77% | **-14.50%** |
| **NHL** | 429 | **-2.73%** | -6.89% | — | — | 402 | -3.38% | **-4.79%** |
| **MLB** | 1,076 | **-1.36%** | -5.53% | — | — | 1,093 | -4.01% | **-6.83%** |

**Five Exact Root Causes Found in Code & Data:**

1. **V2.2 NFL `+11.29%` Was a Greedy Alphabetical-Cap Artifact (NOT Genuine Alpha):**
   - `backtest/runner.py::_simulate_kelly_portfolio()` sorts bets by `(date, game_id, market)` and applies `per_day_cap = 5%` greedily first-come-first-served. On busy NFL Sundays (up to 18 bets/day), it took the first **202 bets** alphabetically (which happened to have `+3.72%` flat ROI) and **dropped 141 bets** (which had `-19.92%` flat ROI!).
   - Reversing the sort order (`descending`) flips V2.2 NFL from **`+11.29%` to `-14.36%`** (a **25.65% swing** purely from alphabetical tie-breaking!). Under fair proportional day-cap scaling, V2.2 NFL Quarter-Kelly is **`-5.90%`**, so V2.3's proportional Uncertainty-Kelly (`-1.30%`) actually **lost less** than fair V2.2 Quarter-Kelly.
2. **Negative Underlying Flat EV Across All 4 Sports (Especially `watch` Tier):**
   - No Kelly variant can turn negative-EV bets positive. Against closing-line proxies, `watch` tier (`EV >= 1.5%`) has negative flat ROI in all 4 sports: NFL `-11.89%` (`n=136`), NBA `-7.26%` (`n=218`), NHL `-0.59%` (`n=196`), MLB `-1.74%` (`n=408`). Even `actionable` is negative in NFL (`-9.57%`), NBA (`-25.18%`), NHL (`-1.39%`). **Recommendation:** Never stake real or paper-portfolio capital on `watch` tier; keep `watch` as research-only monitoring.
3. **Moneyline Uncertainty & Agreement Applied to Spreads and Totals (`runner_v23.py` Lines 459–506):**
   - `runner_v23.py` computes `ens_ml` (from `pA_ml, pB_ml`) and passes `ens_ml["v_epi"]`, `ens_ml["agreement_score"]`, and `ens_ml["sizing_haircut"]` into **spread** and **total** tiering and `uncertainty_kelly`! Spread and total epistemic uncertainty were never computed.
4. **Double-Penalization of `v_epi` in Sizing:**
   - `uncertainty_kelly` simultaneously applies `shrink = 1 / (1 + c * (v_epi + v_dq) / e^2)` AND `h_agree = 1 / (1 + v_epi / 0.0025)`, squaring the disagreement penalty (average `shrink ≈ 0.45–0.50` times `h_agree ≈ 0.70` in NFL/NBA).
5. **Mismatched Stacking Temperature Applied to Joint-Sim Probabilities (`runner_v23.py` Lines 413, 450, 489):**
   - `p_sim_raw` (from simulating the already-blended `(bm, bt)`) is passed through `combine_ensemble([p_sim_raw], [1.0], mode="logit", temperature=stack_mkt["temperature"])` using a temperature fitted to V2.2's analytical `(pA, pB)` logit pool. This shifted bet selection and worsened V2.3 flat ROI (NFL `-5.99% → -7.48%`, MLB `-1.36% → -4.01%`).

---

### 2.3 Exact Per-Market Uncertainty Separation & Corrected Sizing Spec

Strictly separate **predictive event variance** (outcome randomness of the game) from **probability estimation uncertainty** (how uncertain the model is about $hat{p}_k$ for market $k in {	ext{ML}, 	ext{spread}, 	ext{total}}$):

1. **Predictive Event Variance (Score Outcome Randomness — NEVER fed into Kelly `Var(p)`):**
   $$sigma^2_{	ext{event}, M} = 	ext{Var}_{	ext{sim}}(M_f), qquad sigma^2_{	ext{event}, T} = 	ext{Var}_{	ext{sim}}(T_f), qquad 	ext{Var}_{	ext{aleatoric}}(Y_k) = hat{p}_k(1 - hat{p}_k)$$
   Used **only** for score prediction intervals, distribution coverage diagnostics, and game-outcome simulation.

2. **Market-Specific Probability Estimation Uncertainty $	ext{Var}(hat{p}_k)$ (Used for Conservative EV & Kelly Shrinkage):**
   For each market $k in {	ext{ML}, 	ext{spread}, 	ext{total}}$ separately:
   $$	ext{Var}(hat{p}_k) = V_{	ext{epi}, k} + V_{	ext{param}, k} + V_{	ext{dq}, k} + V_{	ext{scen}, k}$$
   - **Sub-model disagreement ($V_{	ext{epi}, k}$):** Computed strictly from market-$k$ probabilities ${p_{k,m}}_{m=1}^K$ of the market-independent sub-models (A, B, C):
     $$V_{	ext{epi}, k} = sum_{m=1}^K w_{k,m} left(p_{k,m} - ar{p}_k
ight)^2, qquad ar{p}_k = sum_m w_{k,m} p_{k,m}$$
   - **Parameter / rating estimation uncertainty via Delta Method ($V_{	ext{param}, k}$):**
     Let $sigma^2_{hat{mu}_M}$ and $sigma^2_{hat{mu}_T}$ be the estimation variances of the projected margin and total (from cluster-bootstrap refits or analytical shrinkage variance $sigma^2_{	ext{resid}} / (n_{	ext{eff}} + k)$). Map to each market's probability scale via the local density:
     - **Continuous sports (NFL, NBA):**
       $$V_{	ext{param, ML}} approx left(rac{phi(hat{mu}_M / sigma_M)}{sigma_M}
ight)^2 sigma^2_{hat{mu}_M}, qquad V_{	ext{param, spread}}(s_H) approx left(rac{phi((hat{mu}_M + s_H)/sigma_M)}{sigma_M}
ight)^2 sigma^2_{hat{mu}_M}$$
       $$V_{	ext{param, total}}(u) approx left(rac{phi((u - hat{mu}_T)/sigma_T)}{sigma_T}
ight)^2 sigma^2_{hat{mu}_T}$$
       *(Verified within 1.3% relative error against 200,000-draw Monte Carlo.)*
     - **Discrete count sports (NHL, MLB) or NFL key numbers (exact finite-difference sensitivity):**
       $$rac{partial p_k}{partial mu} approx rac{p_k(hat{mu} + delta) - p_k(hat{mu} - delta)}{2delta}, qquad V_{	ext{param}, k} = left(rac{partial p_k}{partial mu}
ight)^2 sigma^2_{hat{mu}}$$
       using $delta = 0.25$ pts (NFL/NBA) or $delta = 0.05$ goals/runs (NHL/MLB) with common random numbers (same game seed).
   - **Data-quality uncertainty ($V_{	ext{dq}, k}$):** Map score-scale `data_quality_variance` $sigma^2_{	ext{dq}}$ into market $k$ using the same squared sensitivity $(partial p_k / partial mu)^2 sigma^2_{	ext{dq}}$ (instead of an arbitrary flat constant).
   - **Availability scenario uncertainty ($V_{	ext{scen}, k}$):** From the weighted scenario mixture, $V_{	ext{scen}, k} = sum_s pi_s (p_{k,s} - p_{k,	ext{mix}})^2$.

3. **Corrected Sizing & Portfolio Safeguards:**
   - **Single uncertainty haircut (remove double-counting):** Use `var_p = Var(p_hat_k)` in the Baker–McHale shrinkage factor $S_k = rac{1}{1 + c cdot 	ext{Var}(hat{p}_k) / e_k^2}$ (starting $c = 1.0$) and **set `h_agree = 1.0`** whenever $V_{	ext{epi}, k}$ is already inside `var_p`! Keep `agreement_score` exclusively for tier demotion.
   - **Conservative EV gate:** Compute $hat{p}_{k,	ext{cons}} = 	ext{clip}(hat{p}_k - z_{	ext{cons}} sqrt{	ext{Var}(hat{p}_k)}, 10^{-6}, 1-10^{-6})$ (starting $z_{	ext{cons}} = 1.0$) and $	ext{EV}_{	ext{cons}} = P_{	ext{win,cons}}(d-1) - P_{	ext{loss,cons}}$. Require $	ext{EV}_{	ext{cons}} > 0$ for any `actionable` or `strong` paper position.
   - **Stake formula:**
     $$f_k = min!left(kappa cdot f^*_{	ext{push}}(P_{	ext{win}}, P_{	ext{loss}}, d) cdot rac{1}{1 + c cdot 	ext{Var}(hat{p}_k)/e_k^2},; 	ext{cap}_{	ext{bet}}
ight)$$
     with $kappa = 0.25$, $	ext{cap}_{	ext{bet}} = 1.0%$, $	ext{cap}_{	ext{game}} = 1.5%$, $	ext{cap}_{	ext{day}} = 5.0%$.
   - **Proportional slate capping ONLY:** Replace greedy alphabetical capping in `_simulate_kelly_portfolio` with `apply_exposure_caps` (proportional scaling by game, then by day) so backtest and live portfolio rules are 100% order-invariant and identical.
   - **Watch tier:** Set stake = `0.0` (monitoring only); stake only `actionable` and `strong` tiers.

---

## 3. Independent Pure-NumPy ML Challengers Spec (Priority 9)

All three challengers use **Python stdlib + NumPy / Pandas only** (zero `scikit-learn`, `xgboost`, `scipy`), fit strictly inside each walk-forward fold, and standardize features using **training-fold mean and SD only** ($	ilde{x}_{ij} = (x_{ij} - mu_{j,	ext{train}}) / max(sigma_{j,	ext{train}}, 10^{-12})$).

### 3.1 Challenger C1 — L2-Regularized Logistic Regression (ML / Spread / Total Probabilities)

- **Model:** $p_i(eta) = sigma(eta_0 + 	ilde{x}_i^	op eta_{1:p})$, with $sigma(z) = (1 + e^{-z})^{-1}$ and $	ilde{X}_{	ext{aug}} = [mathbf{1}, 	ilde{X}] in mathbb{R}^{n 	imes (p+1)}$.
- **Penalized Negative Log-Likelihood (intercept unpenalized):**
  $$J(eta) = rac{1}{n}sum_{i=1}^n left[log(1 + e^{z_i}) - y_i z_i
ight] + rac{1}{2n}eta^	op P_lambda eta, qquad P_lambda = 	ext{diag}(0, lambda, dots, lambda)$$
  Use `np.logaddexp(0.0, z)` with `z = np.clip(X_aug @ beta, -30.0, 30.0)` for overflow safety.
- **Closed-form Gradient & Hessian:**
  $$g(eta) = rac{1}{n}	ilde{X}_{	ext{aug}}^	op (p - y) + rac{1}{n} P_lambda eta, qquad H(eta) = rac{1}{n}	ilde{X}_{	ext{aug}}^	op W 	ilde{X}_{	ext{aug}} + rac{1}{n} P_lambda + 10^{-9} I$$
  where $W = 	ext{diag}(max(p_i(1 - p_i), 10^{-9}))$.
- **Solver (Damped Newton–Raphson / IRLS with Backtracking Line Search):**
  1. Initialize $eta^{(0)} = mathbf{0}$.
  2. Solve $H(eta^{(t)}) Delta = g(eta^{(t)})$ via `np.linalg.solve`.
  3. Backtrack $alpha in {1, 	frac{1}{2}, 	frac{1}{4}, dots}$ until $J(eta^{(t)} - alpha Delta) le J(eta^{(t)}) + 10^{-12}$.
  4. Stop when $|alpha Delta|_infty < 10^{-9}$ or $t = 50$ (typically converges in 6–10 iterations).
- **Tuning grid (starting prior):** $lambda in {0.1, 0.5, 1.0, 3.0, 10.0, 30.0, 100.0}$.

### 3.2 Challenger C2 — L2-Regularized Ridge Regression (Margin & Total)

- **Closed-form Solution (intercept unpenalized):**
  $$hat{eta} = left(	ilde{X}_{	ext{aug}}^	op 	ilde{X}_{	ext{aug}} + P_lambda
ight)^{-1} 	ilde{X}_{	ext{aug}}^	op y, qquad P_lambda = 	ext{diag}(0, lambda, dots, lambda)$$
  Solved via `np.linalg.solve` (never explicit matrix inversion).
- **Residual SD & Probability Conversion:**
  $$hat{sigma}_{	ext{resid}} = sqrt{rac{1}{max(n - 	ext{df}_{	ext{eff}}, 1)} sum_{i=1}^n (y_i - hat{y}_i)^2}, qquad 	ext{df}_{	ext{eff}} = 	ext{tr}!left(	ilde{X}_{	ext{aug}}(	ilde{X}_{	ext{aug}}^	op 	ilde{X}_{	ext{aug}} + P_lambda)^{-1}	ilde{X}_{	ext{aug}}^	op
ight)$$
  Feed $(hat{mu}_M, hat{mu}_T, hat{sigma}_{	ext{resid}})$ into the V2.3 joint simulator (Section 2.1 / `models/simulator.py`) so C2 produces 100% mutually consistent ML, spread, and total probabilities.
- **Tuning grid (starting prior):** $lambda in {1, 5, 15, 50, 150, 500}$.

### 3.3 Challenger C3 — Out-of-Fold Residual Model (`GBM-Lite` Depth-1/2 Booster & Interaction Ridge)

- **Target (strictly out-of-fold residuals — zero in-sample leakage):**
  $$r_i = y_i - hat{y}_{i,	ext{fund}}^{	ext{OOF}}$$
  where $hat{y}_{i,	ext{fund}}^{	ext{OOF}}$ is Model A's chronological out-of-sample prediction for game $i$ generated using only games completed before $t_{	ext{pred}}(i)$.
- **Option C3a (Interaction Ridge):** Fit C2 on $r_i$ using explicit domain interaction features: `rest_diff × travel_dist`, `b2b_flag × pace_diff`, `wind_mph × pass_rate` (NFL), `wind_out × park_factor` (MLB), `off_rating_H × def_rating_A`, and `|mA - mB|`.
- **Option C3b (Pure-NumPy `GBM-Lite` Depth-1/2 Regressor):**
  1. Initialize $hat{r}^{(0)} = 0$. For boosting rounds $m = 1 dots M_{max}$ (starting $M_{max} = 100$, shrinkage $eta = 0.05$, L2 leaf penalty $lambda_{	ext{leaf}} = 10.0$, minimum leaf size $n_{min} = 25$):
  2. Compute negative gradients (residuals) $g_i = r_i - hat{r}_i^{(m-1)}$ (for squared error, Hessians $h_i = 1$).
  3. For each feature $j$ and candidate quantile split threshold $	au in 	ext{quantiles}(X_{cdot,j}, {0.1, dots, 0.9})$:
     $$	ext{Gain}(j, 	au) = rac{1}{2}left[rac{G_L^2}{H_L + lambda_{	ext{leaf}}} + rac{G_R^2}{H_R + lambda_{	ext{leaf}}} - rac{(G_L + G_R)^2}{H_L + H_R + lambda_{	ext{leaf}}}
ight] - gamma$$
     where $G_L = sum_{i in L} g_i$, $H_L = |L|$, and starting complexity penalty $gamma = 0.0$. For depth-2, recurse once on $L$ and $R$ if $|L| ge 2 n_{min}$.
  4. Optimal leaf value: $v_L = rac{G_L}{H_L + lambda_{	ext{leaf}}}$. Update $hat{r}^{(m)} = hat{r}^{(m-1)} + eta cdot T_m(x)$.
  5. **Early stopping:** Monitor validation MSE on the inner chronological holdout; stop if no improvement for `patience = 10` rounds.
- **Final C3 prediction:** $hat{y}_{i,	ext{C3}} = hat{y}_{i,	ext{fund}} + hat{r}_i$, converted to probabilities via the V2.3 joint simulator.

### 3.4 Feature Set (Strictly Market-Independent for Model C)

- **Shared:** Opponent-adjusted season & recency efficiency, Elo rating & diff, rest days, B2B flags, 3-in-4 / short-week flags, travel distance, home/neutral indicator, season progress fraction, small-sample shrinkage factor $k/(n+k)$.
- **Sport-specific:** NFL (pass/rush EPA split, success rate, pace, QB impact delta, wind/temp/precip); NBA (net rating, pace, 240-min rotation injury delta, 3PA/FTr profile); NHL (5v5 xGF/60, xGA/60, PP/PK xG, shrunk goalie GSAx, B2B backup indicator); MLB (starter xFIP/FIP, lineup wOBA, bullpen FIP & 3-day workload, park factor, wind vector).
- **Market-independence rule:** Closing odds and prediction-time odds are **excluded** from C1/C2/C3 features so Model C remains genuinely independent of Model D.

### 3.5 Nested Chronological Validation & Promotion Gate

1. **Dual-Timestamp Anti-Leakage:** Every feature row satisfies $max(t_{	ext{source}}, t_{	ext{retrieval}}) le t_{	ext{pred}}(g)$; every training row satisfies $t_{	ext{end}}(g_{	ext{train}}) < t_{	ext{pred}}(g)$.
2. **Outer Loop (Expanding Walk-Forward OOS):** Refit at weekly (or 5-day) boundaries on all completed games prior to the boundary. Never peek at future games or closing lines.
3. **Inner Loop (Chronological Time-Series CV for Hyperparameters):** Inside each outer training window of length $N_{	ext{tr}}$, create $K_{	ext{in}} = 3$ expanding chronological folds (e.g., train `[0..50%] → val [50%..67%]`, `[0..67%] → [67%..83%]`, `[0..83%] → [83%..100%]`) with a 1-day embargo between train and val. Fit feature standardization strictly inside each inner training fold. Select $(lambda, M, eta, 	ext{depth})$ minimizing mean inner-CV Log-Loss (C1) or RMSE (C2/C3).
4. **Independence & Promotion Gate (ALL must pass on the untouched chronological test period before non-zero stacking weight is granted):**
   - **Pairwise error correlation:** $	ext{corr}(p_{	ext{C}} - y, p_m - y) le 0.95$ against both Model A and Model B (otherwise redundant).
   - **Strict OOS Improvement:** Adding C to the `{A, B}` simplex stack improves OOS **Log-Loss AND Brier Score** vs the `{A, B}` baseline on the identical game set.
   - **Statistical Significance:** Paired **cluster-by-date bootstrap** ($B = 10{,}000$ replicates) yields one-sided $p < 0.05$ on $Delta	ext{Log-Loss} < 0$ (and $Delta	ext{Brier} < 0$ does not fail).
   - **Market Process Check:** Mean probability-space CLV $> 0$ on qualifying `actionable`/`strong` signals (and no degradation of ECE > 0.005).
   - **Fail-safe:** If C fails any gate for a sport/market, retain `{A, B}` with weight $w_C = 0$ and log the failed experiment transparently per Directive Section 14/21.
