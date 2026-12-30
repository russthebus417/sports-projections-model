# Degenerate Sports Club

Interactive, mobile-first dashboard for the Bertino sports projection model. It is a static site: plain HTML, CSS, and JavaScript, with no build step and no external CDNs.

**Data, stats and results.** Every projection, price and test result is read from published JSON. Nothing on this site places or records a bet.

Live site: https://russthebus417.github.io/sports-projections-model/

## Views

- **Today** — plays first: each is a slip with the pick, the best odds, the book, and the worst odds still worth taking. A play disappears if its line moves, its price drops too far or the prices are over 90 minutes old. Below that, one board per status (live, upcoming, final). Tap a game for odds, players, every book and stats. "Around the games" and each game's "Worth knowing" list background facts (line moves, injuries, rest, past meetings, trends, form, goalies). They are never picks.
- **Props** — NBA, NFL and NHL plays, then every player line with our projection, last 10 games and each book's price.
- **Results** — how often our plays beat the closing line, then record and return by play type, then every play with its posted price, closing price and result. Props are logged the first time they are posted (`posted` and `posted_record` in `prop_results.json`) and graded at that price even if they were gone by the start. Below that: how our number did on every recent game.
- **My sportsbooks** — on Today and Props. Plays then use only the chosen books' prices. Saved on the device. The public record always covers every book.
- **Stats** — standings, plus the odds calculator. Tap a team for its page: next game, what stands out lately, records against the spread and total (season, recent, home, road, favorite, underdog), player trends with last-20 charts and today's lines, and every game. Built by `model/team_pages.py` into `teams/*.json`; closing lines fill in over the first few updates.

**More analysis.** Collapsed sections show how teammates played with and without a key injured player (NBA, NFL and NHL), compare two players in a matchup's Matchup tab (NBA, NFL and NHL), and build historical trends from team game logs. The team-page update also writes display-only season logs to `teams/history/` on `model-data`, reusing the same free sources. Until those files exist, the injury comparison uses the recent logs already published.

Light and dark follow the phone's setting. The typeface is Archivo (`fonts/`, SIL Open Font License).

## How it stays current

- **On your device:** opening the site or tapping Refresh reads scores from ESPN's public feed, and odds and props from Action Network's, directly. Scores then update every minute while a game is on, odds every 5 minutes and props every 15. Prices stop at the start of a game. If a feed fails, the last published prices stay and the page says so.
- **On GitHub:** our projections, injuries, top props, grading and records update about every 5 minutes from three hours before a game until it ends, about every 13 minutes otherwise, and hourly overnight.

### What past games showed (Dec 25, 2026)

`model/research/edge_study.py` runs in GitHub Actions from the `model-research` branch.

