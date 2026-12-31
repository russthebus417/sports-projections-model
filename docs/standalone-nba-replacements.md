# Independent NBA replacement-rotation study

**Status: research only.** No published game forecast changes or sportsbook inputs.

The incumbent spreads the missing minutes across the available rotation. The
challenger blends its projection with actual historical rotations from the
same team with the reported unavailable players absent. Only recent complete
box scores are used; it requires multiple comparable games, shrinks toward the
incumbent, preserves uncertain players' minutes, and cannot revive inactive
players. It returns the incumbent when evidence is inadequate. No parameters
are tuned against game outcomes in this study.

The replay uses sportsdataverse NBA team/player logs, archived injury reports,
dated player impact ratings and ESPN scheduled start times. All histories
are updated after a full calendar day; player impacts are strictly earlier
than game day. The report cutoff is 60 or 360 minutes before a verified tip,
using the most recent team snapshot within the previous 24 hours. Explicit
timezone offsets are respected and naive archive times are conservatively
interpreted as US Eastern. The 2025–26 season is reported separately; the
incumbent's existing coefficients were fitted through March 15, 2026, so this
is not a new untouched holdout for those coefficients. The new method has
fixed parameters with no outcome fitting. We apply the same lineup margin
formula to both paths, not the complete production ensemble.

## Findings

3,931 historical games across the 2023–24, 2024–25 and 2025–26 seasons were
considered, with 3,622 paired game-margin comparisons 60 minutes before tip
and 3,693 six hours before tip. The two lead times overlap; do not add them
as unique games.

| Lead | Affected team-game minutes error (incumbent → challenger) | Paired game-margin RMSE (incumbent → challenger) |
|---|---:|---:|
| 60 min | 36.89 → 35.87 (2,732 team-games) | 13.909 → 13.915 (3,622 games) |
| 360 min | 39.55 → 38.63 (2,864 team-games) | 14.008 → 14.013 (3,693 games) |

The method reduced reallocated-minute error and date-safe lineup impact
error in all six season/lead combinations. It did not improve game-margin
accuracy in aggregate; all season-by-lead paired RMSE confidence intervals
span zero. **Do not replace the game-margin model.** The more accurate
minutes estimates are a possible input to player-level predictions; they are
not evidence for changing the team forecast.

Raw report: `model/research/results/nba-replacement-2024-2026.json`.
Run: `python -m research.nba_replacement_study` from `model/`.

## Standalone player-stat benchmark

The same replay also forecasts points, rebounds and assists as predicted
minutes times each player's exponentially weighted rate in the previous
20 team games (minimum three appearances and 60 minutes). This simple
non-market forecast uses identical rate estimates for both rotations. Only
pregame-eligible players (incumbent projected minutes >= 5) are evaluated;
a nonparticipant has zero actual stats. Actual counts include overtime.

| Lead / affected player-games | Points MAE | Rebounds MAE | Assists MAE |
|---|---:|---:|---:|
| 60 min / 29,330 | 4.722 → 4.707 | 1.951 → 1.936 | 1.355 → 1.350 |
| 360 min / 31,038 | 4.851 → 4.836 | 1.987 → 1.974 | 1.379 → 1.374 |

The new minutes estimates reduced MAE for every stat in each of the six
season/lead windows, including the separate 2025–26 season. Absolute gains
are small and correlated within teams/games; no claim of statistical
significance, betting returns, or improvement over current market-based
props is made. The next stage is first-observed live shadow forecasts for
player minutes and box-score counts, resolved from official final box scores.
The game-margin challenger is not promoted.

Successful full replay: https://github.com/russthebus417/sports-projections-model/actions/runs/52966969597
