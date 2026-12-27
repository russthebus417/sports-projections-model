# NBA opponent-adjusted pace (2026-12-27)

A fixed 50% blend of an opponent-adjusted, recency-weighted tempo rating with our existing pace formula's box-score proxy. Each game receives two team tempo effects, estimated simultaneously with ridge shrinkage, 28-day half-life and overtime normalized to regulation minutes. No same-day scores are available to the forecast. Ambiguous neutral-site matchup rows are excluded.

Replayed 6,272 games from the 2021-22 through current 2026-27 season using public sportsdataverse team game logs. On 644 games after the existing 2026-03-16 test cutoff, possession MAE improved 3.579 to 3.370, and total MAE 15.141 to 14.857. Both improvements appeared in every season. The total MSE paired day-block 95% gain interval was [9.59,17.30] points squared. The full report is in `results/nba-pace-2026-12-27.json`.

Caveats: box-score possession estimates are not exact pbpstats possessions; the total replay holds simple team efficiency fixed and does not include the live injury, referee, Elo, or market inputs. It is a retrospective test, not proof of profitable betting or a full-model result. The actual projected score is unchanged. `opponent_pace_v1` adds the tested pace delta to the full model only in the prospective NBA challenger ledger, multiplied by its actual internal ensemble component weight. Never stack it with the lineup/rotation pace variant. Missing, stale or insufficient logs disable this candidate.

Reproduce: `python -m research.nba_pace_study --out output/nba-pace-study.json` from model/, or pass `--logs /path/to/csvs` (2022.csv through 2027.csv). Only public season logs are used.
