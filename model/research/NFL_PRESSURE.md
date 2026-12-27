# NFL pressure / offensive-line matchup challenger

The public nflverse play-by-play feed exposes recorded QB hits and sacks, not complete charted pressure or pass-block win rates. Count the union once per eligible dropback and exclude unrecorded flags, penalties/no-plays and extreme game states. Estimate offense vulnerability and defense disruption simultaneously using ridge-shrunk, recency-weighted team effects from strictly earlier weeks of the same season. Require at least 100 valid offensive and defensive dropbacks for both teams.

The fixed small matchup interaction uses the opponent's relative disruption and the offense's relative vulnerability. An additional variant interacts the already-priced offensive-line injury impact with unusually disruptive defenses; it does not apply the original injury cost again. The two variants are frozen and graded in the existing football challenger ledger, not published forecasts, picks, or weights. College logic is unchanged. Missing pressure data silently disables research only.

Historical replay compares the fixed matchup increment with a reconstructed QB/score margin and score-based totals proxy, plus archived closing lines on the same games. It does **not** replay archived OL injuries or full EPA totals. Development-era 2021–24 and historical verification-era 2025–2026 week 15 are reported separately; the project's reserved 2026 week 16+ window stays untouched. Report MAE, RMSE, paired week-block confidence intervals and average movement. A positive retrospective result needs fresh validation against the full live model before promotion.

Run `python -m research.nfl_pressure_study --out output/nfl-pressure-study.json` from `model/`, or use the NFL pass pressure research GitHub workflow.
