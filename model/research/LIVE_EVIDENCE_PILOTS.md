# Live evidence pilots (v1)

These are deliberately **live but unproven**, not new champion coefficients. A date-specific, bounded correction to the detailed score forecast goes through the existing ensemble and simulation (same random seed in the comparison); soccer reruns its entire Dixon–Coles grid. The sportsbook does not supply any of these corrections.

| Factor | Share of existing research correction | Eligibility and cap |
| --- | --- | --- |
| NBA injury offense/defense split | 25% | Exact-team verified player splits, confirmed absences for all positive effects, no unknown player-rating fallback; at most 1 point added to/subtracted from the detailed-model total. Replaces part of the original 70/30 allocation, not another injury penalty. |
| NHL skaters | 25% | All eligible reported skaters rated, certain missing status, no goalie duplication. At most 0.10 goals per team. An absence of a report does not prove availability. |
| MLB posted batting order | 50% | Same exact game, both official preview orders, all 18 hitters rated, no overlapping identities; at most 0.25 runs per team. |
| EPL starting XI attack | 25% | Verified XIs, exact current-club history and all 50 prior outfield starts per side. At most 0.0875 expected goals per team. No stacking with FPL injury research. |

The MLB historical simplified replay had small RMSE improvement in 2025 and 2026, but not MAE improvement. NHL skater evidence is weak and NBA split prospective results have few games. EPL confirmed XI effect is attack-only and unvalidated. These weights are cautious engineering choices, not estimates of a statistically optimal coefficient. Existing NFL/college weather and injury models remain unchanged. Historical backtests don't opt into this live-data feature.

Every affected pregame snapshot stores the unadjusted and adjusted forecasts. The data-branch ledger freezes the first fresh eligible treatment/control pair, grades exact event/team/start identity against a final, and publishes MAE (margin/total) and Brier loss (winner), with the same game cohort. A factor can roll back independently following at least 50 graded games on 12 dates when any metric worsens by more than 3% and the date-block resampled 95% interval for paired loss difference lies above zero. This is a practical harm guard, not a formal sequential hypothesis test; repeated checks, model drift, small changes and selection can affect it. Rollback persists in the data ledger and takes effect on the next fresh pregame cycle; no automatic reactivation. Missing/conflicting inputs are withheld rather than filled in using line movement.

Full-dose research ledgers retain their original comparator. The pilot ledger is a separate prospective cohort. The existing model name stays the same for the registered champion and the active factor/revision is separately recorded. 
