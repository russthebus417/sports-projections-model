# Sports Projections Model — Development Status (V2.5 Wave 1)

**Last updated:** Friday, December 25, 2026 (America/New_York)
**Backup created:** `/workspace/sports-model-backup-v2.4/` and `/workspace/sports_model_pre_v25.sqlite`
**Offline verification command:** `./scripts/run_offline_tests.sh` or `python3 run.py test-offline` (11/11 suites passing, 0 external network calls)

---

## V2.5 Wave 1 — Core Integrity & Reproducibility (Before vs. After)

| Priority | Defect Audited (Before V2.5) | V2.5 Fix (After) | Verification |
|---|---|---|---|
| **P1: Unified Pipeline** | `run.py::_apply_live_ensemble()` blended margins with spread weights while `backtest/runner_v22.py` used ML weights; live vs historical calibration/tiers/sizing diverged. | Created authoritative `models/pipeline.py` (`canonical_ensemble_blend`, `run_game_pipeline`, `finalize_slate`) used by `run.py`, backtest runners, `evaluate.py`, and `dashboard.py`. | `test_p1_live_vs_historical_parity` proves bit-for-bit identical predictions, probabilities, EV, tiers, and final paper stakes from identical frozen inputs. |
| **P2: Scenario Mixture** | `attach_simulation()` computed `scenario_mixture` while leaving `active_sim = base_sim`; unweighted quantiles; possible double-counting of injuries; `proj.home_win_prob` could stay at 75% while sim said 58.18% and mixture 57.94%. | `active_sim` IS the weighted scenario mixture (`SimResult.weights`); exact `weighted_quantiles()` and weighted settlement for unequal `p_out`; `baked_in_base` guard + ensemble-weight scaling + individual `off_impact`/`def_impact`; `proj` synchronized directly to `active_sim` for 100% mutual consistency. | `test_p2_scenario_mixture_active_sim_unequal_pout_and_consistency` passes across unequal `p_out=0.75` and synthetic 75% trap. |
| **P3: Exposure Caps & Immutable Ledger** | `run.py` persisted `prediction_snapshots` and `discrepancies` BEFORE `kelly.apply_slate_caps()`, causing PHI @ LAL dashboard stakes of 1.68% vs CLI 1.50%; drift downgrades ran only in dashboard presentation. | Enforced strict order in `finalize_slate()` -> `_persist_finalized_slate()`: predictions -> discrepancies -> data-quality & drift safeguards -> dedupe -> 1.0%/1.5%/5.0% caps -> persist -> publish. Added Migration v4 immutable `paper_positions` & `evaluated_markets` tables + SQLite `BEFORE UPDATE/DELETE` triggers on all 3 ledgers. | Live PHI @ LAL now shows **0.75% + 0.75% = 1.50%** on BOTH CLI and dashboard (`dashboard.html` = 69.5 KB); `test_p3_exposure_caps_dashboard_equality_drift_and_immutability` verifies triggers & model-registry deletion isolation. |
| **P4: Timestamp Leakage** | NBA historical runner used a fixed `22:00 UTC` daily injury cutoff regardless of tip-off time. | Added `prediction_time_for_game(start_utc, horizon)` (`T-24h`, `T-6h`, `T-1h`, `T-15m`), `validate_feature_as_of()`, and `filter_injuries_as_of()` in `backtest/guards.py`, replacing `22:00 UTC` in `runner_v22.py` and `runner_v23.py`. Missing historical start timestamps explicitly labeled `unreconstructed`. | `test_p4_game_specific_timestamps_afternoon_tz_sameday_delayed` verifies afternoon games, timezone boundaries, same-day games, delayed starts, and `unreconstructed` tagging. |
| **P5: Independent Sportsbook Data** | Consensus included the evaluated book; Action Network parser could overwrite main lines with alts or pair mismatched sides; missing `source_updated_utc` vs `captured_utc` separation. | Implemented leave-one-book-out `build_consensus_excluding()` (when >= 2 other books exist), `n_eff_books`, `source_updated_utc` / `unknown_source_timestamp`, strict same-event/same-line main-vs-alt pairing, opposing-price & cross-market ML/spread validation with automatic market quarantine (e.g. BetMGM). | `test_p5_leave_one_out_and_actionnetwork_betmgm_quarantine` + live scan confirm DraftKings/Caesars excluded from own consensus & BetMGM quarantined. |
| **P6: Trustworthy Grading** | `evaluate.forecast_prob()` reconstructed spread/total probs from analytical PMFs; `find_closing_quote()` could count the original entry quote as closing evidence; `runner_v23.py` could duplicate prior game's record when a game had no new record. | Persisted exact simulation `evaluated_markets` per snapshot; `forecast_prob()` grades stored simulation probabilities first; `find_closing_quote()` strictly requires `captured_at > entry_captured_at`; grades immutable `paper_positions` with duplicate-evaluation prevention; fixed `runner_v23.py` wrapper length check. | `test_p6_exact_stored_prob_grading_and_no_entry_quote_clv` + 11/11 `test_v24_grading_dashboard.py` tests pass. |
| **P13: Reproducibility & Bundle** | Hardcoded season defaults (`2026`, `"2026-27"`); silent equal-weight/Elo fallbacks; missing `requirements.txt`, offline fixtures, and omitted modules in bundle. | Added `config.resolve_season()` across all 4 sport engines; explicit `degraded_reasons` on fallback weights/Elo; added pinned `requirements.txt`, `tests/fixtures/v25_offline_fixture.json`, `scripts/run_offline_tests.sh` / `python3 run.py test-offline`, and complete secret-free `sports-model-bundle.html`. | `./scripts/run_offline_tests.sh` passes 11/11 suites offline; bundle verified complete with 0 secrets. |

---

# Sports Projections Model — Development Status

**Current Phase:** V2.0 — Reliability and Infrastructure (**COMPLETE**)
**Last Updated:** December 25, 2026 (ET)
**Checkpoint Backup:** `/workspace/sports-model-backup-v1-multibook/`

---

