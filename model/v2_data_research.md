# Sports Projections Model V2: Data Source Brief (V2.1 backtesting + V2.2 player impact)

Prepared by The Researcher for Chief of Staff (ask-wcad3h). Every source below was requested live from this box on **Fri Dec 25, 2026, ~7:40–8:10 AM ET**. Status codes are what came back. Nothing here was taken from documentation alone. Where something could not be verified, it says so.
Probe scripts and raw outputs are in `/workspace/v2-data-research/` (outside the model folder). No `.py` file in `/workspace/sports-model/` was touched.

Environment notes: Python has `pandas` and `requests`. **`pyarrow`, `fastparquet`, `duckdb`, `nflreadpy`, `nfl_data_py` and `pybaseball` are NOT installed.** Use the **CSV / CSV.GZ** assets (they exist for nearly every sportsdataverse/nflverse release) or install pyarrow if parquet is preferred.

---

## 0. Box Connectivity & Verification Matrix

| Source | Tested URL (example) | Status today | Key? | Verdict |
|---|---|---|---|---|
| ESPN scoreboard (hist. dates) | `site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates=20240315` | 200 (NBA/NHL/MLB) | No | Works. Completed games have **no** `odds` on the scoreboard object |
| **ESPN Core odds (historical)** | `sports.core.api.espn.com/v2/sports/{sport}/leagues/{lg}/events/{id}/competitions/{id}/odds` | 200 | No | **Best free historical odds source** (see §1.2). Watch for data-quality traps |
| ESPN summary pickcenter | `site.api.espn.com/.../summary?event=401585589` | 200, `pickcenter` = [] | No | Not useful for historical odds |
| Action Network v2 scoreboard | `api.actionnetwork.com/web/v2/scoreboard/nba?date=20250315&period=game` | 200 | No | Works. Historical markets only from certain seasons on (§1.2). One call came back 200 without a `games` key, so retry on that |
| Action Network v1 scoreboard | `api.actionnetwork.com/web/v1/scoreboard/nba?date=20240315` | 404 | No | Use v2 |
| Action Network books list | `api.actionnetwork.com/web/v1/books` | 200 | No | Maps book ids to names |
| SBR odds archives | `sportsbookreviewsonline.com/scoresoddsarchives/nba-odds-2021-22` | 200 (HTML tables) | No | Free open/close, but **ends in 2022-23 (partial)**. MLB xlsx ends at 2021 |
| aussportsbetting NBA xlsx | `aussportsbetting.com/historical_data/nba.xlsx` | 403 (Cloudflare challenge) | No | Blocked from box |
| The Odds API historical | `api.the-odds-api.com/v4/historical/...` | 401 | Yes (paid for historical) | Optional paid fallback |
| sportsdataverse-data GitHub releases | `github.com/sportsdataverse/sportsdataverse-data/releases/download/...` | 200 | No | Works. Main mirror for NBA/NHL/MLB history |
| hoopR-nba-data / fastRhockey-data releases | `github.com/sportsdataverse/hoopR-nba-data/releases/download/...` | 404 (old paths), repos list 0 releases | No | Use `sportsdataverse-data` instead |
| stats.nba.com | `stats.nba.com/stats/leaguegamelog...` | Read timeout (25 s) | No | Unreachable, as before |
| cdn.nba.com | `cdn.nba.com/static/json/staticData/scheduleLeagueV2.json` | 403 | No | Blocked, as before |
| pbpstats | `api.pbpstats.com/get-totals/nba?Season=2024-25&SeasonType=Regular+Season&Type=Player` | 200 | No | Works. **Player totals capped at 500 rows** |
| Basketball-Reference | `basketball-reference.com/leagues/NBA_2025_advanced.html` | 200 (BPM column present) | No | Works today. Respect ≤20 req/min. Season-level only, so leaky for walk-forward |
| NBA official injury PDF | `ak-static.cms.nba.com/referee/injury/Injury-Report_2026-12-24_05_00PM.pdf` | 200 | No | Works (live reports) |
| ESPN injuries | `site.api.espn.com/apis/site/v2/sports/{basketball/nba,hockey/nhl,baseball/mlb,football/nfl}/injuries` | 200 all four | No | Works (current state only) |
| darko.app leaderboard | `darko.app/leaderboard` | 404 | No | Not usable |
| dunksandthrees EPM | `dunksandthrees.com/epm` | 200 HTML | No | Page loads, but no data export verified. Don't depend on it |
| NHL API | `api-web.nhle.com/v1/schedule/2024-03-15`, `/gamecenter/{id}/boxscore` | 200 | No | Works |
| MoneyPuck | `moneypuck.com/moneypuck/playerData/seasonSummary/2026/regular/goalies.csv` | 200 | No | Works |
| Daily Faceoff starting goalies | `dailyfaceoff.com/starting-goalies/2026-12-26` | 200 (Next.js `__NEXT_DATA__`) | No | Works. Confirmation labels only on some dates |
| Daily Faceoff guessed API | `dailyfaceoff.com/api/1/starting-goalies/2026-12-24` | 404 | No | Doesn't exist. Parse the HTML page |
| PuckPedia | `puckpedia.com/starting-goalies` | 403 (Cloudflare) | No | Blocked |
| PuckAPI | `mcp.puckapi.com/v1/get_starting_goalies` | 404 | ? | Not usable as a plain GET |
| MLB Stats API | `statsapi.mlb.com/api/v1/schedule?sportId=1&date=2024-07-04&hydrate=probablePitcher,lineups,weather,venue` | 200 | No | Works, including historical lineups/probables |
| Baseball Savant CSV | `baseballsavant.mlb.com/leaderboard/custom?...&csv=true` | 200 | No | Works |
| FanGraphs | `fangraphs.com/api/leaders/major-league/data?...` and leaders page | 403 (Cloudflare) | No | **Blocked.** No FanGraphs FIP/xFIP/Stuff+/wRC+ from this box |
| Retrosheet gamelogs | `retrosheet.org/gamelogs/gl2025.zip`, `gl2026.zip` | 200 | No | Works (backup) |
| nflverse releases | `github.com/nflverse/nflverse-data/releases/download/...` | 200 (see §2.2) | No | Works |

