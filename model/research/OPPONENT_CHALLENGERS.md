# NHL/MLB research – opponent-adjusted challenger

The existing V2.5 historical benchmark used simplified goals/runs scored and
allowed plus Elo for these sports. It does **not** certify the full live NHL/MLB
models. The new study compares full-model-inspired walk-forward replays using
the existing research data loaders, against a new opponent-adjusted attack and
defense model and a historical closing-price proxy on identical game/line samples.

The candidate learns each team's scoring and defensive vulnerability from residuals
against the strength of past opponents, instead of treating all schedules as
equally difficult. Ratings shrink and partially carry over seasons. All predictions
on a date are computed before any of that date's results enter ratings. A league
scoring-level update is slow and bounded. A second challenger varies goalie/team
carryover for NHL or team carryover with pitcher priors for MLB. The full replay
retains the existing approximate expected goalie and starter FIP inputs.

Candidates blend probabilities with the baseline at fixed weights, with the zero
weight/no-change option. Each sport and market independently selects a weight
using earlier games only, requiring both Brier and log-loss improvement. The
subsequent period is reported with paired date-cluster confidence intervals versus
the baseline and closing-price proxy. Pushes are excluded consistently. Market
prices never enter candidate training or prediction (the historical line defines
the settlement event).

**Not a production promotion:** the historical test windows have already been
seen; this study is exploratory. Full-game replay approximates the live model;
historical probable-pitcher/park inputs are not guaranteed as-of verified, and
closing prices are proxies, not executable entry odds. Weather, bullpen workload,
platoon splits and player lineup history are not reconstructed. A winner needs
new, immutable, timestamp-verified prospective forecasts before deployment.

The read-only GitHub Actions workflow runs the independent NHL and MLB jobs once
on a research commit (or manually). It uses public feeds and uploads JSON reports
and a concise job summary. No live forecasts, recommendations, registry entries,
DBs, or college sport code are changed.

Local run from model/ (with runtime dependencies and data access):
```
python -m tests.test_opponent_challengers
python -m research.opponent_challengers nhl --out output/nhl-challengers.json
python -m research.opponent_challengers mlb --out output/mlb-challengers.json
```