## V2.0 Completed Scope

### 1. Confirmed Source-Code Bugs Found & Fixed
1. **Generic NBA injury impact values (`models/nba.py`)**
   - *Before:* Flat `1.35 * miss_prob * baked` applied identically to superstars (Luka Dončić, Joel Embiid, LeBron James, Stephen Curry) and 3-minute end-of-bench players (Amari Williams), plus 0-GP players whose absence was already baked into team ratings.
   - *Fix:* Integrated free `pbpstats` 2026-27 player totals (`advanced.nba_player_totals`, persistent `EntityId`, Unicode-normalized name matching). Implemented `estimate_nba_player_impact()` combining shrunk minutes share, box-score production + efficiency (TS%), role floor for defensive starters, and shrunk on-court +/- per 100 possessions (bounded `[0.0, 6.5]` pts; `0.0` for `<50` season minutes or 0-GP absences already reflected in team ratings). Split injury impact 70% offense / 30% defense so totals are also adjusted realistically.
2. **NBA recent-form unit mismatch (`models/nba.py`)**
   - *Before:* Subtracted `season_net` (points per 100 possessions) from `rec_net` (raw points per game).
   - *Fix:* Converted HFA-adjusted recent scoring margin to per-100-possession units (`rec_net * 100.0 / max(s_pace, 85.0)`) before blending.
3. **Disconnected MLB probable pitcher pipeline (`run.py` -> `models/mlb.py`)**
   - *Before:* `run.py` `collect()` never fetched MLB Stats API probable pitchers or populated `ctx.extra["home_pitcher_id"]` / `ctx.extra["away_pitcher_id"]`, causing live MLB scans to silently fall back to `LG_FIP, "TBD"`.
   - *Fix:* Wired `_mlb_probable_pitchers_by_matchup(day_iso)` in `run.py` `collect()`, mapping MLB team IDs to normalized abbreviations and passing probable pitcher IDs/names into `ctx.extra`. Verified end-to-end on Sept 20, 2026 (15 MLB games; real starters & shrunk FIPs populated).
4. **Sportsbook quote ages ignored / hardcoded to zero (`markets/consensus.py`, `markets/discrepancy.py`, `data/multibook_free.py`, `data/types.py`)**
   - *Before:* `build_consensus()` ignored quote timestamps and staleness cutoffs; `_consensus_for_lines()` hardcoded `"age_minutes": 0.0`; Action Network parser did not preserve cache retrieval timestamps.
   - *Fix:* Added `captured_utc` and `timestamp_source` (`source_timestamp | retrieval_fallback`) to `MarketLine`, preserved cache file mtime in `multibook_free.py`, implemented `quote_age_minutes()` + `quant_defaults.json` exponential staleness decay (30m pregame / 10m within 2h) and staleness cutoff (180m pregame / 30m within 2h) in `build_consensus()`, added duplicate-book deduplication (`dedupe_lines()`), and fixed `_consensus_for_lines()`.
5. **NFL backtest defects (`backtest_nfl.py`)**
   - *Before:* Hardcoded `start_utc=datetime(2026, 10, 1)` for every game; fed observed post-game weather from `games.csv` without disclosure; omitted historical injury reports; reported `n_games: 158` (excluding 2 ties) while ATS and O/U summed to 160 games.
   - *Fix:* Parsed real kickoff UTC timestamps from `gameday` + `gametime` (ET -> UTC); defaulted to strict no-observed-weather mode (`use_observed_weather=False`, with `--observed-weather` sensitivity flag); reconstructed weekly pre-game injuries strictly from `nflverse_injuries(season)` filtered to `week == w` with persistent `gsis_id`; reported explicit per-market sample sizes (`n_games_total`, `n_games_ml`, `n_games_ml_ties_excluded`, `n_games_spread`, `n_games_total_ou`).
6. **Config, sign-consistency & data-quality gaps (`quant_defaults.json`, `markets/discrepancy.py`)**
   - Reconciled stale `scaffold_config_py_max_stake: 0.02` in `quant_defaults.json` to `0.01` matching `config.KELLY_MAX_STAKE`.
   - Fixed `Discrepancy.best_line` on away spreads to report away-side sign (`-ln.spread_home`) matching `market_value`.
   - Enforced `max_price_worse_than_consensus_prob` (`0.015`) in `find_discrepancies()`.
   - Wired `Projection.data_degraded` into `_classify_tier()` to demote alert tiers by 1 when fallbacks or missing feeds occur.

### 2. Audited & Verified Already Clean
- Spread sign conventions (`spread_home < 0` = home favored; `proj_margin_home > 0` = home favored).
- Over/under and home/away price assignments across ESPN, Action Network, and The Odds API.
- PMF normalization (`sum == 1.0`) and push-aware settlement across NFL, NBA, NHL, and MLB.
- NFL `home_win_prob` already uses `conditional_win_prob(w, l)`.
- Home-field advantage applied once per game in all four sport engines.

### 3. Standardized Data Infrastructure & Schema Migration (Section 3)
- Created `data/quality.py` (`DataProvenance`, `DataQuality`, `parse_iso_utc`, `quote_age_minutes`).
- Extracted persistent ESPN athlete IDs (`espn:{id}`) from athlete links in `data/espn.py`, alongside `nba:{EntityId}`, `gsis:{gsis_id}`, and `mlb:{pitcher_id}`.
- Deduplicated `espn.scoreboard()` by `event_id`.
- Added idempotent SQLite schema migration (`SCHEMA_VERSION = 2`) in `storage/db.py` adding `schema_migrations`, `prediction_snapshots`, and timestamp/data-quality columns on existing `sports_model.sqlite` without data loss.

---