---

## 1. V2.1: Historical games + closing odds (NBA, NHL, MLB)

### 1.1 Historical game results / schedules (verified)

**NBA** (stats.nba.com and cdn.nba.com are unreachable, so use the GitHub mirror):
- Team game logs: `https://github.com/sportsdataverse/sportsdataverse-data/releases/download/nba_stats_team_game_logs/team_game_logs_{YYYY}.csv`. 200 for 2024. Seasons run 1997 through **2027** (= 2026-27). Columns: `season_id, team_id, team_abbreviation, team_name, game_id, game_date, matchup, wl, min, fgm, fga, fg_pct, fg3m, fg3a, fg3_pct, ftm, fta, ft_pct, oreb, dreb, reb, ast, stl, blk, tov, pf, pts, plus_minus, video_available, season, season_type`. One row per team per game. Possessions can be estimated as FGA − OREB + TOV + 0.44·FTA.
- Player game logs: `.../nba_stats_player_game_logs/player_game_logs_{YYYY}.csv`. 200. 2027 file covers 2026-10-20 → 2026-12-23 (9,956 rows). Columns include `player_id, player_name, team_id, game_id, game_date, matchup, min, pts, plus_minus, season, season_type`.
- Game rosters (who dressed): `.../nba_stats_game_rosters/game_rosters_{YYYY}.csv`. 200. Columns: `player_id, first_name, last_name, jersey_num, team_id, ..., season, game_id, season_type_id`.
- Season key is the **ending year** (2025 = 2024-25). `timestamp.json` in each release gives `last_updated` (player game logs: 2026-12-24 09:41 EST).
- Fallback: ESPN scoreboard by date (200 for past dates) gives event ids, scores and teams.