- **Model weight.** Fitted on games before each test window, the model's opinion never added a reliable gain over the market. `model_weight_w` now uses those fitted weights, and most are 0. The earlier weights did worse than the market alone in 11 of 12 sport and bet-type tests.
- **Travel, referees, weather and scheduling.** `model/research/factor_lab.py` tests 60+ outside factors in five sports, fitted on older seasons and judged on newer ones. Travel miles, time zones, short weeks, bye weeks, TV slots, division games, soccer rest and referees in the NFL, NHL and EPL did not hold up, so none are used. Two did. **NFL wind and rain** now count in full in our total (from 6 mph; `final_fit.py`), and **NBA crews** that call more free throws nudge it (`model/nba_refs.py`).
- **Small weights for the rejected factors.** `small_weights.py` put them all back at 5% to 100%. NFL margins got worse at every weight; the NBA margin and MLB total got slightly better on a simple rating. On the live NBA model (`nba_small.py`, bar set beforehand: 90% sure at 25% weight) the gain was 0.06% and only 79% sure, so they stay out. On the full live MLB total (`mlb_small.py`, 11,581 games, 2022-26) the 12 small factors at 25% weight did not help unseen 2025-26 games (-0.004%, 43% sure), so they stay out too.
- **MLB weather now counts in full.** Temperature and wind reached only the pitcher and team half of the total, not the Elo half. Counting them in both beat the old version in all 5 seasons (2022-26: 99% sure; 2025-26 alone: 98%). The gain is small, 0.17% of the squared error, and moves an average total by 0.12 runs. Tested with the weather each park reported, not a forecast, and without platoon splits or bullpen fatigue.
- **NFL totals and quarterbacks.** `model/research/nfl_qb_total.py`, 2,955 games: with a clearly worse quarterback than the recent starters, our 2021-26 totals ran 2.1 points high (310 games). Both halves of the total now move 0.80 points per point of quarterback change. Fitted on 2013-20, the change cut the squared error on 2021-26 by 1.1% (94% sure), with gains in 4 of 6 seasons. The live 0.80 is refitted on all years. It replaces the old injury-list penalty, which missed starters who had been out for weeks. The closing line already accounts for this, so it makes our number better but is not an edge.
- **Coming days.** `model/ahead.py` forecasts the next 7 days of NFL games and the next 2 days of NBA, NHL and MLB games (`ahead.json`); `preview()` in `model/college.py` does 7 days of college football and 3 of college basketball (`college_preview.json`). They refresh about every 25 minutes and are for display only: they run in a throwaway database and are never recorded, graded, alerted on or shown as plays.
- **Failed tests no longer stop updates.** `code_version.txt` on `model-data` holds the last version that passed. If a new one fails, the update runs on that version and the run is still marked failed.
- **Publishing.** `scripts/publish.sh` merges, versions, tests and pushes in one go; every tool should use it (`AGENTS.md`). `tests/repo-safety.test.js` fails on unfinished merges and private keys.
- **Free games.** `games.js` (loaded by `community.js` when opened) draws pick'em, streak, groups with survivor, rivalries, the weekly recap card and game chat. All results come from `private.update_contests()` in the 10-minute sync (`20261228_8_games.sql`); points are 10 divided by the books' consensus chance, the same for everyone, and Russdex plays every game. Chat is in `20261228_9_chat.sql`. Each game has its own page (`#games/streak`, `/pickem`, `/groups`, `/rivals`, `/leaders`). Streak (`20261228_9b_streak.sql`) is a daily board of near-even questions with one live pick at a time and monthly boards.
- **Community.** `community.js` (loaded only when needed) draws the live feed and profiles; Today shows the newest picks from one small request. Every pick is stamped in the database with the books' odds and Russdex's side when posted, and the closing line, so profiles compare the same bets (`supabase/migrations/20261228_4_profiles.sql`). Picks carry 0.5 to 5 units, an optional reason and optionally the poster's own line (tagged, left off the leaderboard), and can be deleted by their owner until the game starts (`20261228_5_units_and_delete.sql`). Others can tail or fade a pick until its game starts; only totals are public (`20261228_6_tail_fade.sql`). Profiles hold up to 8 teams; badges are worked out in the database from graded picks, never from bet size or daily posting (`20261228_7_teams_badges.sql`). "Russdex's side" is the one the model liked more than the books did.
- **College weather.** College football totals take a little off for wind over 6 mph and for rain (`sky_delta` in `model/college.py`). `model/research/weather_fit.py` fitted it on 2018-22 and half of that is used: the wind effect held up on 2023-26, the rain effect was weaker, and the accuracy gain is small. Games with 15+ mph wind, 35+ mph gusts, rain or snow in the forecast say how much was taken off. Tested on 6,800 college and 5,700 NFL games and left out: run-heavy against pass-heavy teams in bad weather, elite run teams in bad weather, option teams, byes, and warm-weather teams in the cold (`model/research/situations.py`). The NFL run-game matchup helped a simple rating but not clearly the full model.
- **Windy NFL unders.** `model/research/wind_check.py`: with 10 mph or more forecast for kickoff, unders at the closing number won 60.5% of 266 games since 2021 (+16%, 90% range +7% to +26%), and 54.9% of 709 in 2006-19 on recorded wind. A day-old forecast did worse, so these plays appear only in the last six hours. They stop if they lose as often as they win over 60 games.
- **College football wind: tested, not used.** `model/research/cfb_wind.py`: the same rule (under at the closing total, 10 mph or more forecast) won 52.7% of 802 games since 2021, a +0.6% return (90% range -5% to +6%), ahead in 3 of 6 seasons. In 2017-20 on recorded wind it won 52.3% of 658 (-0.2%), and a day-old forecast won 50.0% of 516 (-4.5%). Totals drop about 0.09 points per mph between open and close. Adding wind and rain to our own college total did not reliably improve unseen 2024-26 games, so it was left out. At 16 mph or more unders won 60% of 70 games, which is too few to act on and was not the rule being tested.
- **Full NHL and MLB models.** `model/research/full_model_study.py` replays the live inputs (expected goals, goalies, starting pitchers, park factors) on 3,127 NHL and 7,150 MLB games. Starting pitchers clearly improve the MLB model, but no version beat the final price, so both weights are 0. Confirmed goalies and last-season ratings didn't change that. Weather, platoon splits and bullpen fatigue were not replayed.
- **Calibration.** `model/research/calibration_study.py`: raw NHL totals ran about 0.4 goals low. A straight-line fix improved unseen games clearly for NHL and slightly for MLB. MLB now carries over half of a pitcher's last season and a third of a team's. The same fix for margins made winner picks worse, so it isn't used.
- **NBA lineups.** `model/models/nba_lineup.py` compares tonight's likely lineup with the lineups that earned a team's results. In `model/research/nba_lineup_study.py`, margin error (RMSE) on 693 unseen games fell from 14.83 to 14.42, and it improved in all five seasons. The last pregame line was at 14.07, and betting on the disagreements lost, so the NBA model weight is 0 too. Totals still use the older method.
- **Best estimate.** Game cards lead with the market moved toward the model by `model_weight_w`, which is mostly 0. The model's own numbers are shown beside the market.
- **Next test.** `prices/` on the `model-data` branch now keeps a history of fair prices, the model's view and injury news through the day, to test the model against earlier lines.
- **Price watch.** Betting the one side per market where a book pays 1–5% more than at least two others suggest (odds up to +200) returned +2.1% over 1,015 bets, 90% interval −3.5% to +8.4%. The latest 225 returned −2.5%. It is labeled as unproven. NFL price history was too thin to test.
- **Player props.** On 40,354 NBA props after 2026-03-16 our projections called over or under less accurately than the books' lines on all five stats, so they are shown for context. Blending them in gave no reliable gain. Taking a price 1–5% better than at least two other books suggest returned −0.2% over 4,041 props since 2024 (90% interval −3.1% to +2.5%), against −4.4% when the best price was still below fair. 
- **Top props.** Seven ways of choosing three props per NBA game were compared (`model/research/nba_top_props.py`). The one used here, our chance at least 3 points above the market's at a best price within 1% of fair, returned +5.2% before 2026-03-16 (part of the model's fitting period) and +3.1% over 1,109 props after it (90% interval −2.0% to +8.0%). It is unproven, and picking one of seven rules flatters the result. Choosing by last-10 hit rate returned +7.2%, then −6.3%.
- **NFL margins (Dec 26, 2026).** `model/models/nfl_rating.py` replaced the play-by-play margin. It rates teams on every game since 2020 and adjusts for the starting quarterbacks. Settings were chosen on 2021–24. Replayed with only the injury reports out before each game, typical error (RMSE) on 365 later games (2025 week 5 to 2026 week 15) fell from 12.94 to 12.59 points. Over all 1,231 games the gain before other injuries was real but modest (90% interval above zero); on the later games alone it was not conclusive. On the same later games the public nfelo model was at 12.44 (it may include later quarterback news), the opening line 12.34 and the closing line 12.08. Weeks 16 and on were not used. nfelo data © nfelo, github.com/greerreNFL/nfelo, used for comparison only.
- **Questionable players counted twice (fixed Dec 26, 2026).** The simulator added a generic value for a questionable player whenever his own effect was small or, in the NFL, always, although the model had already priced him. NBA and NFL margins and win chances in games with questionable players were off by up to about a point per NBA bench player and more for an NFL quarterback. The walk-forward tests never used the simulator, so their results stand.
- **Early NBA totals (play, from Dec 26, 2026).** Our total at least 3.65 points from the opening total, only while a book still offers the opening number (or up to a point better) at -115 or better. Logged once, graded in its own record (`early` in `price_watch.json`). The 3.65 cutoff came from the earlier test period. The test used a simpler model without injury news and bet every opening price; the live rule uses the site's own total, so its record starts from zero.
- **Play strength (colors, from Dec 26, 2026).** Five steps, dark red to dark green. `strength()` in `app.js`; tests in `model/research/play_strength.py`, `nba_top_props.py` and `skill_props_market.py`. NHL shots by edge at the current price: on the 666 newer picks, 2-3% returned -4.6%, 3-4% +10.7%, 4-6% +11.9%, over 6% +23.5% (73 picks); on older picks only edges over 4% were positive. NBA props by gap to the market's chance: gaps of 16 points or more returned +10.1% earlier and +9.3% newer, and smaller gaps showed no order. For early totals and better prices, size didn't rank returns, so both are always Medium. These splits were chosen after seeing the results, so expect less going forward. Each prop keeps the strength it had when first posted (`strength` in `prop_results.json`, same cut-offs in `strength()` in `model/props.py`), and Results shows the record by strength. Props posted earlier on Dec 26 were rated from the files published at the time (`model/strength_backfill.json`).
- **Soccer ratings from chances and goals (since Dec 27, 2026).** `model/soccer_xg.py` rates every club's attack and defence from about two seasons of matches, counting each as 70% shot quality (xG) and 30% goals. Settings were picked on the 2025 seasons. On 990 matches in the 2026 seasons it hadn't seen, squared error on win, draw and loss fell from .6167 to .6020 (90% range of the gain .0069 to .0228). Against closing odds on 501 of those: old .5905, ours .5743, close .5595, so the books are still better. The Champions League, clubs we can't match and the start of a season keep the older standings model. Match totals come from [PitchAPI](https://pitchapi.dev); new ones need the `PITCHAPI_API_KEY` secret. Scripts: `research/pitchapi_study.py`, `research/soccer_ratings.py`.
- **College football and men's basketball (from Dec 26, 2026, no plays).** `model/models/college_rating.py` rates every team from scores and schedules alone, and `model/college.py` adds the games, prices, results and team pages. Typical miss on the final margin (RMSE), in seasons not used to choose settings: football 2025 ours 15.38, open 15.15, close 14.83; football 2026 ours 16.15, open 15.34, close 15.03; basketball 2025-26 ours 11.66, open 11.33, close 11.25; basketball 2026-27 so far ours 12.56, open 11.87, close 11.71. Those tests are without the two additions below.
  - **The fuller basketball rating (since Dec 27, 2026).** `model/models/college_hoops.py` combines that rating with an offence, defence and pace rating per possession, both on scores with shooting luck toned down, plus rest, a bigger home edge before New Year, and rotation players who sat out their last game. Typical miss, live version replayed day by day, weights fitted through 2024-25: margin 11.73 to 11.59 in 2025-26 and 12.72 to 12.45 in 2026-27 so far; totals 17.35 to 17.24 and 17.34 to 17.25. The opening line is still closer. If box scores are missing, it falls back to scores alone. Totals 5+ points from the opening total won 60%, 56% and 56% at the opening number in the last three seasons (1,081 games, assuming -110), so those are recorded as `early:ncaab` but aren't plays until they hold up at prices we can really get. Scripts: `cbb_rating`, `cbb_stack` and `cbb_live` on the `model-research` branch. Once a year, rebuild `college_hoops_state.json` with `college_hoops.build_state`.
  - **Transfers (basketball).** `model/college_rosters.py` starts each team from the players on it now, weighted by minutes so far. Typical miss on seasons it wasn't fitted on: 2025-26 11.84 to 11.73, 2026-27 so far 12.83 to 12.73. Rebuild yearly: `python -m research.college_transfers 2021 <fit through> <current season>`.
  - **Bowl absences (football).** `model/college_outs.py` reads three public trackers (Sports Betting Dime, Sportsbook Review, Covers) every three hours in December and January, if their robots.txt allows it, and lists a player only when two sites agree. On 2019-24 games a missing regular quarterback cost about 4 points and missing yardage up to 8 times its share. Using who really played, that improved unseen seasons too: 2025 15.27 to 15.19, 2026 15.80 to 15.62. Live lists are less complete, so expect less. "In portal" and "Doubtful" count at 75%, which is a judgement, not a tested number. See `research/college_absences.py`. If a site changes its layout, that site drops out; with fewer than two, the game says we couldn't check.
  - **Before and after.** Every adjusted game keeps its original score, and Results compares both once it ends (`college_availability_results.json`). Basketball injuries use `model/models/college_availability.py`, whose sizes are cautious guesses, not tested. ESPN's injury feed adds the few college players it lists. The better-price rule came up in only about 1 game in 80, returning −25% on 31 football bets and +8% on 146 basketball bets (90% range −8% to +24%), so it stays off for college. Worth watching: when our football total was 3+ points from the opening total, betting the opener won 54% in 2025 and 56% in 2026, but only at opening prices we may not be able to get. Scripts: `research/college_study.py`, `research/college_prices.py`. Once a year, after each season ends, refresh the starting ratings: `python -m models.college_rating <last football season> <last basketball season>`.