## Remaining Limitations (To Address in V2.1–V2.4)
- **NFL backtest weather:** Archived pre-game historical weather forecasts are not yet stored; `backtest_nfl.py` runs in strict no-observed-weather mode (dome/indoor only).
- **NBA/NHL/MLB multi-season backtests:** Only NFL 2026 walk-forward backtest is automated so far; multi-season historical validation across all 4 sports is Phase V2.1.
- **BetMGM Action Network NBA ML quirk:** Action Network's free BetMGM NBA moneylines (e.g., `BOS -180` vs `-225` elsewhere) can slip below `ML_OUTLIER_LOGIT = 0.6`; tightening `ML_OUTLIER_LOGIT` toward `quant_defaults.json`'s `0.35` should be validated in V2.1 (or mitigated by adding `ODDS_API_KEY` for Pinnacle/BetOnline).
- **NBA player impact v2 vs full EPM/RAPM:** Current `pbpstats` player impact is a strong box-score + shrunk +/- proxy; full minutes redistribution, on/off RAPM/EPM modeling, and confirmed starting lineups belong to Phase V2.2.
- **NHL confirmed goalies:** Still relies on MoneyPuck team starter proxy unless a live goalie feed is added in V2.2.

---

## Next Priorities
1. **V2.1 — Historical Validation:** Multi-season walk-forward backtests across NFL, NBA, NHL, and MLB reproducing the full live pipeline, calibrating SD priors, market-anchor weights, and outlier thresholds (`ML_OUTLIER_LOGIT`).
2. **V2.2 — Predictive Modeling:** Full player-level impact & minutes redistribution (NBA), QB/unit EPA deltas (NFL), confirmed starting goalies (NHL), handedness/platoon/bullpen fatigue (MLB), plus independent sub-model ensemble (efficiency + Elo + situational).
3. **V2.3 — Simulation & Uncertainty:** Joint scoring simulations, availability scenarios for Questionable stars, uncertainty intervals.
4. **V2.4 — Automation & Dashboard:** Automated game grading, champion/challenger evaluation, mobile-friendly dashboard.

---

## Phase V2.1 — Historical Validation (Completed Dec 25, 2026)

### Backup Checkpoint
- Clean V2.0 backup saved at `/workspace/sports-model-backup-v2.0/` before V2.1 edits.

### Built & Verified
- **`backtest/guards.py`:** Strict walk-forward no-leakage guards (`validate_record_as_of` dual-timestamp check, `assert_completed_games_only`, `assert_no_closing_line_as_input`, `assert_chronological_splits`, `assert_independent_reference_book`, and stateful `WalkForwardGuard` audit tracking `cannot_be_reconstructed` inputs).
- **`backtest/metrics.py`:** Full pure-Python + NumPy V2.1 evaluation suite matching `v2_quant_spec.md` §§1.2–1.8: push-aware settlement, CLV (prob/m2m/push-aware EV), Brier/BSS, Log-Loss/LLS, 10-bin ECE/MCE/decile ECE/Wilson CIs/IRLS calibration slope-intercept, scoring MAE/RMSE/bias & 50%/80%/95% coverage, equity curve, max drawdown (% and units, bet & day duration), Sharpe/Sortino, ROI by edge bucket & tier (min-sample 100 flag), paired cluster-by-date bootstrap (B=10,000), and Holm correction.
- **`backtest/historical_data.py`:** Locally cached (`output/hist_cache/`) loaders for `nflverse` (NFL), `sportsdataverse` team game logs (NBA), `sportsdataverse` schedules + MoneyPuck `all_teams.csv` 2024+ (NHL), `statsapi.mlb.com` (MLB), and Action Network v2 / ESPN Core closing-proxy odds with all `v2_data_research.md` §1.2 cleaning rules enforced (dropping `Live Odds`, book 30 `Open`, juice-as-spread, and MLB non-1.5 run lines).
- **`backtest/runner.py` & `run.py backtest`:** Multi-sport strictly walk-forward backtester evaluating **2,209 out-of-sample games** across all 4 sports, saving `output/backtest_v21_report.json` and `output/backtest_v21_summary.txt`, plus `ML_OUTLIER_LOGIT` sensitivity validation (0.60 vs 0.35).
- **`tests/test_v21_backtest.py`:** 6 unit & integration tests covering all metrics, push settlement, cluster bootstrap, leak-guard rejections, historical odds cleaning rules, and end-to-end NFL slice execution.

### Honest 4-Sport Walk-Forward Baseline (V2.0 Models vs Closing / Closing-Proxy Lines)

> **Explicit Caveats:** NBA, NHL, and MLB odds are Action Network closing proxies (`is_closing_proxy=True`); no free historical pre-game T-24h/T-1h odds exist. Simulated bets are priced at closing/closing-proxy lines with full vig (conservative stress test). All 4 sports passed `leak_free=True` (436 walk-forward guard checks).

| Sport | OOS Period | Games | Odds Source | ML Brier (Close) | Spread Brier (Close) | Total Brier (Close) | Best dLL vs Close (Holm p) | Flat Yield (Qualifying N) | Q-Kelly Return (MDD) |
|---|---|---:|---|---|---|---|---|---|---|
| **NFL** | 2025–2026 Wk 5–15 | 320 | `nflverse_closing` | 0.2252 (0.2110) | 0.2627 (0.2498) | 0.2802 (0.2503) | +0.0289 Spread (1.000) | -7.67% (N=282, p=0.868) | -6.22% (15.08%) |
| **NBA** | 2026-01-01 to 03-15 | 505 | `action_network_close_proxy` | 0.2130 (0.2009) | 0.2715 (0.2515) | 0.2754 (0.2509) | +0.0297 ML (1.000) | -4.92% (N=510, p=0.825) | -0.23% (17.57%) |
| **NHL** | 2026-01-01 to 03-15 | 418 | `action_network_close_proxy` | **0.2442** (0.2458) | **0.2209** (0.2225) | 0.2734 (0.2463) | **-0.0036 ML / -0.0032 PL** (0.543) | +1.37% (N=405, p=0.386) | +21.33% (11.77%) |
| **MLB** | 2026-06-01 to 08-15 | 966 | `action_network_close_proxy` | 0.2480 (0.2457) | 0.2457 (0.2440) | 0.2559 (0.2509) | +0.0038 RL (1.000) | +2.40% (N=1,218, p=0.226) | +25.07% (15.59%) |