**NHL**:
- `https://github.com/sportsdataverse/sportsdataverse-data/releases/download/nhl_schedules/nhl_schedule_{YYYY}.csv` (also `nhl_schedule_master.csv`). 200. Seasons 2010–2027. Columns: `game_id, season_full, game_type, game_date, game_time, home_team_abbr, away_team_abbr, ..., home_score, away_score, game_state, venue, ...`. The 2027 file has 1,344 regular-season rows, 2026-09-29 → 2027-04-10.
- Live/API: `https://api-web.nhle.com/v1/schedule/{YYYY-MM-DD}` (200 for 2024-03-15). Gamecenter boxscore `/v1/gamecenter/{gameId}/boxscore` (200).
- MoneyPuck team game-by-game: `https://moneypuck.com/moneypuck/playerData/careers/gameByGame/all_teams.csv`. 200, **~130 MB**, one file covering seasons 2008–2026 (the 2026 season has 1,200 "all"-situation rows so far). Columns start `team, season, name, gameId, playerTeam, opposingTeam, home_or_away, gameDate, position, situation, xGoalsPercentage, ...`.

**MLB**:
- `https://statsapi.mlb.com/api/v1/schedule?sportId=1&season=2023&gameType=R` (200, ~583 KB for a season). Supports `fields=` to trim. With `hydrate=probablePitcher,lineups,weather,venue` it also returns historical probables, lineups and weather (see §2.4).
- Mirror: `.../sportsdataverse-data/releases/download/mlb_schedules/mlb_schedule_{YYYY}.csv.gz`. 200. 1988–2026. Columns: `game_pk, game_date, game_datetime, season, game_type, status_code, detailed_state, home_team_id, home_team_name, home_score, away_team_id, away_team_name, away_score, venue_id, venue_name, double_header, game_number, series_description`. Note: `timestamp.json` says last updated 2026-10-29, so the 2026 postseason may be incomplete. Prefer statsapi for 2026.
- Retrosheet `gl{YYYY}.zip` 200 for 2025 and 2026 (backup).

### 1.2 Historical closing odds: what is and isn't free

**Summary:** Free historical odds for recent seasons **do exist** through the ESPN Core odds endpoint, with real quality traps. Action Network adds a multi-book check for recent seasons only. SBR archives are clean but stop in 2021–2023. There is no free, clean, fully labeled closing-odds file for 2023–2026 for all three sports. Treat ESPN/AN lines as "last stored pregame line (closing proxy)", not certified closes.

#### A. ESPN Core API odds (primary free source)
`GET https://sports.core.api.espn.com/v2/sports/{basketball|hockey|baseball}/leagues/{nba|nhl|mlb}/events/{eventId}/competitions/{eventId}/odds`
- Get `eventId` from `https://site.api.espn.com/apis/site/v2/sports/{sport}/{league}/scoreboard?dates=YYYYMMDD`.
- Each item is one provider. Useful fields: `provider.name`, `details`, `spread`, `overUnder`, `awayTeamOdds.moneyLine`, `homeTeamOdds.moneyLine`, and nested `open` / `close` / `current` objects on `homeTeamOdds`, `awayTeamOdds` (each with `pointSpread.american`, `spread.american` = juice, `moneyLine.american`) and on the item itself for totals (`open.total.american`, `close.total.american`, `over`/`under` juice).

Coverage seen (6 or fewer games sampled per date):

| Sport | Dates sampled | Odds present? | open/close objects |
|---|---|---|---|
| NBA | 2018-10-17, 2019-10-23, 2020-12-23, 2021-10-20 | Yes, many books (Caesars, DK, MGM, Westgate, consensus…) | **No open/close.** Only `current` |
| NBA | 2022-10-19 | Yes | `close` present only on provider "ESPN BET", and its `pointSpread.american` held **juice (-110)** instead of the spread |
| NBA | 2023-10-25, 2024-03-15 | Yes, many books | open + close populated (e.g. 2024-03-15 Betfair: home open +9.5 → close +10.5) |
| NBA | 2024-10-23, 2025-03-15, 2025-10-22 | Yes | Only ESPN BET + "ESPN Bet - Live Odds" |
| NBA | 2025-12-20 | Yes | Only DraftKings (open + close) |
| NHL | 2021-10-13 | Yes | current only |
| NHL | 2022-10-12, 2023-10-11 | Yes | close only on ESPN BET. In 2022 the close `pointSpread` held juice (-109) |
| NHL | 2024-03-15 | Yes, many books | open + close |
| NHL | 2024-10-09 → 2025-10-08 | Yes | ESPN BET (+ live) |
| NHL | 2025-12-20 | Yes | DraftKings |
| MLB | 2021-04-05, 2022-04-10 | Yes | current only |
| MLB | 2023-04-05, 2023-07-15, 2024-04-05 | Yes, many books | open/close present but **spread open/close = "+0"** while `current` has the real ±1.5 run line |
| MLB | 2025-04-05 | Yes | ESPN BET. **Open run line values were -4.5, +1.5, -2.5** (not valid run lines). Close was ±1.5 |
| MLB | 2026-04-05, 2026-09-20 | Yes | DraftKings, open + close |

