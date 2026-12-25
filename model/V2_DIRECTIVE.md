Sports Projections Model V2 — Implementation Directive

Act as a senior quantitative sports analyst, statistician, machine learning engineer and Python software architect.

Review the attached Sports Projections Model V1 bundle in its entirety. Your objective is to build upon the existing system and transform it into a professional-grade, statistically validated, continuously evaluated sports projection and market-discrepancy platform.

The primary objective is sustainable out-of-sample predictive accuracy and identification of genuine market inefficiencies, not maximizing the number of betting recommendations or producing artificially impressive backtest results.

1. Core implementation requirements

- Preserve all existing working functionality.
- Improve the existing architecture rather than unnecessarily rewriting it.
- Continue supporting NFL, NBA, NHL and MLB.
- Maintain moneyline, spread, puck line, run line and total projections.
- Preserve push-aware probabilities, vig removal, market consensus, fractional Kelly calculations, discrepancy alerts and closing-line tracking.
- Prefer free, reliable, automatically accessible data sources. Make paid data sources optional.
- Never fabricate statistics, injuries, historical odds, test results or player information.
- Do not silently substitute missing data without identifying the fallback and reducing data-quality confidence.
- Implement actual working code rather than simply describing proposed changes.
- Work through the following phases systematically, testing each phase before proceeding.

2. Audit and repair the existing model

Before introducing new features, perform a complete source-code audit.

Investigate and resolve the following potential issues identified during the initial review:

- Generic NBA injury impact values that insufficiently distinguish superstars from replacement-level players.
- MLB probable pitcher information not being passed into the projection engine through the collection pipeline.
- Sportsbook quote ages being treated as zero in consensus calculations.
- NBA recent-form adjustments potentially mixing raw scoring margins with per-100-possession ratings.
- Fixed timestamps in historical NFL backtesting.
- Historical observed weather being used instead of information available at prediction time.
- Incomplete historical injury reconstruction.
- Inconsistent reported sample sizes between moneyline, spread and total backtests.
- Configuration values that differ between the quantitative specification and actual implementation.
- Potential discrepancies between raw projections, blended probabilities, displayed expected value and alert classifications.

Verify each issue directly against the source code before making changes.

Additionally, audit for:

- Reversed home/away spread signs.
- Incorrect sportsbook price assignments.
- Incorrect over/under price assignments.
- Duplicate games and odds snapshots.
- Incorrect team abbreviation mappings.
- Stale rosters and player-team associations.
- Data leakage.
- Double-counted injuries.
- Double-counted home advantage.
- Incorrect overtime treatment.
- Incorrect push settlement.
- Unintentional use of future information.
- Missing or silently failed data feeds.
- Probability distributions that fail to normalize.
- Inconsistent probabilities across related markets.

Add regression tests for every confirmed defect.

3. Build a reliable data infrastructure

Create a standardized, timestamped data layer across all four sports.

Every data record should include, where applicable:

- Source.
- Source timestamp.
- Retrieval timestamp.
- Effective date.
- Game identifier.
- Team identifier.
- Player identifier.
- Data completeness.
- Data freshness.
- Confirmation status.
- Fallback status.

Use persistent player IDs instead of relying exclusively on names.

Maintain historical snapshots so that past predictions can be reproduced exactly.

Implement caching, retries, rate-limit handling, schema validation and source failure reporting.

Create a data-quality score based on actual input completeness and freshness.

Missing critical information should reduce confidence or prevent actionable alerts entirely.

Do not treat missing injury information as confirmation that every player is healthy.

4. Implement player-specific impact modeling

Replace generic injury deductions with individual player impact estimates.

Maintain a player database containing:

- Offensive contribution.
- Defensive contribution.
- Expected playing time.
- Replacement-player quality.
- Recent performance.
- Long-term performance.
- Role and usage.
- Availability probability.
- Historical absence frequency.
- Estimated impact uncertainty.

Injury adjustments must account for how frequently the player was already absent during the period used to calculate team ratings.

Avoid deducting the full value of a player whose absence is already reflected in historical team performance.

Model uncertain player availability using weighted scenarios rather than exclusively applying fixed injury deductions.

For example, evaluate separate scenarios where a questionable player participates normally, plays limited minutes or misses the game.