### Key Diagnostic Findings Guiding V2.2
1. **Systematic Mean Biases Identified:**
   - **NFL Totals:** `Total Bias = -3.36 pts`, `RMSE = 13.80` vs prior `sigma_total = 10.0` (95% coverage only 86.3%).
   - **NBA Margin & Totals:** `Margin Bias = +1.53 pts` (HFA/rest too aggressive), `Total Bias = +3.87 pts`, and `Margin RMSE = 14.92` vs prior `sigma_margin = 12.0` (95% coverage only 88.1%), causing overconfident Strong/Suspect edges (-12% ROI).
   - **NHL Totals:** `Total Bias = -0.86 goals` because 48 min 5v5 + 6 min ST = 54 min omits 6 min of 4v4/3v3/empty-net scoring.
2. **Real Signal Pockets:**
   - **NHL Moneyline & Puck Line** (MoneyPuck 5v5 xG + ST) slightly beat closing-proxy Brier and Log-Loss (`BSS = +0.0064 / +0.0073`, `ECE = 0.027 / 0.031`, though not yet statistically significant at p=0.18–0.28 on N=418) even without starting goalies.
   - **MLB** is well-calibrated (`ML ECE = 0.0107`, `Margin Bias = +0.12`, `Total Bias = +0.14`, 95% coverage 93–96%) and sits within 0.002 Brier of close even without starting pitcher FIP.
3. **Quarantine Empirically Validated:** `suspect` bets (>12% spread/total, >15% ML) lost money in all 4 sports (NFL -2.2%, NBA -12.0%, NHL -3.9%, MLB -1.2%).
4. **`ML_OUTLIER_LOGIT` Validated (0.60 vs 0.35):** Across 1,844 multi-book games (5,836 book quotes), tightening to `0.35` drops only 2/5,836 quotes (0.03%; 0.13% NBA, 0.00% NHL/MLB) — safe to adopt `0.35` with zero over-filtering.

### Unreconstructed Historical Inputs (Explicitly Tracked)
- Pre-game timestamped odds (T-24h / T-1h) across all 4 sports.
- Pre-game hourly weather forecasts (NFL/MLB).
- Historical pre-game NBA injury snapshots (scheduled for V2.2 via `sportsdataverse` `nba_stats_injury_report` + `nba_current_impact`).
- Historical NHL confirmed starting goalies & MLB point-in-time starter FIP / confirmed lineups (scheduled for V2.2).


---

## Phase V2.2 — Predictive Modeling & Independent Multi-Model Ensembles (Completed Dec 25, 2026)

### Summary of V2.2 Changes
- **Backup checkpoint:** V2.1 preserved cleanly at `/workspace/sports-model-backup-v2.1/`.
- **Consensus outlier threshold:** Tightened `ML_OUTLIER_LOGIT` in `markets/consensus.py` from `0.60` to `0.35` (validated on 5,836 multi-book quotes in V2.1).
- **Calibrated training-split priors (`config.py`, `quant_defaults.json`):**
  - NFL `sigma_total`: `10.0 -> 13.5`
  - NBA `home_adv_pts`: `2.2 -> 1.5`, `sigma_margin`: `12.0 -> 14.5`, `sigma_total`: `18.5 -> 19.5` (learned strictly on `< 2026-01-01` training split)
  - NHL `home_adv_pts`: `0.20 -> 0.12` (`< 2026-01-01` train split); MLB `home_adv_pts`: `0.16 -> 0.12` (`< 2026-06-01` train split)
- **Model A sport-by-sport upgrades:**
  - **NFL (`models/nfl.py`, `nfl_epa_v2`):** Fixed the `-3.36 pt` total bias by separating offensive injuries (lower own pts) from defensive injuries (raise opponent pts), and wired walk-forward `nflverse` `stats_player_week` QB EPA/dropback + `snap_counts` starter snap shares.
  - **NBA (`models/nba.py`, `nba_netrtg_v2`):** Wired `sportsdataverse` point-in-time `nba_current_impact` (`as_of < game_date`) + archived timestamped `injury_report` + prior MPG minutes-redistribution replacement modeling (clean fallback to `pbpstats` with `data_degraded` flag), plus exponentially recency-weighted league/team pace and ratings.
  - **NHL (`models/nhl.py`, `nhl_xg_v2`):** Fixed the `-0.86 goal` total bias via full 60-min regulation accounting (`49.8m 5v5 + 4.5m PP + 0.48 scaled 4v4/SH/6v5`) and wired live Daily Faceoff starting goalies (`confirmed | expected | unconfirmed`) matched to MoneyPuck GSAx/60.
  - **MLB (`models/mlb.py`, `mlb_3comp_v2`):** Wired bulk `statsapi.mlb.com` shrunk starter FIP (`k=60 IP`), starter handedness vs team hitting splits (`vl`/`vr` OPS), and 1–3 day bullpen pitch-count fatigue.
- **Model B (`models/elo.py`):** Genuinely independent walk-forward Elo / MOV state-space + independent scoring-total state-space across all 4 sports (predict strictly before game, update only after completion).
- **Independent Multi-Model Ensemble (`models/ensemble.py` + `markets/discrepancy.py` + `run.py`):** Exact Duchi simplex projection, projected gradient descent stacking optimizer (logit pooling + temperature `T >= 1.0` + L2 shrinkage), `storage/ensemble_weights.json`, and disagreement tier demotion (`A < 0.50 -> -1`, `A < 0.25 -> -2 min Watch`) + sizing haircut `1 / (1 + V_epi / 0.0025)`.

### Apples-to-Apples Walk-Forward Comparison (V2.1 vs V2.2, Identical 2,209 OOS Games, 0 Leaks)