- **Early lines.** `model/research/early_lines.py` checks whether opening lines move toward our number. In the NBA totals moved our way 65% (earlier) and 71% (after 2026-03-16) of the time when our gap was large, by about 1.6 points. Betting the opening total returned +0.3% and +4.4% (90% interval −4.9% to +14.0%), so it is promising and unproven. NFL lines also moved toward the new rating, but betting them did not clearly profit. NBA moneylines, NHL moneylines and recent MLB moneylines lost. NHL opening totals in the feed looked wrong and were thrown out. The site's own price history started on Dec 25, 2026.
- **NFL and NHL props.** `model/models/skill_props.py`, tested in `model/research/skill_props_market.py` on prices the models had not seen (NFL 2026 weeks 1–15, NHL after 2026-03-16). NFL projections were less accurate than the lines on all five stats and added nothing to them, so the NFL has no top props. For NHL shots on goal, adding our projection to the price improved log loss by 0.0006 (90% interval 0.0003 to 0.0009, 14,163 props), beyond simply correcting the price. Taking up to three per game with a combined edge of 2% returned −1.1% over 1,082 props in the fitting period and +6.3% over 666 later ones (90% interval −0.4% to +13.3%). Nearly all are unders. Unproven.
- Prices in the study are the last stored pregame prices, which may differ from what was available.