Rules the pipeline must apply:
1. **Drop any provider whose name contains "Live Odds".** Their `current` can be an in-game line (e.g. NBA 2021-10-20 "Caesars Sportsbook (New Jersey) - Live Odds" total 248.5 vs ~223 pregame; MLB 2022-04-10 live total 3.5 vs 8.5).
2. Also drop non-book providers `consensus`, `teamrankings`, `accuscore` when they lack prices, and any moneyline of 0.
3. **Older seasons (through ~2021-22): no open/close.** Use `current` on non-live books for completed games as the closing proxy, and label it `close_proxy_unlabeled`. It sits in line with the other books' pregame numbers, but ESPN doesn't say it is the close.
4. **Validate `close` before trusting it:** if the spread equals the juice (e.g. -110) or is 0 in MLB, fall back to `current`/`spread`. For MLB, reject run lines whose absolute value isn't 1.5.
5. Prefer the explicit `close` when valid (2023-24 onward). Keep `open` for line-movement features, but don't trust MLB open run lines in 2025.
6. Provider mix changes by season (many books → ESPN BET → DraftKings). Record `provider` per row. No Pinnacle.

#### B. Action Network v2 (secondary, recent seasons)
`GET https://api.actionnetwork.com/web/v2/scoreboard/{nba|nhl|mlb}?date=YYYYMMDD&period=game`
- `games[].markets` is keyed by book id, then `event.{spread|total|moneyline}` arrays of `{side, value, odds, is_live}`. Teams are in `games[].teams` (`id`, `full_name`), with `home_team_id`, `away_team_id`, `start_time`, `status`.
- Book ids (from `/web/v1/books`): 15 = Consensus, **30 = "Open"**, 68 = DK NJ, 69 = FanDuel NJ, 71 = BetRivers NJ, 75 = BetMGM NJ.
- Historical market availability (sampled):
  - NBA: none on 2021-10-20 or 2022-10-19. 2023-10-25 had book 15 only. From 2024-10-23 on, books 15/30/68/69/71/75.
  - NHL: none on 2021-10-13, 2022-10-12, 2023-10-11. From 2024-10-09 on, multi-book.
  - MLB: none on 2021-04-05, 2022-04-10, 2023-04-05, 2023-07-15. From 2024-04-05 on, multi-book.
- Completed-game lines for books 15/68/69 line up with ESPN **close** (e.g. NBA 2025-03-15 OKC@DET: AN consensus home +4, ESPN BET close +4.5, open +6.5). So treat them as a closing proxy.
- Book 30 is named "Open" but is **not reliable as an opening line**. On NBA 2025-03-15 it was near ESPN's open, but on NHL 2025-03-15 WSH@SJS, AN30 total 5.5 = ESPN close total, while AN consensus 6.5 = ESPN open. Don't use book 30 as "open" without validation.

#### C. SportsBookReviewSonline archives (clean open/close, older seasons only)
- NBA: HTML tables at `https://www.sportsbookreviewsonline.com/scoresoddsarchives/nba-odds-{YYYY-YY}`, e.g. `nba-odds-2021-22` (200, 2,646 rows). Columns: `Date, Rot, VH, Team, 1st..4th, Final, Open, Close, ML, 2H`. The visitor row carries totals in Open/Close and the home row carries spreads. **Latest listed season is 2022-23, and it is partial** (1,328 rows, 10/18 → 1/16). The page says the archive "will not be updated".
- NHL: `.../nhl-odds-{YYYY-YY}`. Columns: `Date, Rot, VH, Team, 1st..3rd, Final, Open, Close, PuckLine, OpenOU, CloseOU`. 2021-22 is complete (2,802 rows). **2022-23 is partial** (684 rows, 10/07 → 11/27).
- MLB: xlsx `https://www.sportsbookreviewsonline.com/wp-content/uploads/sportsbookreviewsonline_com_737/mlb-odds-2021.xlsx` (200). Columns: `Date, Rot, VH, Team, Pitcher, innings, Final, Open, Close, RunLine, juice, OpenOU, juice, CloseOU, juice`. 2022–2025 xlsx return 404. **Ends at 2021.**
- Team names are short strings ("LALakers", "GoldenState"), so a name crosswalk is needed. `openpyxl` is installed.