| Sport (OOS n) | Metric | V2.1 Baseline | V2.2 Ensemble | Close Benchmark | Delta (V2.2 - V2.1) |
|---|---|---:|---:|---:|---:|
| **NFL** (320) | Total Bias / Cov80 | -3.36 / 67.5% | **-0.13 / 80.3%** | — | **+3.23 pts fixed** |
| **NFL** (320) | ML Brier / LL | 0.2252 / 0.6410 | **0.2168 / 0.6223** | 0.2110 / 0.6088 | **-0.0084 / -0.0187** |
| **NFL** (320) | Spread Brier / ECE | 0.2627 / 0.1008 | **0.2526 / 0.0262** | 0.2498 | **-0.0101 / -0.0746** |
| **NFL** (320) | Total Brier / ECE | 0.2802 / 0.1483 | **0.2523 / 0.0376** | 0.2503 | **-0.0279 / -0.1107** |
| **NFL** (320) | Flat Yield / Q-Kelly | -7.67% / -6.22% | **-5.99% / +11.29%** | — | **+1.68% / +17.51%** |
| **NBA** (505) | Margin / Total Bias | +1.53 / +3.87 | **+0.82 / +1.42** | — | **-0.71 / -2.45 pts** |
| **NBA** (505) | ML Brier / LL | 0.2130 / 0.6185 | 0.2163 / 0.6231 | 0.2009 / 0.5888 | +0.0033 / +0.0046 |
| **NBA** (505) | Spread Brier / ECE | 0.2715 / 0.1228 | **0.2577 / 0.0776** | 0.2515 | **-0.0138 / -0.0452** |
| **NBA** (505) | Total Brier / ECE | 0.2754 / 0.1426 | **0.2537 / 0.0479** | 0.2509 | **-0.0217 / -0.0947** |
| **NHL** (418) | Total Bias / RMSE | -0.86 / 2.43 | **-0.18 / 2.28** | — | **+0.68 goals fixed** |
| **NHL** (418) | ML Brier / LL | 0.2442 / 0.6815 | **0.2434 / 0.6798** | 0.2458 / 0.6852 | **-0.0008 (beats close)** |
| **NHL** (418) | Puck Line Brier / ECE | 0.2209 / 0.0310 | 0.2215 / **0.0256** | 0.2225 | +0.0006 (still beats close) |
| **NHL** (418) | Total Brier / ECE | 0.2734 / 0.1432 | **0.2525 / 0.0218** | 0.2463 | **-0.0209 / -0.1214** |
| **MLB** (966) | ML Brier / LL | 0.2480 / 0.6891 | 0.2481 / 0.6893 | 0.2457 / 0.6844 | +0.0001 / +0.0002 |
| **MLB** (966) | Run Line Brier / LL | 0.2457 / 0.6848 | **0.2439 / 0.6810** | 0.2440 / 0.6810 | **-0.0018 (beats close)** |
| **MLB** (966) | Total Brier / ECE | 0.2559 / 0.0506 | **0.2516 / 0.0410** | 0.2509 | **-0.0043 / -0.0096** |

### Transparently Dropped / Shrunk Experiments (V2.2 Discipline)
- **Temperature sharpening (`T < 1.0`):** Allowing `T < 1.0` over-sharpened MLB ML (`T=0.65`, degrading Brier from `0.2480 -> 0.2483`) and NHL PL; clamped to `T in [1.0, 2.5]` (softening only).
- **NHL raw save-percentage GSAA/60 in historical backtest:** Walk-forward raw Sv% GSAA from `goalie_box` degraded NHL ML/PL Brier (`0.2432 -> 0.2448`) due to single-season save-percentage noise; zero-weighted in historical backtest while live `models/nhl.py` retains xG-based MoneyPuck GSAx/60 + Daily Faceoff starter status.
- **MLB heavy prior-season FIP weight (50%):** Giving stale 2025 FIP a 50% weight in June–August 2026 slightly degraded MLB ML Brier (`0.2480 -> 0.2486`); reduced to 25% prior FIP / 75% in-season team pitching.

### Verification (All 7 Suites Passing)
- `verify_spec.py` (71/71), `verify_v2_spec.py` (95/95), `test_markets.py` (6/6), `test_multibook.py` (8/8), `test_v2_regression.py` (9/9), `test_v21_backtest.py` (6/6), `test_v22_modeling.py` (7/7).
- Ready for **V2.3 — Joint Game Simulations & Calibrated Uncertainty**.

---

## Phase V2.3 — Joint Game Simulations & Calibrated Uncertainty (COMPLETE — Dec 25, 2026)

### Backup
- Full pre-V2.3 snapshot preserved at `/workspace/sports-model-backup-v2.2/`.

### Implemented & Integrated
- **Production Joint Simulator (`models/simulator.py`):** Promoted vectorized pure-Python + NumPy 25,000-draw joint simulator (`v23_sim_prototype.py` kept as backwards-compatible thin re-export). Gaussian copula with sport-specific correlations, antithetic variates, unbiased parity repair, NFL key numbers (3/7/6/10/14), NHL OT/SO +1 winner rule, MLB extra innings, and `sigma_margin_mult` / `sigma_total_mult` propagation. Runtime: **4.2–6.0 ms/game** across all 4 sports.
- **Pipeline Integration (`models/base.py`, `markets/kelly.py`, `markets/discrepancy.py`, `storage/db.py`, `run.py`):**
  - Shared-draw ML, spread/puck/run line, and total probabilities evaluated alongside analytical PMFs (100% mutually consistent across markets).
  - **Questionable / Doubtful star availability scenario mixtures** (`extract_questionable_stars`, `scenario_grid`, `mix_availability_scenarios`): extracts high-impact questionable/doubtful/day-to-day players and persists `base`, `plays`/`star_plays`, `out`/`star_out`, `mixture`, and `p_out` using the exact V2.4 dashboard contract schema, feeding between-scenario variance into `v_epistemic`.
  - **Total uncertainty variance decomposition** (`V_total = V_aleatoric + V_epistemic + V_data_quality`), 80% win-probability CI (`home_win_prob_ci80`), and quantile bands (`q05..q95` + `p10..p90` for margin and total) persisted in SQLite `projections.adjustments_json` / `data_quality_json` and `prediction_snapshots.projection_json` while keeping `SCHEMA_VERSION = 2` (migration v3 reserved for V2.4).
  - **Uncertainty-adjusted push-aware Kelly** (`markets/kelly.py:uncertainty_stake_fraction`): applies `f_eff = f_kelly * (1 / (1 + Var_est / edge^2)) * h_agree` with Quarter-Kelly and 1%/bet, 1.5%/game, 5%/slate caps.

