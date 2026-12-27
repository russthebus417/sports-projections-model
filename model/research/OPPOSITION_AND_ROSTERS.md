# UFC opponent strength and NHL roster impact — 2026-12-27

## UFC

Train 2012–2022 only on UFCStats historical decided fights with adequate prior fight/round coverage. Fixed ridge logistic features: record, Elo, defense, layoff, average opponent Elo **as it was before the fight**, outcome relative to opponent strength, striking offense/defense residuals, takedown offense/defense residuals, and grappling matchup. Recent fight observations decay with a two-year half-life. No market odds enter training. Each date's predictions and opponent expectations are frozen before updating any result on that date. Symmetric features make swapped fighter probabilities sum to one. Coefficients are frozen in the report.

On 1,272 2023–26 chronological test fights, two-outcome Brier error fell from 0.470308 to 0.454953, with a paired event-day 95% improvement interval of [0.00644, 0.02402]. Favorite accuracy increased from 61.01% to 62.26%. On the 877 exact closing-price joins, the new model's Brier was 0.447538 vs 0.398527 for the no-vig archived closing price; 15% model blend Brier 0.399858. The market still wins and the blend has no reliable improvement. Prior UFC-only record/defense proxy, not the full current ESPN fighter profile; prior studies examined some of these fights, so this is retrospective, not untouched evidence. Odds archive ends March 28, 2026 and lacks book-level snapshot timestamps.

The separate extended shadow ledger tracks the new candidate, the calibrated simpler Elo/defense comparator, existing research candidate, live baseline, and a fixed 15% market blend on timestamped paired quotes. Old ledger snapshots are not replaced. No picks or production weights change.

Sources: https://github.com/Greco1899/scrape_ufc_stats and https://github.com/AnthonyOlakangil/fightline-ml/tree/main/data/raw/odds_snapshot_2026-10-09. Reproduce from `model/` using `python -m research.ufc_opposition --out output/ufc-opposition.json`; optional `--local` directory holding the source CSVs and `--odds` local Parquet. Initial report: `results/ufc-opposition-2026-12-27.json`.

## NHL

Replay MoneyPuck five-on-five skater on/off expected-goal rates and official NHL game IDs. Use only prior dates for player rates and season-average participation; the latter avoids repeatedly pricing long absences. Two comparisons: prior-game roster (known pregame, not confirmed today) and actual dressed roster (hindsight availability proxy, no archived confirmation timestamp). The skater deltas are conservative, not an overhaul of the goalie/special-teams model. Source files contain regular-season game data; schedule final counts include playoffs, explaining much of their unmatched coverage. No prices, injury reports, or exact live baseline were replayed.

4,807 eligible games, 651 since the prior cutoff of 2026-03-16. Goal-margin MAE fell 2.208 to 2.203 with prior roster and 2.200 with dressed proxy. Total MAE slightly worsened and none of the goal improvement intervals excluded zero. Do not promote. Current live NHL skater and recent-form experiments remain unchanged.

MoneyPuck data attribution: https://moneypuck.com/data.htm (public non-commercial research data); NHL schedules: https://github.com/sportsdataverse/sportsdataverse-data/releases/tag/nhl_schedules. Download the published seasonal skater ZIPs from `https://peter-tanner.com/moneypuck/downloads/seasonPlayersSummary/skaters/{year}.zip` (2022–2026, save as skaters-{year}.zip) and the corresponding sportsdataverse `nhl_schedule_{year+1}.csv` as nhl-{year+1}.csv. Then run `python -m research.nhl_roster_study --local /path/to/files --out output/nhl-roster.json`. Only derived aggregate test results are committed, not source datasets. Initial report: `results/nhl-roster-2026-12-27.json`.