Calibrate availability probabilities from historical injury designations whenever sufficient data exists.

5. Upgrade the NFL model

Preserve the existing EPA and success-rate foundation while adding:

- Schedule-adjusted offensive and defensive efficiency.
- Separate passing and rushing efficiency.
- Individual quarterback impact.
- Backup quarterback adjustments.
- Offensive line performance.
- Defensive pressure rate.
- Pressure-to-sack conversion.
- Explosive play rate.
- Red-zone efficiency.
- Third-down efficiency.
- Neutral-situation pace.
- Neutral-situation pass rate.
- Expected offensive possessions.
- Drive-level scoring probabilities.
- Special teams efficiency.
- Turnover regression.
- Rest and travel effects.
- Weather-specific offensive effects.
- Coaching tendencies.
- Opponent matchup interactions.

Use recency weighting and empirical Bayes shrinkage.

Do not assume recent performance is automatically more predictive than long-term performance. Learn appropriate weights through historical validation.

Develop a drive-based scoring simulation capable of producing realistic NFL score distributions and key-margin frequencies.

Preserve realistic probabilities around key numbers such as 3 and 7.

6. Upgrade the NBA model

Develop a player-aware, possession-based projection engine.

Include:

- Opponent-adjusted offensive rating.
- Opponent-adjusted defensive rating.
- Expected possessions.
- Expected starting lineups.
- Projected rotation minutes.
- Individual offensive and defensive player impact.
- Usage redistribution following injuries.
- Effective field goal percentage.
- Turnover percentage.
- Offensive rebounding percentage.
- Free-throw rate.
- Three-point attempt rate.
- Shot-location efficiency.
- Opponent shot-location defense.
- Back-to-back games.
- Three games in four nights.
- Travel distance.
- Altitude.
- Rest differences.
- Home-court advantage.
- Garbage-time filtering.
- Overtime probability.

Ensure expected team regulation minutes total 240.

Calculate scoring expectations from expected possessions and matchup-adjusted points per possession.

Use player availability and expected rotations to adjust both offensive and defensive projections.

Model correlated scoring outcomes through shared game pace and other common game-level factors.

7. Upgrade the NHL model

Build on the existing MoneyPuck expected-goals and goaltender framework.

Include:

- Score-adjusted and venue-adjusted five-on-five expected goals.
- Expected goals for and against per 60 minutes.
- Forward-line quality.
- Defensive pairing quality.
- High-danger scoring chances.
- Shot quality and shot volume.
- Power-play efficiency.
- Penalty-kill efficiency.
- Expected power-play opportunities.
- Confirmed versus projected starting goalies.
- Goaltender goals saved above expected.
- Goaltender workload and fatigue.
- Rest and travel.
- Back-to-back games.
- Empty-net scoring.
- Regulation tie probability.
- Overtime and shootout probabilities.

Use appropriate shrinkage for goaltender performance.

When starting goalies are uncertain, calculate weighted projections for plausible starters.

Distinguish regulation moneylines from full-game moneylines and correctly handle market settlement rules.

8. Upgrade the MLB model

Develop a pitcher-versus-lineup projection engine rather than relying predominantly on team-level scoring averages.

Include:

- Confirmed and projected batting orders.
- Individual batter projections.
- Batter handedness splits.
- Starting pitcher handedness.
- Starting pitcher xFIP, FIP and SIERA.
- Expected weighted on-base average.
- Strikeout and walk rates.
- Barrel rate.
- Hard-hit percentage.
- Pitch-type matchup performance.
- Expected starting pitcher innings.
- Times-through-the-order effects.
- Bullpen quality.
- Individual reliever availability.
- Recent bullpen workload.
- Defensive quality.
- Park factors.
- Temperature.
- Wind speed and direction.
- Roof status.
- Umpire effects where reliable data is available.
- Extra-inning rules.

Separate starting pitcher, lineup and bullpen contributions.

Model first-five-inning outcomes internally, even if first-five betting alerts are not enabled initially.

Develop realistic inning-level scoring distributions that account for home teams potentially not batting in the ninth inning and walk-off game endings.

9. Implement independent model ensembles

For each sport, develop and evaluate four complementary model types:

Model A — Statistical fundamentals

An improved version of the existing team-efficiency projection engine.

Model B — Player-based projections

A model primarily driven by expected player participation, individual impact and matchup quality.

Model C — Machine learning

Evaluate suitable models such as LightGBM, XGBoost, CatBoost and regularized regression.

Train models to predict:

- Home-team scoring.
- Away-team scoring.
- Scoring margin.
- Game total.
- Win probability.
- Residual errors from the statistical model.

Use simpler models as benchmarks. Retain machine-learning components only if they improve chronological out-of-sample performance.

Model D — Market-informed projections

Use independent, timestamped, vig-free sportsbook consensus as a predictive input.

Avoid circular comparisons where the same sportsbook price being evaluated is also treated as an independent market reference.

Ensemble requirements

Learn ensemble weights from historical validation separately for:

- Each sport.
- Each market.
- Different prediction horizons.
- Different levels of data completeness.

Do not arbitrarily assign equal weights or assume a complex model is superior.

Maintain separate market-independent and market-informed projections.

Display both so that the independent predictive contribution of the model remains measurable.

10. Improve sportsbook market infrastructure

Implement actual multi-book odds collection where data access permits.

Maintain separate opening, intermediate and closing snapshots.

Support:

- DraftKings.
- FanDuel.
- BetMGM.
- Caesars.
- ESPN BET or its applicable successor.
- Pinnacle and other sharp-market references when accessible.
- Additional reliable sportsbooks.

Do not claim sportsbook coverage that has not actually been implemented.

Include:

- Quote timestamps.
- Book-specific vig removal.
- Sharpness weighting.
- Staleness weighting.
- Outlier detection.
- Market consensus.
- Cross-book line normalization.
- Price comparison.
- Line movement history.
- Market liquidity proxies where available.

Never directly average probabilities associated with different spread or total thresholds without converting them to a common reference line.

Distinguish genuine model-market discrepancies from stale or incorrectly parsed prices.

11. Build joint game simulations

Develop sport-specific joint scoring simulations.

Target approximately 50,000 simulations per matchup when computationally practical, but benchmark convergence and runtime to determine the appropriate simulation count.

Simulations should incorporate:

- Shared game-level conditions.
- Correlated team scoring.
- Matchup-specific scoring variance.
- Player availability uncertainty.
- Pace or possession uncertainty.
- Sport-specific scoring processes.
- Overtime and extra innings.
- Realistic extreme outcomes.

Generate probabilities for:

- Moneylines.
- Spreads.
- Totals.
- Alternate spreads.
- Alternate totals.
- Team totals.
- Winning margins.
- Projected score distributions.

All probabilities derived from the same simulated game distribution must be internally consistent.

Do not assume that increasing simulation count improves underlying predictive accuracy.

Calibrate distribution parameters using historical results.

12. Introduce calibrated uncertainty

Separate the following concepts:

1. Estimated outcome probability.
2. Expected value.
3. Model uncertainty.
4. Data quality.
5. Agreement between independent models.
6. Historical reliability for comparable predictions.

Produce probability uncertainty intervals using statistically justified methods such as bootstrap ensembles or parameter uncertainty.

Report both estimated EV and conservative EV scenarios.

Large model-market discrepancies should automatically trigger diagnostic checks.

For example, an NBA spread disagreement of 13 points should prompt examination of player availability, team ratings, data freshness, pace and sportsbook parsing before being treated as a legitimate opportunity.

Retain sanity caps and quarantine suspicious projections.

Do not allow extreme discrepancies to bypass safeguards merely because the market-anchored probability appears reasonable.

13. Build professional historical backtesting

This is a mandatory priority.

Backtest multiple historical seasons for all four sports, subject to available reliable historical data.

Implement strict chronological walk-forward evaluation.

Every historical prediction must only use information available at its simulated prediction timestamp.

Reconstruct:

- Historical team ratings.
- Historical rosters.
- Historical injuries.
- Historical player availability.
- Historical odds.
- Historical probable starters.
- Historical weather forecasts when available.
- Rest and travel.
- Confirmed lineups where available.

Clearly identify historical inputs that cannot be reconstructed.

Separate training, validation and final untouched test periods.