#### D. Not available / blocked
- aussportsbetting historical xlsx: 403 Cloudflare.
- FanGraphs: 403 (not odds, but noted).
- The Odds API historical: 401 without a key, and historical data is a paid feature.
- sportsdataverse `espn_nba_event_odds`, `espn_nhl_event_odds`, `yahoo_nba_odds`: **only `*_2027.parquet`** exists. These are daily forward snapshots from the current season ("history exists only because it is snapshotted"), not multi-season history. Parquet only, and pyarrow isn't installed.
- GitHub repos advertising "closing odds" (e.g. `ovignez-hash/*`, `minmaxxxer/*`) are 0-star sample or marketing repos. Not downloaded and not recommended.

**Honest gap statement for V2.1:**
- 2021–22 → early 2022-23: SBR gives labeled Open/Close for NBA/NHL (MLB through 2021), and ESPN `current` gives an unlabeled closing proxy.
- 2023 → 2026: only ESPN Core (plus AN from 2023-24 NBA / 2024-25 NHL / 2024 MLB) give free lines. These are closing **proxies** with the traps above. Label them `odds_source=espn_core_close_proxy` and keep a `quality` flag.
- Nothing free gives timestamped odds history (line at T-24h, T-1h). Only open and close/last are available. So the backtest can't replay "the line as of prediction time" unless we log snapshots going forward.
- Recommendation: start logging our own timestamped odds snapshots now (Action Network v2 + ESPN) into storage, so future backtests have true as-of lines.

### 1.3 V2.1 pipeline recommendation
1. Games: NBA `nba_stats_team_game_logs` CSV. NHL `nhl_schedules` CSV or NHL API. MLB statsapi season schedule. Key by source game id and store source + retrieval timestamp.
2. Odds: for each game, pull ESPN Core odds by ESPN event id. Map ESPN events to source games by date + team names. Apply the §1.2 rules. Cross-check against AN v2 where AN has markets, and against SBR where it covers the season. Flag disagreements > 1 point (NBA) or > 0.5 (NHL/MLB totals).
3. Store open and close separately. Use close **only as a benchmark/CLV reference**, per directive §13. For "market at prediction time", use open as the conservative stand-in and label it that way.
4. Cache raw JSON per event. Throttle politely (no published rate limits were observed, and no 429s occurred today).

---

## 2. V2.2: Player impact, playing time, lineups, injuries

