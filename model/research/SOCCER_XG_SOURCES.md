# Better soccer xG coverage — Dec 27, 2026

## Verified free source: MLS

American Soccer Analysis (ASA) offers game-level xG data without an API key, licensed CC BY-SA 4.0. On Dec 27 we retrieved 2,121 completed games across 2023–2026, all with both sides' xG, matched by unique game ID, team IDs and UTC kickoff. 538/538 in 2026, through Dec 19. ASA's xG goals exclude own goals, so settlement uses the official game result instead of the xG table's goal column. The chronological replay excludes knockout games (possible extra time or shootouts), freezes each day's forecasts before updating with that day's matches, and compares four models on identical eligible games.

[Results](results/soccer-xg-2026-12-26/asa-mls.json) — 1,702 eligible regular-season matches, 434 in 2026. 2026 Brier (lower is better): existing model 0.647127, opponent-adjusted goals 0.635797, xG 0.629558, equal tandem 0.629794. This is retrospective, not a sportsbook or prospective comparison. The feed is now included in the separate forward-only paper tracker (no change to live picks). It will abstain if IDs, history or fresh data are insufficient.

Attribution: American Soccer Analysis, https://app.americansocceranalysis.com/api/v1/__docs__/ and https://www.americansocceranalysis.com/glossary . Derived report is offered under CC BY-SA 4.0 (https://creativecommons.org/licenses/by-sa/4.0/). No underlying source data files are published here.

## Promising provider for all seven Russdex leagues

PitchAPI documents a perpetual free plan (no card; 15,000 calls/day, 600/minute, current and previous season) and xG at shot level with shot coordinates, across EPL, La Liga, Serie A, Bundesliga, Ligue 1, UCL and MLS. Source: https://pitchapi.dev/free-football-api and https://pitchapi.dev/docs/shots. This is a provider claim, not verification of actual completeness. It requires a key. The optional small recent-match coverage probe checks date, team IDs, complete xG and coordinates, not a guarantee of season coverage.

To enable: request a free key at https://pitchapi.dev/get-api-key then add a GitHub repository Actions secret called `PITCHAPI_API_KEY` (never put it into source code, site files, or logs). Run **Soccer xG coverage research** in Actions. The probe abstains without a key and uploads only coverage summary, not raw provider data. Verify terms and coverage before using it publicly or treating the shot maps as complete.

**Full test (`pitchapi_study.py`).** With the key set, the same workflow also reads every finished match in the free plan's two seasons, adds up each team's xG (own goals left out), and replays each league day by day: the live model, opponent-adjusted goals, xG, and an even mix, always on the same matches. Team totals are kept in the Actions cache so later runs only fetch new matches. Nothing changes on the site from this test alone.

Other candidates considered: StrikerAPI (500 monthly credits, xG endpoints are credit-metered), lagged XG Mind (30-day delay), open-matchday (0–6% paired current xG in earlier audit), Understat aggregated mirror (last timestamp Dec 2025, stale for 2026/27), ESPN summary (no xG in four sampled matches).

No live model weights, publication gates or college basketball changes.
