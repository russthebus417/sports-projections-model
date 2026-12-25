Sports Model V2.5 — Independent Audit Implementation

An independent review of the V2.4 source code, historical results and dashboard identified several critical inconsistencies. Implement the following corrections before expanding the system into new sports or markets.

Preserve existing working functionality and create a V2.4 backup before making changes.

Priority 1: Unify the prediction pipeline

The live model and historical backtests currently do not consistently use the same calculations.

Specifically:

- "run.py::_apply_live_ensemble()" blends margins using spread-model weights, whereas "backtest/runner_v22.py::_record_v22_game()" uses moneyline-model weights.
- V2.3 historical simulations apply learned temperature calibration to spread and total probabilities, but live discrepancy calculations do not consistently use the same calibration.
- Historical alert classification and uncertainty sizing differ from their live equivalents.

Create one authoritative prediction and evaluation pipeline used by live scans, historical replay, automated grading and the dashboard.

Do not maintain separate mathematical implementations that can produce different results from identical inputs.

Add a parity regression test proving that the historical and live pipelines produce identical predictions, probabilities, EV, tiers and final paper stakes when supplied with identical frozen inputs.

Priority 2: Fully integrate availability scenarios

In "models/simulator.py::attach_simulation()", the scenario mixture is calculated but "active_sim" remains the base simulation.

Correct this.

- Derive final market probabilities and score distributions from the weighted scenario mixture.
- Correctly handle unequal availability probabilities.
- Calculate weighted quantiles.
- Apply injury adjustments without double-counting.
- Account for the ensemble weights when introducing player-specific adjustments.
- Use individual offensive and defensive impacts rather than a universal total-scoring adjustment where reliable information exists.
- Ensure score distributions, moneyline probabilities, spread probabilities and totals probabilities are mutually consistent.
- Clearly distinguish market-independent and market-informed probability distributions.

An independent synthetic regression test demonstrated that the original projection could remain at 75% while the active simulation estimated 58.18% and the scenario mixture estimated 57.94%.

Prevent this inconsistency.

Do not independently calibrate overlapping markets in a way that creates impossible probability relationships. Investigate distribution-level calibration or reweighting of joint simulated outcomes.

Priority 3: Fix exposure caps and immutable grading

In "run.py", prediction snapshots and discrepancies are saved before slate-level exposure caps are applied.

The supplied dashboard showed PHI @ LAL paper stakes totaling 1.68% despite a configured maximum game exposure of 1.50%. The CLI correctly displayed 1.50%.

Implement the following order:

1. Generate predictions.
2. Generate and classify discrepancies.
3. Apply data-quality and drift safeguards.
4. Deduplicate eligible signals.
5. Apply per-bet, per-game and slate exposure caps.
6. Persist the final immutable prediction and paper-trading decision.
7. Publish the same values to the CLI and dashboard.

Distinguish research signals from paper positions actually selected by the strategy.

Create an immutable paper-position ledger. Record the exact available line, price, probability, model version, timestamp and final capped stake.

Automated grading must settle the original recorded position, not select a different snapshot retrospectively or reconstruct original probabilities using updated model code.

Ensure repeated grading runs cannot duplicate results.

Verify that deleting, updating or retraining a model cannot change past prediction records.

Priority 4: Eliminate historical timestamp leakage

The NBA historical runner currently uses a fixed 22:00 UTC injury-report cutoff for every game on a given date.

Replace daily cutoffs with actual game-specific prediction timestamps.

For all sports:

- Obtain actual game start times.
- Define prediction horizons such as T-24h, T-6h, T-1h and T-15m.
- Require all features to have source and availability timestamps preceding the prediction time.
- Require training games to have finished before the prediction time.
- Validate injury updates, player ratings, weather forecasts, starters, lineups and odds individually.
- Reject future-dated records.
- Prevent final scores, postgame stats and late injury reports from entering pregame features.

Do not use approximate timestamps to claim rigorous zero-leakage validation.

Where historical input availability cannot be verified, label those features unreconstructed and evaluate a reduced-feature model separately.

Add afternoon-game, time-zone, same-day-game and delayed-start regression tests.

Priority 5: Improve sportsbook data validation

Implement independent reference consensus.