### 2.1 NBA
- **Player impact (walk-forward safe):** `https://github.com/sportsdataverse/sportsdataverse-data/releases/download/nba_current_impact/nba_current_impact_{YYYY}.csv`. 200. Seasons 2007–2027. Release note: "each player's expected offense/defense impact per 100 possessions as of opening night and every 7 days after, from the games before the date only". Columns: `player_id, as_of, season, o_current_impact, d_current_impact, current_impact, o_prior, d_prior, off_poss, def_poss, last_game_date, o_prior_weight, d_prior_weight, prior_weight`. The 2027 file has `as_of` from 2026-10-20 to 2026-12-24. **Use the latest `as_of` strictly before the prediction timestamp.**
- Season-level impact (for priors only, **leaky within the same season**): `.../nba_player_impact/nba_player_impact_{YYYY}.csv`. 200. Columns include `o_rapm, d_rapm, rapm, o_adj_rapm, adj_rapm, ospm, dspm, spm, obpm, dbpm, bpm, war, min, gp, o_box_prior, o_reml_rapm, ...`. Use the prior season's file as a preseason prior.
- Minutes/usage: `player_game_logs_{YYYY}.csv` (`min`, box stats). pbpstats `get-totals/nba?Season=2024-25&SeasonType=Regular+Season&Type=Player` (200) returns `Minutes, Usage, OnOffRtg, OffPoss, DefPoss, PlusMinus`, **but caps at 500 rows**, so split by `FromDate`/`ToDate` (January 2025 alone returned 474). `Type=Team`, `Type=Lineup`, `Type=Opponent` also 200. `SeasonType` must be `Regular Season` (a 422 lists the allowed values).
- Lineups/rotations: `.../nba_stats_game_lineups/nba_lineups_{YYYY}.csv.gz` (release exists, 1997–2027; per-game lineup stints). Game rosters as above. These show who actually played, which is fine for reconstructing historical availability after the fact.
- Historical injuries: `.../nba_stats_injury_report/injury_report_{YYYY}.csv`. 200. Seasons 2019–2027. Every published report version, with `report_datetime` (UTC), so it supports as-of reconstruction. Columns: `season, report_datetime, game_date, game_time, report_matchup, away_team_abbr, home_team_abbr, team, report_player_name, current_status, reason, category, previous_status, game_id, team_id, person_id, match_method`. Statuses: Available, Probable, Questionable, Doubtful, Out (plus blanks). The 2027 file has 128,498 rows, latest `report_datetime` 2026-12-24T00:00.
- Live injuries: official PDF `https://ak-static.cms.nba.com/referee/injury/Injury-Report_{YYYY-MM-DD}_{HH}_{MM}{AM|PM}.pdf` (200 for 2026-12-24 05:00 PM; text extracts cleanly with `pdftotext -layout`; includes "NOT YET SUBMITTED" teams, which must **not** be read as healthy). ESPN `/basketball/nba/injuries` (200): `injuries[].injuries[]` with `status, date, athlete.displayName, athlete.id, details`.
- ESPN athlete gamelog `site.web.api.espn.com/apis/common/v3/sports/basketball/nba/athletes/{id}/gamelog` (200; labels MIN, FG, 3PT, FT, REB, AST, BLK, STL, PF, TO, PTS). `/stats` also 200.
- BPM from Basketball-Reference advanced page: 200 today, but season-level and scrape-based. Prefer `nba_current_impact`.
- EPM/DARKO: no verified free machine-readable feed (darko 404; dunksandthrees HTML only).

### 2.2 NFL (nflverse GitHub releases; `nflreadpy` not installed, so download CSVs directly)
Base: `https://github.com/nflverse/nflverse-data/releases/download/`
| Dataset | URL | Status | Key columns |
|---|---|---|---|
| Snap counts | `snap_counts/snap_counts_{2025,2026}.csv` | 200 | `game_id, season, week, player, pfr_player_id, position, team, opponent, offense_snaps, offense_pct, defense_snaps, defense_pct, st_snaps, st_pct` |
| Player weekly stats | `stats_player/stats_player_week_{2025,2026}.csv` | 200 | includes `passing_epa, passing_cpoe, rushing_epa, receiving_epa, target_share, air_yards_share, wopr, pacr` |
| Old player_stats path | `player_stats/player_stats_2025.csv` | **404** | use `stats_player/` |
| Depth charts 2025/2026 | `depth_charts/depth_charts_{2025,2026}.csv` | 200 (2026 file ~91 MB) | `dt, team, player_name, espn_id, gsis_id, pos_grp, pos_name, pos_abb, pos_slot, pos_rank`. Timestamped snapshots: 2026 has 278 distinct dates, 2026-03-22 → 2026-12-25, so as-of joins are possible |
| Depth charts 2024 | `depth_charts/depth_charts_2024.csv` | 200 | **Different schema**: `season, club_code, week, depth_team, gsis_id, depth_position, ...` |
| Participation | `pbp_participation/pbp_participation_{2023,2025}.csv` | 200 | `nflverse_game_id, play_id, offense_personnel, defense_personnel, number_of_pass_rushers, was_pressure, offense_players, defense_players, route, defense_coverage_type, ...` |
| Participation 2026 | `pbp_participation/pbp_participation_2026.csv` | **404** | not published yet. Use snap counts for 2026 |
| Injuries | `injuries/injuries_{2025,2026}.csv` | 200 | `season, week, team, gsis_id, position, full_name, report_primary_injury, report_status, practice_primary_injury, practice_status` |
| Rosters | `rosters/roster_2025.csv`, `weekly_rosters/roster_weekly_2025.csv` | 200 | `gsis_id, espn_id, position, depth_chart_position, status, ...` (weekly has a week column for as-of rosters) |
| Games + closing lines | `raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv` | 200 (prior probe) | includes `away_moneyline, home_moneyline, spread_line, away_spread_odds, home_spread_odds, total_line, under_odds, over_odds, away_qb_id, home_qb_id, temp, wind` |
OL/pressure proxies: `was_pressure` and `number_of_pass_rushers` in participation (through 2025), plus snap shares for OL from snap counts.