Avoid random train/test splits for time-dependent sports data.

Use closing odds exclusively as a benchmark or settlement-related reference unless they were genuinely available at the prediction timestamp.

Compare:

- Existing V1 model.
- Simple baseline models.
- Market-only predictions.
- Statistical V2 model.
- Player-based model.
- Machine-learning model.
- Final ensemble.

Backtest the complete live decision pipeline, including:

- Vig removal.
- Market anchoring.
- Alert thresholds.
- Data-quality filtering.
- Quarantine rules.
- Probability calibration.
- Available sportsbook prices.
- Push settlement.
- Simulated staking.
- Correlated exposure limits.

Do not optimize parameters against the final test set.

14. Measure performance comprehensively

Track:

- Brier score.
- Log loss.
- Calibration error.
- Mean absolute scoring error.
- Root mean squared scoring error.
- Spread prediction accuracy.
- Total prediction accuracy.
- Moneyline accuracy.
- Closing-line value.
- Price-adjusted closing-line value.
- Realized historical ROI.
- Flat-stake historical ROI.
- Simulated fractional-Kelly ROI.
- Maximum drawdown.
- Sample size.
- Profit and loss uncertainty.
- Prediction bias.
- Distribution coverage.

Report results by:

- Sport.
- Market.
- Model version.
- Confidence tier.
- Estimated EV range.
- Favorite versus underdog.
- Over versus under.
- Home versus away.
- Sportsbook.
- Time before game start.
- Data-quality category.
- Season and month.

Use game-level or time-block bootstrap confidence intervals to account for correlated outcomes.

Do not present small-sample winning percentages as proof of a sustainable advantage.

15. Calibrate all parameters

The existing quantitative defaults should be treated as starting priors, not established optimal parameters.

Historically calibrate:

- Recency half-lives.
- Shrinkage strengths.
- Home advantage.
- Injury impact.
- Rest adjustments.
- Weather coefficients.
- Scoring variance.
- Distribution dispersion.
- Market anchoring weights.
- Ensemble weights.
- Alert thresholds.
- Data-quality thresholds.
- Sanity caps.

Use regularization and hierarchical pooling where appropriate to avoid overfitting.

Maintain a versioned parameter registry.

Document why each parameter exists, how it was estimated and when it was last validated.

16. Improve discrepancy alerts and ranking

Maintain Watch, Actionable, Strong and Suspect classifications.

However, calibrate these classifications against historical reliability rather than arbitrary projected point differences alone.

For every discrepancy, display:

- Sport and matchup.
- Market.
- Sportsbook.
- Available price.
- Quote timestamp.
- Raw model probability.
- Calibrated probability.
- Market-implied probability.
- Vig-free consensus probability.
- Estimated EV.
- Probability uncertainty.
- Conservative EV.
- Model agreement.
- Data-quality score.
- Relevant injuries.
- Main projection drivers.
- Reasons for confidence reductions.
- Historical performance for comparable signals.

Rank signals using a combination of estimated value, statistical reliability and data quality.

Do not manufacture recommendations when no qualifying discrepancy exists.

Preserve a research-only paper-tracking mode and make it the default for unvalidated models.

17. Create a self-evaluating system

Automatically grade completed games and update historical performance records.

Preserve every prediction exactly as it was originally generated.

Do not overwrite losing predictions or retrospectively change probabilities.

Implement a champion/challenger framework:

- The current validated model remains the champion.
- Experimental models run in parallel.
- All models generate timestamped predictions.
- Performance is compared on identical games and information sets.
- Challengers replace the champion only after meeting predetermined validation criteria.

Do not automatically retrain or change weights based on a few days of poor performance.

Introduce model-drift monitoring and scheduled retraining with minimum sample requirements.

18. Build a mobile-friendly dashboard

Create a professional dashboard that supports desktop and mobile devices.

Include:

Daily overview

- Today's games.
- Upcoming games.
- Sport filters.
- Projection summaries.
- Data-feed health.
- Injury updates.
- Market movement.
- Discrepancy alerts.

Individual game analysis

- Projected score.
- Projected spread.
- Projected total.
- Win probability.
- Independent model projection.
- Market-informed projection.
- Sportsbook comparison.
- Score distribution.
- Injury impact.
- Rest and travel adjustments.
- Weather effects.
- Individual model predictions.
- Explanation of the final projection.

