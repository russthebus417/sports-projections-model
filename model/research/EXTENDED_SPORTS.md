# Extended sports historical audit

This is a research-only addition; it does not change production probabilities, published plays, odds, availability flags, or college basketball. Run from `model/`:

```bash
python -m unittest discover -s tests -p test_extended_sports_audit.py
python -m research.extended_sports_audit --sport ncaaf --output research/output/ncaaf.json
python -m research.extended_sports_audit --sport soccer --output research/output/soccer.json
python -m research.extended_sports_audit --sport soccer_xg --output research/output/soccer_xg.json
python -m research.extended_sports_audit --sport ufc --output research/output/ufc.json
```

The independent GitHub Actions workflow runs these four jobs and uploads separate JSON artifacts. Missing feeds and unpaired odds do not substitute fabricated numbers. All same-day predictions are made before that day's results update histories.

| Audit | Model / source | Important caveat |
|---|---|---|
| NCAAF | SportsDataverse ESPN play-by-play: EPA/play, explosive plays, regulation pace, opponent-adjusted offense and defensive allowances, recency and rest. Trained through 2024, tuned in 2025, tested in 2026. Uses existing college score-rating and market archive parsers. | Historical upstream EPA model may have been retrospectively estimated; live player availability not replayed. Market comparisons only on matched quotes. |
| Soccer | Five European leagues, Football-Data.co.uk results and early/closing 1X2 odds, exact current goals-based probability formula as baseline. Challenger adjusts attack/defense for opponent strength, recent results and league-game rest. | No MLS/UCL, cross-competition rest, injuries or current true xG. Early archive prices are not certified executable prices. |
| Soccer xG | Archived FiveThirtyEight match data (public mirror) tests shot-based xG rather than goals as the opponent-rating observation; compares with published SPI probability on the same historical cohort. | Frozen 2016–2022 archive, no live feed or verified closing-line comparison. |
| UFC | UFCStats open historical fight archive; UFC-only record proxy, Elo, defensive striking and takedown rates, layoffs, combined candidates. Round statistics only enter after the bout. | No verified historical closing prices; record-only proxy does not reproduce the full ESPN live fighter profile. Extra variants were added after the initial retrospective run; 2026 is not an untouched holdout. |

Brier score here is the sum of squared probability errors across outcomes (lower is better). Log loss similarly rewards well-calibrated probabilities. Accuracy is the most probable outcome's hit rate, not betting ROI. The college tournament reports MAE and RMSE in points, with weekly block bootstrap intervals on MSE differences.

Do not promote a challenger simply because it beats a score-only/record-only baseline. Require an appropriate historical market comparator, prospective timestamped forecasts, out-of-sample improvement and sufficient coverage. In particular, the UFC audit cannot yet establish an advantage over sportsbooks.

## Initial run through December 26, 2026

See [machine-readable results](results/extended-2026-12-26/). Local historical replays completed for all four jobs and synthetic tests passed.

- **NCAAF:** 3,558 eligible games; 799 in the 2026 holdout. The efficiency challenger modestly reduces score-only margin MAE (12.59 to 12.56 points) and total MAE (12.65 to 12.64). The validation-selected margin blend with archived opening lines was worse than opening alone (701 matched 2026 games), while the total blend improved opening RMSE modestly but did not beat closing. Do not promote yet.
- **Soccer:** 5,227 paired historical matches across the five leagues (2023/24 through partial 2026/27); the closing market beats the independent models in every tested season. Neither 5% nor 15% challenger weight improved early-market Brier score in any season. Keep research-only and do not use these model gaps as proven plays.
- **Soccer historical xG:** 8,757 paired historic matches. An actual shot-based xG update beat the baseline in all five leagues, but beat the goals-based opponent adjustment in only two; archived SPI beat it on Brier score in all five. A reliable current xG source is still needed.
- **UFC:** 342 eligible 2026 bouts (last data Dec 12). Record-only proxy Brier 0.4778, record + defense + layoff 0.4715; top-pick accuracy 60.5% vs 63.5%. This is an exploratory comparison after inspecting variants, not fresh evidence or a comparison with closing odds. Continue paper tracking before promotion.
