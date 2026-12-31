# Independent player projections and NHL replacement research

## NBA prospective ledger

The existing three-times-daily standalone workflow now computes player
minutes, points, rebounds and assists from public NBA game logs, the
already-collected injury report and the previously tested replacement
rotation. No posted props, sportsbook line, odds or price-based player
selection is used. It is not the current site's betting-prop model.

Each candidate uses the same player's prior per-minute rates (last 20
same-team games, a 10-game half-life; at least three games and 60 minutes).
The two versions differ only in their expected minutes. They apply the
historical replay's minimum five incumbent projected minutes. Only strictly
prior calendar-day box scores enter estimates. A report with no confirmed
coverage is labeled unverified, not interpreted as a clean bill of health.
Reports are normalized by prior team/name matches; ambiguous players and
unmatched reports are explicitly counted. The forecast is skipped when
history or report data is missing or stale.

The first real pregame output per fixture is frozen, along with its model
version, capture time, player IDs, report coverage, and both projections.
A genuinely newer pregame injury snapshot may create a separate latest
observation. All player counts are unconditional: a DNP is a zero only
after both complete team boxes have been verified. Minutes are normalized
to 240 team minutes for overtime consistency; actual points, rebounds
and assists include overtime. No sportsbook payout is evaluated.

The grader first requires the existing standalone game ledger's official
final, with identical event, scheduled start and teams. It then requires a
unique NBA league-game box on that Eastern game date with ordered teams
and the exact official final scores, nonduplicate player IDs, plausible
team minutes and points reconciliation. Missing/ambiguous/incomplete
finals stay pending instead of silently becoming zeroes. Exact player IDs
are used for scoring. No prior records are backfilled as predictions.

The files `nba_player_ledger.json` and `nba_player_summary.json` live on the
isolated `standalone-data` branch, not the public website's dashboard.
The summary reports pending/graded games, player-game MAE and RMSE for
minutes and box-score counts, separated by report coverage and whether the
replacement challenger activated. First/latest summaries have potentially
different samples; do not compare them as paired timing results.

The real-source smoke check intentionally fabricates a capture time only to
verify the feed schema/identity/settlement path against a known final. It
never enters the prospective ledger and is not a historical accuracy claim.

## NHL rotation replay

An independent research candidate estimates skater minutes using recent
attendance and prior team histories, preserving separate forward and
defense minute budgets. The season-based comparator uses historical
per-team minutes and attendance; the candidate blends 60% exponentially
weighted last 20 games with 40% season usage. It excludes inactive players
who have not appeared in the last 15 games.

For a separate replacement scenario only, known unavailable regulars
are excluded from both comparators and the candidate uses comparable
prior rotations when the same skaters were absent, with shrinkage and
coverage safeguards. The archive has no verified timestamped NHL injury
reports; the replay therefore uses the actual absent regulars as an
explicit **hindsight oracle**, not an available pregame injury input.
The prior-only comparison has no same-day or future lineup data.

The replay grades team minute reallocation and player shots on goal,
points and assists (same prior per-minute rate for all variants) using
official skater game boxes and final schedule identity. Minutes are
normalized to 300 skater minutes. It is a rotation research study, not a
replay of game-margin or sportsbook prop forecasts. No public NHL game
model is changed.

### NHL historical results

The three-season replay matched 4,166 of 4,192 official finals from
2023–24 through 2025–26. After the minimum prior-history requirement,
the entirely pregame-safe rotation comparison covered 7,564 team-games
and 144,220 player-games.

| Prior-only metric | Season comparator | Recent candidate |
|---|---:|---:|
| Team minute reallocation MAE | 54.439 | 45.770 |
| Shots on goal MAE | 1.074 | 1.035 |
| Points MAE | 0.490 | 0.482 |
| Assists MAE | 0.367 | 0.362 |

All three seasons improved on all four metrics. The 15.9% reduction in
minute reallocation error is measured against the simple season-usage
comparator, not the existing NHL game or betting-prop model. The
date-blocked 95% confidence intervals for minute improvement exclude
zero in each season.

The explicitly hindsight-only absence scenario covered 6,707 team-games:
season minutes error 44.893, recent-only 36.122, prior comparable
replacement rotations 34.678. On the 3,050 team-games where the
comparable-rotation adjustment activated, the errors were 42.608,
33.424 and 30.248 respectively. These are encouraging conditional
results, **not an actual pregame injury forecasting test**.

No NHL game-margin or win-probability model is promoted. The next step
is a live independent NHL skater forecast ledger, using only timestamped
pregame availability, with final official-box grading before promotion.

Raw results: `model/research/results/nhl-rotation-2024-2026.json`.
Successful source and replay workflow:
https://github.com/russthebus417/sports-projections-model/actions/runs/52969090986