### Automatic price-watch record

After each run, `model/price_watch.py` logs every new flag at the first price seen, grades it from the final score and compares it with the last pregame price. The full record is `price_watch.json` on the `model-data` branch. Each game day's last pregame prices from every book, all sports, are in `prices/`.

`model/props.py` then writes `props.json`: NBA, NFL and NHL player lines from five books, recent game logs, top props and NBA projections from `model/models/nba_props.py`. It also keeps `prop_results.json`, with each offered player's last pregame line and final stats for 14 days, plus the running top-props record. `model/team_stats.py` writes `teams.json`. If it fails, the last file stays up and the rest of the update continues.

### Phone alerts

New price flags can go to your phone through [ntfy](https://ntfy.sh). Add a repository secret named `NTFY_TOPIC` with a long random topic (16 to 64 letters, numbers, dashes or underscores), and subscribe to the same topic in the ntfy app. Anyone who knows the topic can read or send its messages, so keep it private. Delete the secret to turn alerts off.

### Safety gates

Set in `alerts.risk_gates` in `model/quant_defaults.json` and applied in `model/markets/discrepancy.py`. The app applies the same rules to older snapshots.

- Games with degraded data can be tracked but never carry a stake.
- If the raw model and the market differ by more than 20 points of win probability, the signal is quarantined.

These gates change which signals are staked, not the projections. The 20-point limit is a judgment call and has not been backtested.

Team and player badges are plain color tiles with letters. No official logos or player photos are included. To use your own images, see [images/README.md](images/README.md).

## Data

- `data/dashboard.json` — slate, signals, live performance, and the historical audit summary.
- `data/backtest_v25_report.json` — V2.5 backtest report.

The page checks both published JSON files on load, when Refresh is tapped, and approximately every minute while visible and not editing a field. Refresh does **not** trigger the projection engine. The header shows the original dashboard publication timestamp in Eastern Time. A snapshot older than 30 minutes, an invalid timestamp, or a failed subsequent refresh produces a visible warning; the last successfully loaded slate is retained in memory on refresh failure. Quote age refers to the age recorded at snapshot generation, not the current age.

### Total-probability compatibility

The V2.4 exporter used under/over ordering for the total probability pairs despite labels claiming over/under. The frontend corrects this for the known V2.4 / V2.5-wave2 snapshot format without changing the published JSON, signals, stakes, or history. For future exports, set `meta.total_probability_order` to `"over_under"` after correcting the exporter (or `"under_over"` for legacy ordering). Unrecognized formats do not display unverified total-side probabilities. Projected lines and the actual consensus thresholds used to evaluate probabilities are distinct; market-informed probabilities are shown at the exact stored signal quote only.

## Add to Home Screen

`manifest.json`, `icon.svg`, and PNG icons let iOS and Android install the site as a home-screen app.

## Local preview

```bash
python3 -m http.server 8765
```

Then open http://127.0.0.1:8765/.

## Offline smoke tests

Run `node tests/pages.test.js` for cards, results and sport tabs, `node tests/props.test.js` for player props, `node tests/live-feeds.test.js` for refreshing from the feeds, and `node tests/companion.test.js` to test rendering, probability mapping, exact line formatting, saved games, refresh failure, and tab navigation without external dependencies.

## Live connection (prepared; model hosting pending)

The website can receive validated snapshots through real-time Server-Sent Events from the optional Python gateway in `live_backend/`. The live endpoint is disabled by default in `data/live-config.json`; the existing published JSON remains the source until a real model service is connected. See [the live service setup](live_backend/README.md). No credentials belong in this public repository.

## Zero-budget automatic model refresh

The V2.5 engine is in `model/`. The workflow `.github/workflows/free-projections.yml` uses public standard GitHub runners and the model's free feed routes only. It runs every 15 minutes from about 10 AM to 1 AM Eastern and hourly overnight. Because GitHub can delay or skip timed runs, each run also starts the next one after a short wait (and can be dispatched manually); schedules may be late. It gathers pregame data, performs the actual model pipeline, attempts periodic grading, and publishes **only the validated public dashboard JSON** to the separate `model-data` branch. The web app reads that branch and falls back to the existing published JSON. A failed or empty update cannot erase the last successful dashboard. No paid odds key is used.

A Render gateway is optional: configure the free gateway with a private writer token, put `LIVE_BASE_URL` and `PUBLISH_TOKEN` in GitHub Actions secrets, then configure its URL in `data/live-config.json`. Until then the app reads the automatically generated branch. Render free hosting may sleep, so it is a delivery option, not a guaranteed always-on engine. It does not make the underlying free upstream feeds instant.

**History:** the source ZIP did not include the prior SQLite database or the V2.3 backtest report. The new prospective model records are started cleanly and cached in GitHub Actions for best-effort persistence; cache eviction can interrupt historical continuity. Caches and data branches contain only public sports data, never credentials. The existing V2.5 historical audit report remains separate. The offline test suite has two artifact-dependent tests that require the missing source artifacts; all other supplied suites passed in the local compatibility environment.



### Prospective performance and update health

Results now includes lifetime game accuracy (first recorded and latest pregame snapshots,
paired with the market on the same snapshot), player-stat mean absolute error, price-flag
closing-line comparisons, and update health. Game snapshots are stored in the existing
`model-data/price_watch.json` ledger independent of runner cache retention. Only snapshots with
a recorded pre-start capture timestamp qualify. The player prop ledger accumulates paired
errors and preserves newly graded picks even after detailed player boxes age out.
Historical snapshots already recorded before kickoff can seed game accuracy; no historical
predictions are recreated. Prop category metrics begin with newly graded games.
Closing-line value for price flags and first-observed player prop flags uses a strictly later, two-book-or-more fair quote within 60 minutes of
start and distinguishes same-line price advantage from line movement. It is not an official
closing-price feed. The dashboard shows separate publication and grading timestamps; GitHub
Actions history remains the authoritative job monitor. No new paid service is required.


### Soccer Results (1X2)

The Results view and prospective winner trackers grade soccer as home win, draw, or away win. A pick is the most probable of the three outcomes, not the complement of the home-win probability. Exact probability ties do not count as picks. Probability error is half the sum of squared errors for the three outcomes (Brier loss on the same 0–1 scale as binary Brier); the Results UI multiplies it by 100. The calibration chart shows home wins, with separate draw and away-win calibration groups. The test-weight curve geometrically pools all three probabilities and renormalizes them; this is for evaluation only, not a change to model forecasts or play selection.

The small `model/soccer_1x2_archive.json` migration contains original pregame probabilities from published `model-data/soccer.json` commits, with their source commit SHAs. Recovery requires the exact original event, capture timestamp and both saved home-win probabilities; incomplete records are excluded from three-way winner comparisons, not re-created from later odds. Spread and total history is preserved.

### Results performance monitor

The Results summary filters by Eastern game date (today, yesterday, last 7 days,
last 30 days, or lifetime) and sport. Expand a comparison or play category to
see probability error, signed error, flat one-unit returns, independent game
counts, and available closing-price comparisons. Categories can overlap and are
not combined into a single return. The first complete recorded pregame forecast
is paired only with its same-snapshot market; the 15% blend is an evaluation-only
challenger. Evidence is grouped by sport, market and model version, with a review
gate of at least 200 paired games across at least 30 distinct game dates.
The existing technical and late-versus-early views remain available below.
The reporting script is read-only with respect to the ledgers and forecasting
parameters; missing or failed reports do not prevent the regular data refresh.

### Pregame news checks for forecast disagreements

For current games with a model/market gap large enough to appear in the matchup
comparison, the free update looks for recent, matchup-specific news (up to ten
queries per run, oldest unchecked matchups first). Google News RSS is the first
source, Bing News RSS is a fallback when blocked or empty, and each actual
publisher and article date is retained. Searches are repeated at most every
20 minutes near kickoff, or 45 minutes earlier, subject to the update cadence.
Limits, errors, stale checks and no matching headlines are explicitly shown.
Headlines and snippets flag topics for review (injuries, roster/lineup changes,
coaching, weather and scheduling); no news is **not** confirmation. Headlines
alone are never converted into player statuses or numerical adjustments.

Tap News check on a discrepancy to see the relevant reports and actual model
inputs. Bowl tracker checks run hourly within four hours of kickoff, with two-source corroboration and individually dated source links. A verified, already modeled availability adjustment is displayed
before/after; not all positions or sports have an estimated effect. The
football weather test uses Open-Meteo at the event venue (not either team's
campus on neutral fields), including a verified Navy-Marine Corps Memorial
Stadium location and state-validated city geocoding. Weather-adjusted test
totals are visible beside the market gap, but remain research-only until
validated. The optional news step cannot block the ordinary data publication
and never changes posted sportsbook lines, official plays or prior results.

**Availability coverage audit (Dec 28, 2026).** ESPN's direct, coach-attributed
college football reports can corroborate a named bowl-tracker entry when both
the athlete and team tags match, the report explicitly names the bowl and
availability status, and the report is current and predates kickoff. Retain
only event-specific reports for up to seven days; an updated explicit clearance
can supersede an earlier absence. Existing historical player-usage adjustments
and two-source agreement still determine the numerical impact. Missing college
availability reports now degrade the displayed data quality rather than imply
healthy lineups. Soccer's pregame state now participates in the news checks;
xG fallbacks explicitly degrade data quality and soccer availability is labeled
as not modeled (lineups and suspensions are not automatically assigned a
numerical impact).
Early college basketball totals with missing availability alone continue to be
recorded as held research observations, never as plays or alerts, even if a
future general college-total rule earns promotion.

**Discrepancy audit (Dec 28, 2026).** Among 53 priced soccer fixtures the
model gives 40 market favorites less probability than the market (mean
favorite difference 4.1 percentage points). Some of the largest gaps involve
recently promoted clubs without earlier top-flight matches in the xG history.
In an exploratory, chronological replay of 688 completed 2026/27 matches across
the five major European leagues, reducing the rating ridge from 4 to 2 reduced
three-way squared error from .57987 to .57826 (day-clustered 90% paired gain
.00090–.00232); in 142 matches involving new top-flight entrants, .54972 to
.54693. A 90-day or 180-day half-life did not improve the overall result.
The study uses only earlier match scores and xG at each forecast date, not
market odds, and the data were already available to this exploratory audit;
there is no independent future validation or live weight change. Reproduce with
`python -m research.soccer_discrepancy_audit --updates <soccer_xg.json>` from
`model/`.

The news monitor now searches soccer injuries and suspensions using club short
names (the old wording returned no results for Hull/Leeds), and NBA/NHL
matchups using team nicknames while requiring both nicknames in a headline
to count as matchup evidence. Soccer editorial team-news previews may flag
availability, not predictions; betting advice is still excluded. NHL skater
research now resolves exact-name collisions conservatively using the reported
forward/defense position group (e.g., Vancouver's two Elias Petterssons).
The corrected identity affects research estimates only; old frozen forecasts
are preserved. These fixes do not change production model probabilities.

**Big line moves** (`model/catch_up.py`): when a line moves a lot and our number stays near the old one, our number goes up to 75% of the way with it. Shown as its own piece on the game page. The forecast ledgers still score the number from before that step (`proj.before_line`).

**NFL quarterbacks:** when three or more sportsbooks have passing lines on only one of a team's quarterbacks, the model treats him as the starter, unless the injury report lists him out or doubtful (`posted_starters` in `model/models/nfl.py`).

**NFL injuries (Dec 29, 2026).** `model/models/nfl_injuries.py` prices every missing player except the quarterback from two things: his share of the snaps in the last ten games, and how much more of the salary cap he earns than his likely backups. It replaced a table of guesses by position. Fitted on 2014-20, it cut the squared error of the published margin on 2021-26 by 1.1 (90% range 0.3 to 1.9) and was better in 5 of 6 seasons (`model/research/nfl_injury_value.py`). Players listed questionable count as 15%, 28% or 55% likely to sit, by how they practiced; the old 50% was too high (they sat 31% of the time). Totals keep the old rule because a new one did not help. After free agency each March, rebuild the pay file: `python -m models.nfl_injuries players.csv historical_contracts.csv.gz snap_counts_<last>.csv snap_counts_<this>.csv` (all from nflverse-data releases).

**NHL skaters (Dec 29, 2026).** `model/models/nhl_skaters.py` prices each missing skater by his ice time and points, times the share of the season he has played. Fitted on 2018-22 box scores, it cut the squared error on 3,760 later games by 0.021 (90% range 0.005 to 0.038) and was better in 3 of 4 seasons (`model/research/nhl_skater_value.py`). It replaced the on-ice/off-ice live test. The study used who really dressed, so live injury reports will capture less.

**College defenders.** A missing regular defender counts by his share of the team's recent tackles, at a deliberately small weight: about 0.2 points of margin and up to 0.45 of total for a man with a tenth of the tackles (`model/research/college_defense_out.py`). The total effect held up on later games; the margin effect did not settle on a sign.

**Every college basketball player rated (Dec 29, 2026).** `values()` in `model/models/college_hoops.py` rates everyone averaging 8+ minutes (about 4,100 players) from box scores and counts how many games in a row each has missed. A regular who has missed 1, 2, 3 or 6+ games misses the next one 50%, 63%, 74% or 94% of the time, so teams are marked down even when no injury report exists. Judged on 11,760 later games, that beat the last-game-only rule in all three seasons (`model/research/cbb_players.py`). Reported injuries now use the same ratings: the old guess from minutes and points was about six times too big and made forecasts worse.

**College players no box score covers (Dec 29, 2026).** Linemen and other regulars without a box-score value are sized by how often they started the last five games (`apply_starts` in `model/college_outs.py`): up to 0.4 points of margin a lineman, and up to 0.8 off the total for each one beyond an ordinary absence. ESPN has flagged starters only since October 2025, so these are about half of what 621 games showed (`model/research/college_starts.py`). Listed players who weren't starting are marked as backups instead of unknown. Questionable football players now count at 30%.

**Soccer players rated in every league (Dec 29, 2026).** `model/soccer_players.py` reads finished matches' lineups from ESPN (five European leagues and MLS) into `soccer_players.json` and knows each club's regulars (35%+ of its matches). Before lineups are out, a regular who sat the last match or more counts by how often such men sit again (half after one miss, 90% after five), at .04 goals for an every-match regular. Within 100 minutes of kickoff it looks for the confirmed elevens and counts each regular not starting, at .07 goals, attackers and defenders alike. Half goes to each side's score, because totals showed no effect. Tested on 12,745 matches in `model/research/soccer_players.py`, fitted on 2021-23 and judged on 2024-26: known lineups made the miss smaller in all three newer seasons (squared-error gain .017, 90% range .009 to .024), and the expected version did too, but by much less (.005, .002 to .007). By expected chances rather than goals, the expected version showed no gain, so treat it as small and unproven. Weighting by each man's own scoring didn't reliably beat a flat amount, so his rating is saved but not used. When confirmed elevens are counted, the older Premier League eleven pilot steps aside.

**Why we differ from the books (Dec 29, 2026).** `model/gap_reasons.py` adds `gap_reasons` to each coming game with a sizeable gap, shown above the breakdown on game pages. Every reason has a level: confirmed (a reported fact), likely (our own numbers point to it) or best guess (the largest part of our number pulling away from the books, when nothing else covers a third of the gap). It looks at stars who may sit (where the line falls between our with-him and without-him numbers), props the books haven't posted, how the books have rated the teams in earlier games, line moves with a matching headline, men out we couldn't size, backup quarterbacks and weather. Headlines count only when they say something happened to a player, and college games skip pro teams that share a city. It also says how often our side covered from that far off: about half the time. *One input changes the number:* in the NBA, usual props that are missing and points lines below our projections move the margin (.024 a missing point, .021 a point of difference, at most 2.5; both teams need five players with props). Fitted to the books' line before 2026-03-16, it cut squared error on 614 later games by 1.5 (90% range 0.4 to 2.6; `model/research/props_tell.py`). It did not help totals. *Outside sources:* X charges per post read and PFF's API needs a paid plan, so neither is connected.

**NBA overs, NBA past lines and soccer (Dec 29, 2026).** *Overs:* they lost mostly on props where one book's line differed from the rest. With every book on the same line, over picks returned -1.6% before 2026-03-16 and +0.8% after (all picks +5.0% and +1.4%, 588 and 746 picks), against -10.7% and -3.5% for overs under the old rule (`model/research/overs_agree.py`, `nba_overs.py`, `good_overs.py`). NBA picks now need that. Some odd lines in the price archive were captured after tip-off (`line_split.py`: one book's odd line missed by 1.3 where the main line missed by 2.3), so part of the old loss is bad data and the size of any real signal is unknown. `line_splits` in `prop_results.json` now counts it on live pregame prices; no plays use it. *Projections:* NBA players also move half of the way towards how the books priced them in earlier games, which cut squared error on all five stats in both periods (points RMSE 6.371 to 6.343 on newer games). Picks still use our number alone and must also survive this second look. *NBA games:* past lines tested on the live lineup model with pregame injury reports: 14.02 to 13.98 against 13.86 at the close over 4,071 games, better in all four seasons (`nba_seed.py`), and they start now from a stored record rather than after 60 live games. The win-chance multiplier went from 1.14 to 1.2, which fits this fuller model (spread of 12.0). *Soccer:* goal margins were also too close to even: the real margin ran 1.08 (older half) and 1.14 (newer half) times ours over 2,609 matches, so ours are stretched by 1.15. Favorites went from 49% to about 51%; they won 52% to 53%. The error fell slightly in both halves (.6007 to about .5997 in the newer).

**Underdogs and unders (Dec 29, 2026).** Why we took so many (`model/research/underdogs.py`, `underdogs2.py`, `prop_unders.py`). *Winners:* our chances sat too close to 50-50. With past lines in, the best log-odds stretch was 1.25 on older and 1.19 on newer NHL games and 1.18 and 1.13 in MLB, so we use 1.2 and 1.15 (`STRETCH`); in the newer half the favorite's average chance went from 56.2% to 57.6% in the NHL (won 57.4%) and 54.9% to 55.8% in MLB (won 56.2%), and the share of games on the underdog's side from 73% to 54% and 75% to 63%. Accuracy itself barely moved. NBA spreads turned into win chances with too wide a spread of results (14.5; 12.7 fits), so NBA and NFL log odds are multiplied by 1.14 and 1.05 after the simulation (`SURER`). College win chances were already right and are unchanged; a narrower spread made college basketball worse. *Spreads:* stretching margins did not help once past lines were in, so nothing changed. We still land on underdogs a bit more than half the time because a forecaster with less information than the books sits closer to even; those sides won 48-52%. *NBA props:* projections were right on average but the over chance ran 1 to 4 points low on all five stats, which `OVER_SHIFT` corrects. On newer props under the pick rule, unders fell from 57% to 45% of picks and the return went from +0.6% to +2.2% (90% range -3.4% to +7.7%). Bigger gaps did no better after the fix, so NBA props now stop at Medium strength. *Why unders are still common:* the books charge more for overs. Every NBA over at the best price returned -7.0% to -8.5% and every under -2.0% to -2.8% (162,000 props); NHL shots -8.2% and -2.9%. NHL shots already allow for this, so nearly all of those plays are unders. Soccer and UFC have not been checked.

**Live community picks (Dec 29, 2026).** `get_live_line` and `post_live_pick` (`supabase/migrations/20261229_5_live_picks.sql`, `20261229_6_live_picks_faster.sql`) let the database read the score and DraftKings' live line from ESPN's public game page, so nobody can send an old or made-up price. Small moves post at the newest line; big ones ask again. A person may enter their own book's live line if it is close; it is tagged "Own line" and doesn't count on leaderboards. Live picks can't be deleted, and the community split stays pregame only.

**A missing college quarterback depends on his backup (Dec 29, 2026).** `backup_relief()` in `model/college_player_context.py`. In 1,330 games from 2015 to 2026 without the regular quarterback, a full-time starter's absence cost about 2.9 points when the backup had hardly thrown in college, and close to nothing when he had thrown a lot and thrown as well. The rule was fitted on closing lines through 2021. On 641 games since, it came closer to the closing line than the old flat 3.85 (3.31 points off against 3.72), and closer to results too, though that part is within luck (2.4 lower squared error, 90% range -0.6 to 5.2). Those tests knew who started; before a game we use the reported starter or the healthy quarterback on the roster who has thrown most. `model/models/college_qbs.json` holds careers through 2025 and needs a yearly rebuild. Questionable linemen and defenders now count too, at the chance they sit.

**Who has been playing lately (Dec 29, 2026).** College basketball now adds a "who's playing lately" piece (`shifts()` in `model/models/college_hoops.py`): each player's rating times the change in his share of the team's minutes, last three games against the season. The weight (.236) was fitted through 2024-25. In 2025-26 and 2026-27 it cut the squared error by 0.42 a game (90% range 0.22 to 0.63), or 0.39 with the books' earlier lines in. The typical miss falls only from 11.53 to 11.51 points; the closing line's is 11.35. Most of the gain comes from men who have stopped playing. Overall lineup talent, returning regulars, depth and youth added nothing more (`model/research/cbb_people.py`).

**Faster lineups and free news (Dec 29, 2026).** *NBA:* `model/data/nba_lineups.py` reads nba.com's daily lineup file. Once a team's card is confirmed, about half an hour before tip, inactive men count as out and "questionable" men in uniform count as playing. Expected fives are shown but change nothing. *NHL:* ESPN is now a second source for goalies, and the first source to confirm one counts. When both only expect the same man, he counts for 80% (an assumption, since nobody keeps the old lists). *News:* public Bluesky posts from Ian Rapoport (NFL), Daily Faceoff (NHL) and Scott Agness (NBA) join Google and Bing. RotoWire's feeds are not used because its terms don't allow it.

**The books' earlier lines (Dec 29, 2026).** `model/past_lines.py` keeps, for every finished game, how far the closing line sat from our own number (`past_lines.json`). If the books keep rating a team higher or lower than we do, its next game moves half of that way. The line of the game being forecast is never used, and half-life, pull and share are the only settings, the same for spreads, totals and winners. Typical miss (RMSE) or log loss on past games, before, after and at the close: college basketball margin 11.65, 11.54, 11.34 (10,167 games) and total 17.02, 16.89, 16.63; college football margin 16.16, 15.96, 15.44 (7,600 games, 2017-26) and total 16.47, 16.34, 16.04; NBA margin 14.43, 14.30, 13.94 (2,754); NFL margin 13.12, 13.05, 12.71 and total 13.48, 13.41, 13.11 (1,852); NHL winner .6747, .6717, .6656 and total 2.43, 2.35, 2.30 (3,048); MLB winner .6805, .6794, .6767 and total 4.431, 4.419, 4.383 (7,061). Every 90% range of the gain is above zero. College basketball, NHL and MLB were tested on close copies of the live models; the NBA and NFL tests used older versions that ignore some lineup news, and part of the NHL total gain is our old low bias, so expect less there. The six settings tried all helped, but the one used was picked after seeing them. The number is still behind the close and this is not an edge. It needs 60 games in a sport before it starts, so the NBA begins within days and the NFL next season. Early-total plays and the record itself keep using our number without it (`own()`). The NHL part of the starting record has the replay's low scoring taken out, because the live model already corrects it. Starting record for this season: `models/past_lines_seed.json`, built by `model/research/past_seed.py`. Tests: `past_lines4.py` (college basketball) and `past_lines5.py` (pro leagues). ESPN's stored power index looked updated after games, so it was not used.

**Bowls without the regular quarterback, and who was already missing (Dec 30, 2026).** In bowls and playoffs a missing regular quarterback now costs 6 points before credit for his backup, not 2.86 (`QB_BOWL` in `model/college_outs.py`, tested in `model/research/cfb_bowl_qb.py`). In 77 such bowls since 2016 the closing line put it at 7.0 points (standard error 0.6) and final margins at 14 (2.6). On 166 bowls from 2022 to 2026 our typical distance from the closing line fell from 4.01 to 3.68 and from the result from 15.38 to 14.95, better in all five seasons; every size from 4 to 7 helped, and 6 was picked after seeing them. "Missing" there is hindsight. Listed players without a number are now checked against box scores: a runner, receiver or defender with no stat in his team's last three games is marked as already out of our rating, which is what happened with a man hurt in September. Positions like LB/S are read, players in the portal or questionable are looked up in recent starting lineups too, and games on coming days get the same checks as today's.

**Many missing at once: tested, not used (Dec 30, 2026).** `model/research/cfb_many_out.py` asked whether losing several regulars costs more than adding them up. On 236 bowls since 2016, in the 92 where one side missed 3 or more extra men, our sum was already within 0.1 points of the closing line on average (standard error 0.4) and 0.6 of the result (1.8). None of seven extra charges (big totals, a quarterback plus skill players, counts past 3 or 6, two or more skill players, defenders past 3, a plain count) reliably improved seasons it wasn't fitted on. "Missing" is hindsight: regulars with no stat in the game. Linemen aren't in those box scores.

**College football opening ratings (from the 2027 season).** `model/college_football_start.py` starts each team from who is on its roster: last season's rating, the share of last season's rushing, receiving and passing yards its returning players made, what its transfers made elsewhere, its best quarterback against last year's, and the school's three seasons before. `model/research/cfb_start.py` replays the live code with opening-day rosters and weights fitted only on earlier seasons. Typical miss (RMSE) on 2022-26 margins, before, after and at the close: a team's first game 18.21, 17.11, 15.54 (240 games); second 15.90, 15.39, 14.78 (254); all games 15.82, 15.65, 15.10 (3,942), better in all five seasons. With past lines also on, all games go from 15.66 to 15.53. It stops helping by a team's seventh game, so 2026 was left alone. The live weights are fitted on all of 2016-26 (995 games). The test used rosters from game files; next season reads ESPN's team rosters daily until a team's first game, and if they still look like last year's it uses last season's ratings. Six ideas were compared before picking this one, and it is still behind the close. The same file rolls football's ratings into the new season by itself, so the yearly rebuild of football's `college_state.json` is optional.

**College football box scores (Dec 29, 2026).** `add_box()` in `model/models/college_rating.py` rates teams a second time on what the play deserved (yards, yards a play, first downs, third downs, penalties; no turnovers) and mixes that in at 35%. Box-score weights were fitted on 2015-21. On top of past lines, it cut the typical miss on 2022-26 margins from 15.71 to 15.64 (close 15.11) and totals from 15.85 to 15.79 (close 15.57), better in all five seasons for both; 35% was chosen among five shares tried on those seasons. Replaying the live code on 800 games this season, margin 15.95 to 15.61 and total 15.72 to 15.50 with both changes (close 14.90 and 15.19). If the box-score file is missing it falls back to scores.

**NFL player props (Dec 29, 2026).** Two changes, tested in `model/research/nfl_props2.py` and `nfl_props3.py` on 2025 and 2026 (weeks 1-15) players who had a posted line. Receptions and receiving yards now start from the usual rate for the position and learn from 2017-25 rather than two seasons. And each player moves half of the way towards how the books have priced him in earlier games this season (`past_props` in `prop_results.json`; tonight's line is never used). Average miss before, after, books: receptions 1.528, 1.501, 1.499; receiving yards 20.60, 20.32, 19.97; rushing yards 21.96, 21.80, 20.82; passing yards 58.59, 58.19, 56.60. All four 90% ranges of the gain are above zero. Touchdown passes got slightly worse and were left alone. The books still judge over and under better on every stat, so there are still no NFL prop plays. Wind, the passer's quality and the opponent by position added too little to use. Starting record: `models/past_props_seed.json`.