### NBA 75/25 Full-Season / Recency Margin Blend Experiment (KEPT — OOS-Verified)
- Tested on the identical 505-game NBA OOS walk-forward split (Jan–Mar 2026), keeping recency-weighted league totals:
  - **NBA ML Brier:** `0.2163 -> 0.2137` (**-0.0026**, Log-Loss `0.6231 -> 0.6176`)
  - **NBA Spread Brier:** `0.2577 -> 0.2573` (**-0.0004**, Log-Loss `0.7091 -> 0.7081`)
  - **NBA Total Brier:** `0.2537 -> 0.2537` (**0.0000**, unchanged)
- Verified OOS win across ML & Spread with zero Total degradation -> **kept** in `models/nba.py`.

### Apples-to-Apples V2.2 vs. V2.3 Walk-Forward Validation (2,209 OOS Games, 1,032 Leak Checks, 0 Violations)
Report saved to `output/backtest_v23_report.json`:

| Sport (n, sim ms/g) | ML Brier (V2.2 -> V2.3) | Spread/Line Brier | Total Brier | Margin Cov 50% / 80% | Total Cov 50% / 80% | V2.2 Q-Kelly (MDD) | V2.3 Unc-Kelly (MDD) |
|---|---:|---:|---:|---:|---:|---:|---:|
| **NFL** (320, 5.3ms) | 0.2168 -> 0.2172 | 0.2526 -> **0.2524** | 0.2523 -> **0.2523** | 54.4% / 79.4% | 52.5% / 81.6% | +11.29% (7.12%) | -1.30% (**7.02%**) |
| **NBA** (505, 5.5ms) | 0.2163 -> 0.2173* | 0.2577 -> 0.2578 | 0.2537 -> **0.2537** | 52.3% / 82.2% | 53.9% / 82.6% | -13.38% (19.89%) | -14.50% (21.53%) |
| **NHL** (418, 4.2ms) | 0.2434 -> 0.2437 | 0.2210 -> 0.2214 | 0.2525 -> **0.2509** | 61.7% / 85.9% | 67.2% / 92.3% | -6.89% (21.72%) | **-4.79%** (**21.19%**) |
| **MLB** (966, 6.0ms) | 0.2480 -> 0.2483 | 0.2446 -> **0.2439** | 0.2516 -> 0.2520 | 58.5% / 82.2% | 54.4% / 83.0% | -5.53% (24.17%) | -6.83% (**15.64%**) |

\*With the OOS-verified 75/25 NBA margin blend applied, NBA ML Brier improves to **0.2137** and Spread Brier to **0.2573**. NHL ML & Puck Line and MLB Run Line continue to beat closing-proxy Brier. Uncertainty-adjusted Kelly cut MLB max drawdown by **8.53 pp** (24.17% -> 15.64%) and improved NHL return (+2.10 pp) and drawdown.

### Dropped / Adjusted Design Choice (V2.3 Discipline)
- **Raw un-tempered joint-sim probabilities (`T = 1.0`):** Initially evaluating raw joint-sim probabilities without the walk-forward learned ensemble temperature degraded NFL/NBA Spread Brier by +0.007–0.011. Applying the strictly prior walk-forward temperature `T` preserved full joint-sim consistency while matching/improving V2.2 Brier across all 4 sports.

### Verification (All 9 Suites Passing)
- `verify_spec.py` (71/71), `verify_v2_spec.py` (95/95), `test_markets.py` (6/6), `test_multibook.py` (8/8), `test_v2_regression.py` (9/9), `test_v21_backtest.py` (6/6), `test_v22_modeling.py` (7/7), `test_v23_sim_prototype.py` (12/12), `test_v23_integration.py` (5/5).
- **V2.4 Dashboard Handoff Ready:** `projection_json.uncertainty` (`source="v2_3_simulation"`, `q05..q95` + `p10..p90`, `home_win_prob_ci80`) and `projection_json.scenarios` (`player`, `team`, `status`, `plays`, `out`, `p_out`) match `v24_dashboard_spec.md` exactly. Ready for **Phase V2.4 — Automated Grading, Self-Evaluation & Mobile Dashboard**.


---

## Phase V2.4 — Automation, Automated Grading, Self-Evaluation & Mobile Dashboard (COMPLETE — Dec 25, 2026)

### Backup
- Full pre-V2.4 snapshot preserved at `/workspace/sports-model-backup-v2.3/` (includes the pre-migration SQLite DB). A separate pre-migration DB copy is at `/workspace/sports_model_pre_v24.sqlite`.

### Files
- Created: `evaluate.py` (grading, settlement, CLV, rolling metrics, drift, champion/challenger), `dashboard.py` (dashboard.json contract + single-file HTML renderer), `tests/test_v24_grading_dashboard.py` (11 tests), `output/dashboard/dashboard.html`, `output/dashboard/dashboard.json`.
- Modified: `storage/db.py` (SCHEMA_VERSION 2 -> 3, `migrate_schema_v3`), `run.py` (`evaluate` and `dashboard` subcommands), `tests/test_v23_integration.py` (the V2.3 assertion `SCHEMA_VERSION == 2` relaxed to `>= 2`, since V2.4 owns v3), `build_bundle_html.py` (new files added to the bundle), `storage/sports_model.sqlite` (migration v3 applied).
- Not modified: all model, Kelly, discrepancy and simulator code. No retuning.