### 2.3 NHL
- **Confirmed/projected starters (live + dated pages):** `https://www.dailyfaceoff.com/starting-goalies/{YYYY-MM-DD}` (200). Parse `<script id="__NEXT_DATA__">` → `props.pageProps.data[]`. Fields: `homeTeamAbbreviation, homeGoalieName, homeGoalieId, homeNewsStrengthName, homeNewsStrengthId, homeNewsDetails, homeNewsCreatedAt` (and the `away*` equivalents), `time`.
  - 2025-03-15: strength names include "Confirmed". 2026-12-26 and 2026-12-27: names listed (e.g. Markstrom, Vasilevskiy) but **strength fields were null**, so treat those as projected.
  - 2026-12-23 and today 2026-12-25: 0 games listed.
  - The page shows current/latest state. It is **not** a timestamped archive, so it can't prove what was known pregame historically.
- NHL API does **not** publish confirmed starters pregame. `/v1/gamecenter/{id}/landing` → `matchup.goalieComparison.{homeTeam|awayTeam}.leaders[]` lists the season's goalies (`playerId, gamesPlayed, gaa, savePctg, record`), which is not a starter designation.
- **Historical actual starters:** `/v1/gamecenter/{id}/boxscore` → `playerByGameStats.{awayTeam|homeTeam}.goalies[]` with `starter` true/false, `playerId`, `toi` (200). Bulk: `.../sportsdataverse-data/releases/download/nhl_goalie_boxscores/goalie_box_{YYYY}.csv` (200; 2010–2027; columns include `player_id, player_name, starter, decision, toi, shots_against, saves, goals_against, game_id, season, game_date`; the 2027 file runs through 2026-12-22). Using the actual starter in a backtest is near-closing information. Report results both ways (actual starter vs projected starter = previous starter / most-used goalie).
- Rosters/scratches: `nhl_game_rosters/game_rosters_{YYYY}.csv`, `nhl_scratches/scratches_{YYYY}.csv` (releases exist, 2010–2027).
- **Goalie GSAx:** MoneyPuck `https://moneypuck.com/moneypuck/playerData/seasonSummary/{2025|2026}/regular/goalies.csv` (200). Columns include `playerId, season, name, team, situation, games_played, icetime, xGoals, goals, ongoal, highDangerxGoals, ...`. GSAx = `xGoals − goals` (filter `situation`). Season summaries are full-season, so for walk-forward use game-level data.
- **Game-level goalie/skater xG:** `https://moneypuck.com/moneypuck/playerData/playerGameByGame/{season}/regular/{playerId}.csv` (200 for goalie 8476945, season 2025). Columns start `playerId, name, gameId, playerTeam, opposingTeam, home_or_away, gameDate, position, situation, icetime, xGoals, goals, ...`. This needs one request per player. Season-level skater xG: `seasonSummary/{YYYY}/regular/skaters.csv` (200; `I_F_xGoals, onIce_xGoalsPercentage, offIce_xGoalsPercentage, gameScore, ...`). Lines: `seasonSummary/{YYYY}/regular/lines.csv` (200).
- Injuries: ESPN `/hockey/nhl/injuries` (200). sportsdataverse `espn_nhl_injuries` snapshots only cover 2026–2027.
- `nhl_pregame_snapshots_2027.parquet` exists (17 KB) but is parquet only and wasn't inspected.

