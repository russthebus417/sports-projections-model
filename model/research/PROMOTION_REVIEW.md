# Model promotion review

This is an independent research job; it never edits the published weights, plays, or website.

- Each Monday the `Model promotion review` workflow reads the first-pregame forecast ledger on `model-data` and compares raw, market, and the fixed 15% model blend on identical graded games. All prior results are descriptive; prospective confirmation starts 2026-12-28 UTC. It reports by sport, target and recorded model version, using paired day-block intervals and minimum sample counts. If a version label is reused for substantial changes, treat its results as mixed and do not promote. A positive interval is a reason for manual review, not automatic promotion: repeated looks and multiple metrics need independent confirmation. The soccer three-way moneyline requires its separate multiclass ledger.
- The MLB research job reuses the prior full-model pitching/team replay and merges the schedule factors by exact game ID. It evaluates a pre-specified 25% shrinkage adjustment (maximum half a run) on the earlier study's test window, with calibrated totals and approximate recorded weather as the baseline, and closing totals as a benchmark. This is exploratory, not a fully independent holdout. Historical bullpen, lineup, weather forecast timestamps and platoon inputs are unavailable. Review mean absolute error, root mean square error, paired MSE gain interval and sample coverage before considering a fresh holdout.
- Both jobs provide JSON artifacts and GitHub Actions summaries. A failed download or insufficient sample fails the historical job rather than reporting zero improvement.

Local validation from `model/`:

```
python -m unittest discover -s tests -p test_promotion_review.py -v
python -m research.promotion_review --ledger /path/to/forecast_tracker.json --out review.json --summary review.md
python -m research.mlb_total_small --out mlb-total-small.json
```