### Migration v3 (additive, idempotent)
- New tables: `game_results`, `graded_predictions`, `graded_bets`, `evaluation_runs`, `drift_alerts`, `model_registry`, plus indexes `idx_graded_bets_sport` and `idx_graded_pred_sport`.
- `schema_migrations` records version 3 ("V2.4 grading, evaluation, drift, champion/challenger"). `model_registry` seeded with champions `nfl_epa_v2+elo_v22`, `nba_netrtg_v2+elo_v22`, `nhl_xg_gsax_v1+elo_v22`, `mlb_3comp_v2+elo_v22`.
- Verified against the pre-migration DB: every existing table's SQL is unchanged and row counts are unchanged (only `schema_migrations` gained the v3 row). `prediction_snapshots` is never updated by grading (checked before/after each run).
- Book matching uses `canonical_book()`, so legacy `DraftKings` and `draftkings` rows match; `espn_draftkings` is treated as a DraftKings proxy only when no real DraftKings row exists.

### evaluate
`python3 run.py evaluate [--sports ...] [--date ...] [--days N] [--json] [--no-store]`
- Results: ESPN scoreboard (`dates=YYYYMMDD`, ET date plus next UTC date), ESPN summary fallback, NHL API and MLB StatsAPI cross-checks. Only `STATUS_FINAL` grades. Postponed stays ungraded (void after 7 days), canceled/abandoned/forfeit = void, suspended/in-progress/scheduled = pending. MLB StatsAPI postponed games (`abstractGameState=Final`, `detailedState=Postponed`) are not graded; StatsAPI final requires `detailedState` in (Final, Completed Early) and `codedGameState=F`.
- Graded snapshot: latest pregame snapshot per (sport, event, model_version) with `captured_at < start_utc`.
- Settlement: push-aware ML/spread/total; NFL ML tie = push; NHL ML 2-way and puck line/totals include OT/SO (ESPN final score already adds the shootout goal). Suspect alerts are flat-graded but carry 0 Kelly units.
- CLV chain: `snapshot_close_t15` -> `snapshot_close_early` -> `closing_lines` -> `espn_core_close_proxy` -> `missing`, tagged per row. Probability CLV for spread/total is only computed when the line did not move; points CLV is always computed.
- Rolling 7d / 30d / season metrics reuse `backtest/metrics.py` (Brier, log-loss, ECE + reliability bins, calibration slope, skill vs closing market, ROI, drawdown, scoring errors).
- Drift rules per spec with 2-run persistence (CLV < -3% immediate). CRITICAL writes `drift_alerts(action='downgrade_tier')`; the dashboard lowers displayed tiers one level for that sport and never modifies stored rows. Alerts resolve after 2 consecutive clean evaluated runs.
- Champion vs challenger: paired intersection, minimum paired games (NFL 150 / NBA 250 / NHL 250 / MLB 400), paired date-cluster bootstrap on log-loss and Brier, Holm across markets, CLV gate (waived and flagged under 70% coverage), ECE guard, no unresolved CRITICAL drift. Never auto-promotes; an eligible challenger is reported as `eligible_pending_manual_promotion`.

### Real runs (Dec 25, 2026, ~8:51 AM ET)
- Default run (ET dates Dec 22–24): 0 stored games in range, so nothing to grade.
- Run for Dec 25: 8 stored games (3 NFL, 5 NBA), all `STATUS_SCHEDULED` / pending (first start 12:00 PM ET). 0 final, 0 graded, 0 pushes, 0 voids, no CLV observations, drift `insufficient`, 0 drift alerts. `prediction_snapshots` unchanged (35 rows).
- **No completed games could be graded yet**, because the database only holds predictions for games that have not started.

### dashboard
`python3 run.py dashboard [--date ...] [--sports ...] [--days N] [--out output/dashboard] [--json]`
- Writes `output/dashboard/dashboard.json` and `output/dashboard/dashboard.html` (70,450 bytes, ~68.8 KB). Single file: inline CSS + vanilla JS + embedded JSON. No external URLs, CDNs, fonts or libraries. Rendered headlessly in Node without errors: 8 cards, V2.3 uncertainty on all 8, scenario splits on 6.
- Reads `projection_json.uncertainty` (`source=v2_3_simulation`) and `projection_json.scenarios`; falls back to `sigma_prior` quantiles from `game_pmfs` and `scenarios=[]` for older snapshots.
- With no graded rows the performance section says evaluation has run but no completed games have been graded (or "Grading has not run yet" if no evaluation run exists). No backtest numbers are shown as live performance.
- Best-book pills use the consensus outlier screen, so corrupted BetMGM NBA alternate spreads (e.g. +14.5 at -525) are not shown as best prices.

### Verification (all 10 suites passing)
- `verify_spec.py` 71/71, `verify_v2_spec.py` 95/95, `test_markets.py` 6/6, `test_multibook.py` 8/8, `test_v2_regression.py` 9/9, `test_v21_backtest.py` 6/6, `test_v22_modeling.py` 7/7, `test_v23_sim_prototype.py` 12/12, `test_v23_integration.py` 5/5, `test_v24_grading_dashboard.py` 11/11.

### Known limitations / open issues (recorded, not changed in V2.4)
- **NFL uncertainty-Kelly:** V2.3 uncertainty-adjusted Kelly return fell from +11.29% (V2.2 quarter-Kelly) to -1.30%. Not retuned.
- **NHL interval coverage too wide:** margin 50% / 80% intervals covered 61.7% / 85.9%; totals 67.2% / 92.3%. Not retuned.
- No live graded sample yet, so drift, rolling performance and champion/challenger are untested on real results (covered by fixture tests).
- Drift slope rule: the CRITICAL clause "slope CI excludes 1 and slope < 0.7" is not implemented (no slope CI); CRITICAL slope triggers only on slope < 0.50.
- Spread forecast grading uses the median consensus `spread_home` at snapshot time, not `alerts_json[].consensus_fair_value`, because that field is the consensus fair home margin (opposite sign). Market-close probability for spread/total is only filled when the closing consensus line equals the snapshot line.
- `closing_lines` is filled for started games by start time as well as by the existing status rule; it stays empty until games start.
- Rollback automation for promoted champions is specified but promotion itself is manual, so rollback is not automated.
- Dashboard does not fetch odds; it shows only stored snapshots.

---