Historical performance

- Cumulative paper-tracked performance.
- Calibration charts.
- Closing-line value.
- Performance by sport and market.
- Performance by confidence tier.
- Drawdown charts.
- Model-version comparisons.
- Historical prediction archive.

Model diagnostics

- Missing data.
- Stale data.
- Failed feeds.
- Suspicious discrepancies.
- Model disagreement.
- Parameter versions.
- Recent validation results.

Use real model outputs rather than fabricated demonstration statistics.

19. Automated testing requirements

Add comprehensive tests covering:

- Odds conversion.
- Vig removal.
- Spread sign conventions.
- Home/away symmetry.
- Push probabilities.
- Probability normalization.
- Expected-value calculations.
- Market settlement.
- Overtime.
- Extra innings.
- Injury adjustments.
- Player replacement effects.
- Missing-data handling.
- Stale sportsbook prices.
- Duplicate records.
- Timestamp integrity.
- Historical data leakage.
- Simulation convergence.
- Joint probability consistency.
- Reproducible predictions.
- Database migrations.
- Alert deduplication.
- Exposure limits.

Run the existing test suite after every major change.

Do not report tests as passing unless they have actually been executed successfully.

20. Implementation order

V2.0 — Reliability and infrastructure

- Complete the source-code audit.
- Fix confirmed bugs.
- Improve timestamp handling.
- Complete missing data integrations.
- Implement data-quality safeguards.
- Establish reproducible historical snapshots.
- Add regression tests.

V2.1 — Historical validation

- Build multi-season walk-forward backtests.
- Reproduce the complete live pipeline historically.
- Establish baseline performance.
- Calibrate existing parameters.
- Identify systematic projection errors.

V2.2 — Predictive modeling

- Introduce individual player ratings.
- Improve all four sport-specific engines.
- Develop independent statistical and machine-learning models.
- Validate ensemble weights.

V2.3 — Simulation and uncertainty

- Implement joint scoring simulations.
- Introduce availability scenarios.
- Calibrate scoring distributions.
- Implement uncertainty estimates.
- Improve discrepancy classification.

V2.4 — Automation and dashboard

- Automate game grading.
- Implement champion/challenger evaluation.
- Create performance reporting.
- Build the mobile-friendly dashboard.
- Add monitoring and data-quality diagnostics.

V3.0 — Future expansion

Only after the core models have been validated, consider adding:

- NCAA football.
- NCAA basketball.
- MLB first-five markets.
- Team totals.
- First-half markets.
- Player props.
- Additional sports.

21. Acceptance criteria

Do not consider V2 successful simply because it contains more features.

Success requires:

- Reproducible predictions.
- No identified look-ahead bias.
- Transparent data quality.
- Correct probability and market mathematics.
- Improved or demonstrably competitive out-of-sample calibration.
- Measurable improvement over V1 on identical test samples.
- Reliable handling of injuries and player availability.
- Transparent reporting of unsuccessful experiments.
- Realistic uncertainty estimates.
- No fabricated results.
- Preservation of working functionality.

If an experimental component does not improve performance, retain the simpler validated component.

There is no requirement to produce a profitable model if the evidence does not support one.

22. Execution instructions

Begin by reviewing the attached bundle and identifying the actual project files and dependencies.

If you have access to the original project workspace, modify the actual source files. If you only have the review bundle, reconstruct the available project files and clearly identify any missing dependencies or modules.

Do not stop after providing an implementation plan.

Proceed with implementation in manageable phases, running tests and preserving versioned checkpoints.

For every completed phase, provide:

- Files created.
- Files modified.
- Bugs fixed.
- Features implemented.
- Data sources integrated.
- Tests executed.
- Actual test results.
- Before-and-after performance where available.
- Remaining limitations.
- Next implementation priorities.

Maintain a persistent DEVELOPMENT_STATUS.md file so work can continue across sessions without losing context.

Prioritize correctness, reliability and predictive accuracy above speed, complexity or the number of new features.

Start with V2.0 immediately. Continue through subsequent phases as resources and data availability permit. Do not claim completion of work that has not actually been implemented and verified.