### 2.4 MLB
- **Probables, lineups, weather (live and historical):** `https://statsapi.mlb.com/api/v1/schedule?sportId=1&date=YYYY-MM-DD&hydrate=probablePitcher,lineups,weather,venue` (200).
  - 2022-07-04, 2024-07-04, 2026-09-20: all games had `lineups.homePlayers/awayPlayers` (batting order, 9 names), home probable pitcher, and `weather` (`condition, temp, wind` like "8 mph, Out To LF").
  - Historical `lineups` are the lineups that played, not a timestamped pregame posting.
  - Offseason/future dates (2026-12-25, 2027-03-27, 2027-04-01) returned no probables or lineups yet.
- **Bullpen workload:** `https://statsapi.mlb.com/api/v1/game/{gamePk}/boxscore` (200). `teams.{home|away}.pitchers` lists pitcher ids in order, and `players.ID{pid}.stats.pitching.numberOfPitches` / `inningsPitched`. Per pitcher: `https://statsapi.mlb.com/api/v1/people/{pid}/stats?stats=gameLog&group=pitching&season=2026` (200; `numberOfPitches, gamesStarted, date`). Sum relief appearances over the prior 1–3 days.
- **Platoon splits:** `https://statsapi.mlb.com/api/v1/stats?stats=statSplits&group=hitting&season=2025&sportIds=1&sitCodes=vl,vr&playerPool=ALL` (200; `vl`/`vr` splits with avg/obp/slg/ops). Same for `group=pitching`.
- **Pitcher/batter quality:** Baseball Savant CSVs (200):
  - `https://baseballsavant.mlb.com/leaderboard/expected_statistics?type=pitcher&year=2025&position=&team=&filterType=pa&min=1&csv=true` (and `type=batter`): `player_id, pa, woba, est_woba, ...`
  - `https://baseballsavant.mlb.com/leaderboard/custom?year=2025&type=pitcher&filter=&min=1&selections=p_formatted_ip,k_percent,bb_percent,xwoba,barrel_batted_rate,hard_hit_percent&csv=true` (and `type=batter`)
  - `https://baseballsavant.mlb.com/statcast_search/csv?...&group_by=name` (200)
  - The `r=vs-lhp` parameter on the custom leaderboard was **ignored** (identical values), so use statsapi sitCodes for platoon splits.
  - Savant season leaderboards are full-season, so for walk-forward either use prior-season values or rebuild from pitch-level Statcast with date filters.
- **FIP** can be computed from statsapi season pitching stats (`homeRuns, baseOnBalls, hitBatsmen, strikeOuts, inningsPitched`; keys verified). **xFIP, SIERA, Stuff+, wRC+ are FanGraphs metrics, and FanGraphs returned 403 from this box.** Use Savant xwOBA / K% / BB% as substitutes, or compute xFIP from league HR/FB if fly-ball data is pulled.
- Injuries: ESPN `/baseball/mlb/injuries` (200).

---

## 3. Recommendations

**V2.1 backtest data**
1. Build a game table per sport from the verified CSVs/APIs in §1.1. Keep 2021-22 through 2025-26 where possible.
2. Build an odds table from ESPN Core, cleaned with the §1.2 rules, cross-checked with AN (recent) and SBR (older). Store `open_*`, `close_*`, `provider`, `odds_quality`, `is_close_labeled`.
3. Mark closing odds as benchmark-only. Where only open is available as a pre-game line, say so in reports.
4. Start forward snapshot logging of odds, injuries, goalies and lineups with timestamps, because historical as-of odds don't exist for free.

**V2.2 player pipeline**
- NBA: `nba_current_impact` (as-of) + player game logs (minutes) + `nba_stats_injury_report` (versioned, as-of) + game rosters. Live: NBA PDF + ESPN injuries.
- NFL: nflverse snap counts, `stats_player_week`, timestamped depth charts (2025+), injuries, weekly rosters. Participation through 2025.
- NHL: Daily Faceoff for confirmed/projected starters (snapshot it going forward), boxscore `starter` for history, MoneyPuck goalie/skater xG (game-level per player for as-of GSAx).
- MLB: statsapi probables/lineups/weather/boxscores/splits, Savant expected stats and K/BB/barrel. No FanGraphs.