## V2.5 Wave 2 — Untouched Multi-Season Validation, Predictive Upgrades, Pure-NumPy ML Challengers, Per-Market Uncertainty Calibration & Dashboard Upgrade (Priorities 7–12)

**Status:** Complete & verified (all **12 offline test suites** passing with zero external network calls via `./scripts/run_offline_tests.sh` / `python3 run.py test-offline`). Backup of Wave 1 saved at `/workspace/sports-model-backup-v2.5-wave1/`.

### Strict Untouched Validation Discipline (Priority 7)
- Built multi-season chronological loaders (`backtest/historical_data.py`) across **31,616 games** with exact game-specific UTC start timestamps, NHL playoff ET-date derivation from UTC `game_time`, and MLB `gamePk` + nearest-start-time doubleheader matching (494 DH games 2021–2026; 166 matched to Action Network 2024–2026 with zero collisions).
- Enforced zero-overlap chronological splits strictly separating `train / tune / calib`, `consumed_dev_val` (the 2,209-game V2.1–V2.3 window), and `untouched_test`. All hyperparameters and stacking weights were frozen and timestamped BEFORE scoring `untouched_test` ONCE.
- **NFL honesty rule:** Because the 2,209-game dev window already consumed 2026 Weeks 5–15 (and only 1 Week 16 game is completed as of Dec 25, 2026), NFL 2025 Weeks 16–18 + playoffs (61 games) is explicitly labeled `historical_holdout_not_prospective`; primary untouched NFL evaluation is **forward-only** (2026 Weeks 16–18 + playoffs).

### Untouched Final Test Results (`output/backtest_v25_report.json`)

| Sport | Split Label | N (Odds) | ML Brier (Close) | Spread Brier (Close) | Total Brier (Close) | Fair Prop. UK Return (Staked / Watch Zeroed) |
|---|---|---:|---:|---:|---:|---|
| **NFL** | `historical_holdout_not_prospective` | 61 (61) | 0.2367 (0.2154) | 0.2682 (0.2460) | 0.2520 (0.2496) | -1.08% (16 staked / 9 watch zeroed) |
| **NBA** | `untouched_test` | 693 (692) | **0.2003** (0.1921) | 0.2631 (0.2528) | 0.2632 (0.2505) | -9.82% (89 staked / 182 watch zeroed) |
| **NHL** | `untouched_test` | 863 (858) | 0.2437 (0.2334) | 0.2337 (0.2265) | 0.2586 (0.2482) | -8.16% (32 staked / 125 watch zeroed) |
| **MLB** | `untouched_test` | 615 (614) | 0.2440 (0.2337) | 0.2492 (0.2454) | 0.2585 (0.2510) | -27.83% (155 staked / 149 watch zeroed) |

### Key Predictive & Calibration Findings (Honest Wins & Limitations)
- **NBA Injury-Archive Join Fix (Priority 8):** Fixing `norm_team("nba", ...)` full team names (`"Golden State Warriors" -> "GSW"`) increased matched injury team-games from **0** to **939** on the 2025–26 archive, improving dev ML Brier from **0.21133 → 0.20779** (`-0.00354`; historical injury reports flagged `as_of_verified=False`). Combined with un-compressed ratings (`k=500` selected strictly on pre-2026 tune split; `k=800` live prior) and explicit B2B/rest terms (`-1.8 / -1.5`), the NBA ML gap vs close was cut nearly in half (from `+0.0154` in V2.2 dev to `+0.0082` on the 692-game untouched test).
- **NHL Prediction Intervals Calibrated (Priority 8 & 10):** Converting full-game totals to 60-min regulation via 2-step fixed point, Poisson dispersion (`alpha=1e5`), empirical negative home/away correlation (`rho=-0.10`), and calibrated empty-net rates (`e2=0.22, e3=0.02`) brought **untouched 863-game Randomized-PIT coverage** right onto target: **Margin 48.67% / 78.22%** and **Total 50.64% / 80.76%** (vs 50% / 80% targets, fixing V2.3's 61.7%/85.9% and 67.2%/92.3% overcoverage).
- **Honest Non-Persistence of Preliminary Dev Edges:** V2.2's preliminary NHL ML/PL beat-close signal on the 418-game dev window did **not** persist on the 858-game untouched test (`0.2437` vs `0.2334` close). No sport currently demonstrates a statistically verified edge over closing lines on untouched data; all strategies remain strictly in **paper-tracking mode**.
- **Pure-NumPy ML Challengers (Priority 9 — `models/challengers.py`):** Implemented C1 (`L2LogisticChallenger`), C2 (`L2RidgeChallenger`), C3a (`ResidualInteractionRidge`), and C3b (`GBMLiteRegressor`) with 3-fold expanding inner CV (1-day embargo) and `B=10,000` paired cluster-by-date bootstrap promotion gate. **All 16 sport×challenger candidates failed the strict `corr <= 0.95` independence gate** (0.976–0.999 error correlation with A & B, even where C1 improved NHL/MLB Log-Loss at `p < 0.005`) and were honestly kept at **`w_C = 0.0` (`shadow_only`)** in SQLite `model_registry`.
- **Per-Market Uncertainty & Fair Proportional Capping (Priority 10):** Separated predictive event variance from per-market `Var(p_hat_k) = V_epi_k + V_param_k + V_dq_k + V_scen_k`, removed double-penalization (`h_agree = 1.0`), gated paper stakes on `EV_cons > 0` and `tier in ("actionable", "strong")` (`watch` stake = `0.0`), and replaced greedy alphabetical daily capping with 100% order-invariant proportional scaling.
- **Upgraded Offline Mobile Dashboard (Priorities 11 & 12 — `dashboard.py`):** Single-file **83.8 KB** HTML (< 150 KB budget, **0 external CDNs/URLs**) adding prominent projected final scores, sortable consolidated discrepancy ranking with sport & market filters, inline SVG score-distribution & line-movement charts, stale/degraded warnings, paper-position history, and strict separation of Historical Backtest & Champion-vs-Challenger Audit from Live Prospective Paper-Tracking.