Exclude the sportsbook being evaluated from the reference consensus when sufficient independent quotes exist.

Support:

- Leave-one-book-out consensus.
- Effective number of independent books.
- Per-market quote timestamps.
- Unknown-source-timestamp flags.
- Same-event and same-line validation.
- Opposing-price consistency checks.
- Main-line versus alternate-line identification.
- Outlier detection.
- Cross-market consistency checks between moneylines and spreads.
- Valid American odds ranges.
- Provider-specific data-quality scoring.

The Action Network parser must not silently combine unrelated home and away outcomes or overwrite main-market prices with alternate-market prices.

If BetMGM or another source returns inconsistent market data, quarantine the affected market rather than trusting the remaining fields automatically.

Distinguish the time a quote was retrieved from the time it was actually updated by the sportsbook.

Priority 6: Make automated grading trustworthy

Review "evaluate.py" and "dashboard.py", particularly "forecast_prob()" and the handling of spread and total reference lines.

The evaluator currently reconstructs some probabilities from analytical PMFs instead of grading the exact originally published simulation probabilities.

Correct this.

Persist every evaluated market with:

- Exact reference line.
- Original win probability.
- Original loss probability.
- Original push probability.
- Market-informed probability.
- Independent market probability.
- Offered price.
- Data-quality status.
- Model revision.
- Parameter revision.

Compare models on identical games, thresholds and prediction horizons.

Prevent duplicate evaluation records when a newer snapshot exists.

Audit the V2.3 backtest wrapper so that it does not append a previous game's last market record when the current game does not produce a new eligible record.

Distinguish genuine near-close observations from earlier snapshots and historical closing proxies.

Do not count the original entry quote as independent closing-line evidence.

Priority 7: Establish an untouched validation sample

The existing 2,209-game sample has been reused to select model configurations, including the NBA 75/25 season-to-recent-form blend.

Treat this sample as development and validation data, not a final untouched test.

Create chronological datasets for:

1. Training.
2. Hyperparameter selection.
3. Model calibration.
4. Final untouched evaluation.
5. Prospective paper tracking.

Expand historical coverage to multiple seasons for each of the four sports when reliable data is available.

Use nested chronological validation when selecting features or model parameters.

Freeze parameters before evaluating the final test period.

Report failed experiments as well as successful ones.

Never reuse the final test period for tuning and then describe it as untouched.

Priority 8: Improve the underlying predictive models

Once the integrity issues are resolved, focus on actual predictive improvement.

NFL

- Drive-level scoring model.
- QB-specific adjustments.
- Offensive and defensive line matchups.
- Opponent-adjusted EPA.
- Offensive pace and possessions.
- Separate passing and rushing performance.
- Special teams and turnover regression.

NBA

- Expected 240 regulation minutes per team.
- Player-specific offensive and defensive impact.
- Rotation redistribution.
- Confirmed starting lineups.
- Current roster validation using persistent player IDs.
- Opponent-adjusted possession efficiency.
- Accurate historical absence baselines.
- Shot-profile matchup features.

The NBA moneyline model remains an important weakness. Prioritize diagnosing its systematic errors before adding model complexity.

NHL

- Confirmed starting goalies.
- Goalie fatigue and workload.
- Offensive line and defensive pairing quality.
- Power-play opportunity projections.
- Empty-net scoring.
- Regulation versus full-game outcome models.
- Calibrate excessively wide prediction intervals.

NHL moneyline and puck-line projections have shown promising preliminary historical calibration. Investigate whether this persists on independent test data.

MLB

- Match games using official game IDs, not team pairs alone, to handle doubleheaders correctly.
- Confirm starting pitchers and batting orders.
- Batter-specific handedness and pitch-type matchups.
- Starting pitcher innings projections.
- Bullpen availability and fatigue.
- Inning-level scoring.
- Walk-off and shortened home ninth-inning scenarios.

Priority 9: Add independent machine-learning challengers

The current system primarily combines fundamental models with Elo. This is useful but does not yet constitute the full originally proposed ensemble.

Develop independent challengers using:

- Regularized linear or logistic regression.
- LightGBM, XGBoost or CatBoost where appropriate.
- Residual models predicting the errors of the fundamental projection engines.

Evaluate whether machine learning improves:

- Scoring margin.
- Game totals.
- Moneyline calibration.
- Out-of-sample log loss.
- Brier scores.
- Performance across different prediction horizons.

Compare every challenger against simple baselines and independent market predictions using identical information.

Do not promote complex models merely because they perform well in training.

Priority 10: Calibrate uncertainty correctly

Do not describe heuristic probability ranges as statistically calibrated confidence intervals unless validation supports that interpretation.

Improve uncertainty estimation through:

- Block-bootstrap model ensembles.
- Model parameter uncertainty.
- Availability scenarios.
- Data-quality uncertainty.
- Historical residual distributions.
- Calibration of prediction interval coverage.

Estimate uncertainty separately for each market. Do not automatically apply moneyline uncertainty estimates to spreads and totals.

Keep predictive event variance separate from uncertainty about the estimated probability.

The NHL prediction intervals currently appear too wide, while the V2.3 uncertainty-Kelly strategy reported negative historical returns across all four sports.

Investigate the causes rather than simply adjusting thresholds to produce positive backtests.

Priority 11: Improve ranking and reporting

For every game, generate:

- Projected final score.
- Fair spread and total.
- Market-independent probability.
- Market-informed probability.
- Fair odds.
- Current available odds.
- Estimated EV.
- Conservative EV.
- Prediction uncertainty.
- Data quality.
- Model agreement.
- Injury and lineup impact.
- Explanation of projection drivers.
- Applicable historical calibration.

Create one consolidated discrepancy ranking.

Keep estimated win probability separate from expected value, model confidence and data quality.

Do not force the model to identify opportunities on every slate.

Unvalidated models and strategies must remain in paper-tracking mode.

Priority 12: Upgrade the dashboard

Preserve the existing mobile-friendly design and improve usability.

Add:

- Prominent projected final scores.
- Sortable consolidated discrepancy table.
- Sport and market filters.
- Independent and market-informed projections.
- Exact line associated with every probability.
- Quote ages and last refresh time.
- Injury and availability updates.
- Score distribution charts.
- Historical market line movement charts.
- Calibration charts.
- Performance by sport and market.
- Paper-tracking position history.
- Champion/challenger comparisons.
- Explicit stale-data and degraded-data warnings.

Ensure the dashboard displays final exposure-capped paper stakes rather than uncapped intermediate values.

Implement an automated refresh or regeneration mechanism using updated model snapshots.

Clearly separate historical backtests from actual prospective paper-tracking results.

Implement drift safeguards in the underlying alert pipeline, not only the dashboard presentation.

Priority 13: Make the project independently reproducible

The current review bundle omits several files required to execute the complete model.

Provide a complete project export containing:

- All Python modules.
- "data/quality.py".
- "data/http.py".
- All sport-specific data modules.
- Simulation compatibility modules.
- Database schemas and migrations.
- Versioned trained ensemble weights.
- Dependency lockfile or requirements file.
- All automated tests.
- Verification scripts.
- Sample offline test fixtures.
- Historical backtest reports.
- Exact execution instructions.
- Model and parameter version documentation.

Exclude API keys and other secrets.

Provide a reproducible offline test command that does not require accessing external live data feeds.

Replace hardcoded season settings with dynamic league-season resolution.

Do not silently substitute equal ensemble weights, missing player data or fallback ratings without prominently identifying the degraded model state.

Final acceptance requirements

V2.5 must demonstrate:

1. Identical live and backtest predictions from identical inputs.
2. Consistent probabilities derived from an authoritative joint distribution.
3. Correct scenario-weighted predictions.
4. No paper positions exceeding exposure limits.
5. Immutable original forecast and paper-position records.
6. Correct game-specific timestamp validation.
7. Independent sportsbook consensus.
8. Complete reproducibility from the exported project.
9. Honest out-of-sample evaluation.
10. Clear separation between verified performance and untested assumptions.

Run the full test suite and create regression tests for every confirmed defect.

Update "DEVELOPMENT_STATUS.md" and provide before-and-after results.

Do not claim a sustainable betting advantage unless supported by sufficiently large independent historical and prospective samples.

Begin implementation immediately, prioritizing the integrity defects before new predictive features. Do not stop after producing another implementation plan.