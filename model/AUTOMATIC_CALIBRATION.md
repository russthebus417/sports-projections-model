# Automatic calibration (research forecasts)

The existing multi-season report is useful as a benchmark, but contains aggregate scores, not the exact historical prediction rows needed to fit a new correction. The live workflow now learns from the immutable prospective ledger rather than treating historical aggregate results as training data.

Each UTC week, per existing sport, model/parameter revision and market:
- Require final results, clean pregame snapshots, exact recorded reference-side probabilities and consistent reference lines. Exclude pushes, voids, duplicate games and post-start captures.
- Fit a bounded logistic recalibration grid on earlier games only (minimum 100). Require the training results to have been graded before the first holdout forecast.
- Test on later whole game days (minimum 60 games across at least 12 separate days). Require a paired Brier and log-loss improvement of at least 0.001, with a positive approximate day-cluster 95% lower bound for Brier improvement.
- Only then export a separate adjusted research forecast, keeping the original probability, line, model and paper ledger intact.
- Record the first published adjustment for each immutable snapshot and market before kickoff; grade only a matching stored raw forecast. If forward results deteriorate by at least 0.002 in either proper score after 60 graded forecasts, pause that research adjustment.

The historical/holdout and after-publication scores are deliberately separate. These tests do not establish betting profitability. No new paid data, packages or API keys are required. Repeated weekly holdouts are operational validation, not a once-only independent experiment. No existing sport is recalibrated until evidence is sufficient; college sports remain outside this experiment.

The next successful automated refresh will export the status to the app. If calibration fails, the normal forecast publication continues.
