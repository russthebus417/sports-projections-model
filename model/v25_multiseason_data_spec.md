# V2.5 Wave 2 — Multi-Season Splits (Priority 7) & Game Start Timestamps (Priority 4)

Prepared by The Researcher, Fri Dec 25, 2026 (ET). Every count, field name and sample value below comes from live probes run from this box today, unless it is marked **UNVERIFIED**. Scratch probes and raw downloads are in `/workspace/v25-data-probes/`. No `.py`, `.sql` or `.json` file in `/workspace/sports-model/` was written by this task.

---

## 0. What the 2,209-game dev/val sample already used

From `output/backtest_v21_report.json` and the defaults in `backtest/runner.py`, `runner_v22.py` and `runner_v23.py`. V2.1, V2.2 and V2.3 all used the same windows.

| Sport | Dev/val OOS window | Reported OOS games | Games in window (source) | Also used as walk-forward training history |
|---|---|---:|---|---|
| NFL | 2025 REG weeks 5–15 (2025-10-02 → 2025-12-15) + 2026 REG weeks 5–15 (2026-10-08 → 2026-12-21) | 320 (160 + 160) | 320 | Weeks 1–4 of 2025 and of 2026 (Elo warm-up, prior weeks) |
| NBA | 2025-26 regular season, 2026-01-01 → 2026-03-15 | 505 | 515 games; 513 pair through the home `vs.` row; 507 have Action Network odds on all 3 markets | 2025-26 from 2025-10-21 (runner_v22/v23 use `gdate >= 2025-11-15`) |
| NHL | 2025-26 regular season, 2026-01-01 → 2026-03-15 | 418 | 431 completed; 418 have AN odds on all 3 markets | 2025-26 from 2025-10-07 (`gdate >= 2025-11-01`) |
| MLB | 2026 regular season, 2026-06-01 → 2026-08-15 | 966 | 967 completed (statsapi, unique `gamePk`) | 2026 from Opening Day (`>= 2026-04-15`), plus 2025 starter FIP |

320 + 505 + 418 + 966 = 2,209.

**Rule:** treat the whole date window as consumed, including the few games dropped for missing odds or failed pairing. Treat the earlier in-season games used as training history as consumed too.

---

## 1. Priority 7 — Multi-season coverage (live-verified today)

### 1.1 Game results and schedules

**NFL: `https://github.com/nflverse/nfldata/raw/master/data/games.csv`** (HTTP 200). Seasons run 1999–2026. Fields: `game_id, season, game_type, week, gameday, weekday, gametime, away_team, home_team, scores, location, spread_line, away_spread_odds, home_spread_odds, total_line, under_odds, over_odds, away_moneyline, home_moneyline, roof, temp, wind, espn, ...`. `gametime` is never null from 2018 on.

| Season | REG games (completed) | REG dates | Playoffs | Spread + total + both MLs present |
|---|---|---|---|---|
| 2021 | 272 (272) | 2021-09-09 → 2022-01-09 | 13 | 272/272 |
| 2022 | 271 (271) | 2022-09-08 → 2023-01-08 | 13 | 271/271 |
| 2023 | 272 (272) | 2023-09-07 → 2024-01-07 | 13 | 272/272 |
| 2024 | 272 (272) | 2024-09-05 → 2025-01-05 | 13 | 272/272 |
| 2025 | 272 (272) | 2025-09-04 → 2026-01-04 | 13 (2026-01-10 → 2026-02-08) | 272/272 |
| 2026 | 272 (225) | 2026-09-09 → 2027-01-10 | not yet played | 256/272. Week 18 (16 games) has no lines yet |

2026 week by week: weeks 1–15 are complete (208 games). Week 16 (2026-12-24 → 12-28) has 1 of 16 completed. Weeks 17–18 have 0 completed.

**NBA: sportsdataverse `nba_stats_team_game_logs/team_game_logs_{YYYY}.csv`**. The season key is the ending year. There is one row per team per game and a `season_type` of `regular-season` or `playoffs`. **There is no start-time field.**

| Key | Season | RS games | RS dates | Playoff games | Games that can't be paired (both rows show `@`, neutral site) |
|---|---|---:|---|---:|---:|
| 2022 | 2021-22 | 1230 | 2021-10-19 → 2022-04-10 | 87 | 0 |
| 2023 | 2022-23 | 1230 | 2022-10-18 → 2023-04-09 | 84 | 0 |
| 2024 | 2023-24 | 1230 | 2023-10-24 → 2024-04-14 | 82 | 0 |
| 2025 | 2024-25 | 1230 | 2024-10-22 → 2025-04-13 | 84 | 5 |
| 2026 | 2025-26 | 1230 | 2025-10-21 → 2026-04-12 | 85 | 5 |
| 2027 | 2026-27 | 452 | 2026-10-20 → 2026-12-23 | 0 | 1 |

Start times come from sportsdataverse `espn_nba_schedules/nba_schedule_{YYYY}.csv` (HTTP 200 for 2022–2027). See §2.2.

**NHL: sportsdataverse `nhl_schedules/nhl_schedule_{YYYY}.csv`**. `game_type` is `R` or `P`. `game_time` is UTC and ends in `Z`.

| Key | Season | RS games | RS dates | Playoffs |
|---|---|---:|---|---|
| 2022 | 2021-22 | 1312 | 2021-10-12 → 2022-05-01 | 89 |
| 2023 | 2022-23 | 1312 | 2022-10-07 → 2023-04-14 | 88 |
| 2024 | 2023-24 | 1312 | 2023-10-10 → 2024-04-18 | 88 |
| 2025 | 2024-25 | 1312 | 2024-10-04 → 2025-04-17 | 86 |
| 2026 | 2025-26 | 1312 | 2025-10-07 → 2026-04-16 | 82 (2026-04-18 → 06-15) |
| 2027 | 2026-27 | 1344 scheduled, **600 completed** | completed 2026-09-29 → 2026-12-22 | — |

**MLB: `https://statsapi.mlb.com/api/v1/schedule?sportId=1&season=YYYY&gameType=R,F,D,L,W`**.
- **Trap:** postponed games come back with `status.abstractGameState == "Final"` but `detailedState == "Postponed"` and no score. The same `gamePk` appears again on the makeup date.
- The current loader keeps rows where `abstractGameState == "Final"` and a score is present, then drops duplicate `game_id`. That is safe. Any new loader must also require a score, or filter out `detailedState in ("Postponed","Cancelled")`.

| Season | Unique scored REG games | REG dates (officialDate) | Postseason scored |
|---|---:|---|---|
| 2021 | 2429 | 2021-04-01 → 2021-10-03 | 37 |
| 2022 | 2430 | 2022-04-07 → 2022-10-05 | 40 |
| 2023 | 2430 | 2023-03-30 → 2023-10-01 | 41 |
| 2024 | 2429 | 2024-03-20 → 2024-09-30 | 43 |
| 2025 | 2430 | 2025-03-18 → 2025-09-28 | 47 |
| 2026 | 2429 | 2026-03-25 → 2026-09-27 | 40 (2026-09-29 → 10-28) |

### 1.2 Historical odds coverage

**Action Network v2** `https://api.actionnetwork.com/web/v2/scoreboard/{nba|nhl|mlb}?date=YYYYMMDD&period=game`. I pulled every date for 2021–22 through the current season: 4,359 daily files. A game counts as covered when a book other than 30 ("Open") has both sides of the moneyline, spread and total, with `is_live` not true. The `season` field is the **start year** (2025 = 2025-26).

| Sport | Season | Completed games (AN) | All 3 markets | Notes |
|---|---|---:|---:|---|
| NBA | 2021-22, 2022-23 | 1233, 1231 | 0% | No AN markets |
| NBA | 2023-24 | 1230 | 100% | Book 15 (consensus) only |
| NBA | 2024-25 | 1235 | 98.9% | Multi-book |
| NBA | 2025-26 | 1231 | 95.9% | Multi-book |
| NBA | 2026-27 to date | 453 | 100% | |
| NHL | 2021-22 → 2023-24 | 1299 / 1313 / 1312 | 0% | No AN markets |
| NHL | 2024-25 | 1313 | 99.3% | |
| NHL | 2025-26 | 1312 | 96.6% | |
| NHL | 2026-27 to date | 600 | 99.8% | |
| MLB | 2021, 2022, 2023 | 2410 / 2427 / 2430 | 0% | No AN markets |
| MLB | 2024 | 2428 | 99.7% | |
| MLB | 2025 | 2431 | 99.2% | |
| MLB | 2026 | 2429 | ~100% | 2428 of 2429 have all 3 |

Dev-window gaps in AN: NBA 8 games, NHL 13 games, MLB 1 game (BOS@COL 2026-06-22 has ML and spread but no total).

Forward windows, AN all-3 coverage:
- NBA 2026-03-16 → 04-12: 219/219
- NHL 2026-03-16 → 04-16: 247/250
- MLB 2026-08-16 → 09-27: 574/574
- NBA 2026-27: 453/453
- NHL 2026-27: 599/600

**ESPN Core odds** `https://sports.core.api.espn.com/v2/sports/{sport}/{league}/events/{id}/competitions/{id}/odds`. This is a **weekly sample** (one scoreboard date every 7 days), not a full census. ESPN `season.year` is the ending year for NBA and NHL.

| Sport | Sampled seasons with usable lines | Labeled `close` on spread |
|---|---|---|
| NBA | 2018-19 → 2026-27: 97–100% of sampled games have a usable spread and ML | Valid from 2023-24. In 2022-23 the `close` object exists but the spread close is invalid (juice). Before that there is no `open`/`close` |
| NHL | 2018-19: **0 of 110 sampled games had any book**. 2019-20 → 2026-27: 98–100% | Valid from 2023-24. Same 2022-23 caveat |
| MLB | 2018 → 2026: 91–100% (2018: 205/225) | Valid from 2024. In 2022–23 the run-line close is invalid |

So the older seasons still have a closing **proxy**: ESPN `current` on non-live books, labeled `close_proxy_unlabeled`. Apply the cleaning rules in `v2_data_research.md` §1.2: drop "Live Odds" providers, reject juice-as-spread, and reject MLB run lines that aren't ±1.5.

**Honest gaps:**
- No free source gives timestamped historical odds (the line at T-24h, T-6h, T-1h or T-15m) for any sport. Only open and close/last-stored lines exist.
- AN has no NBA markets before 2023-24, no NHL markets before 2024-25, and no MLB markets before 2024.
- The sportsdataverse `espn_*_event_odds` releases only hold the current season, in parquet, and no parquet reader is installed.
- NFL `games.csv` lines are closing lines with no timestamp.

### 1.3 Proposed chronological splits (zero overlap, disjoint from the 2,209)

Counts are completed games from the schedule sources. Odds coverage is in §1.2. Where odds are missing, score the game for accuracy only and exclude it from betting metrics.

**NBA**
| Split | Window | Games |
|---|---|---:|
| (a) Training | 2021-22 + 2022-23 RS (2021-10-19 → 2023-04-09) | 2460 |
| (b) Hyperparameter selection | 2023-24 RS + 2024-25 RS (2023-10-24 → 2025-04-13) | 2460 |
| (c) Calibration | 2025-26 RS, 2025-10-21 → 2025-12-31 | 496 |
| consumed dev/val | 2026-01-01 → 2026-03-15 | 515 |
| **(d) Untouched final test** | 2025-26 RS 2026-03-16 → 2026-04-12 (219) + 2026-04-18 → 06-13 playoffs (85) + 2026-27 RS 2026-10-20 → 2026-12-23 (452) | **756** |
| (e) Prospective paper | 2026-27 games starting after the parameter freeze (freeze timestamp to be recorded) | — |

**NHL**
| Split | Window | Games |
|---|---|---:|
| (a) Training | 2021-22 + 2022-23 RS | 2624 |
| (b) Hyperparameter selection | 2023-24 + 2024-25 RS | 2624 |
| (c) Calibration | 2025-26 RS, 2025-10-07 → 2025-12-31 | 631 |
| consumed dev/val | 2026-01-01 → 2026-03-15 | 431 |
| **(d) Untouched final test** | 2025-26 RS 2026-03-16 → 2026-04-16 (250) + playoffs 2026-04-18 → 06-15 (82) + 2026-27 RS completed through 2026-12-22 (600) | **932** |
| (e) Prospective paper | 2026-27 games after the freeze | — |

**MLB**
| Split | Window | Games |
|---|---|---:|
| (a) Training | 2021 + 2022 + 2023 RS | 7289 |
| (b) Hyperparameter selection | 2024 + 2025 RS | 4859 |
| (c) Calibration | 2026 RS, 2026-03-25 → 2026-05-31 | 887 |
| consumed dev/val | 2026-06-01 → 2026-08-15 | 967 |
| **(d) Untouched final test** | 2026 RS 2026-08-16 → 2026-09-27 (575) + 2026 postseason (40) | **615** |
| (e) Prospective paper | 2027 season (starts spring 2027) | — |

Playoffs are optional in (d). Report them separately, because rotations and rest differ from the regular season.

**NFL: the dev sample consumed the current partial season through week 15 (2026-12-21).** Only 1 game of week 16 was complete when `games.csv` was downloaded today. So there is no usable completed forward window yet.
| Split | Window | Games |
|---|---|---:|
| (a) Training | 2019 + 2020 + 2021 (REG + playoffs) | 267 + 269 + 285 = 821 |
| (b) Hyperparameter selection | 2022 + 2023 (REG + playoffs) | 284 + 285 = 569 |
| (c) Calibration | 2024 REG + playoffs (2024-09-05 → 2025-02-09) | 285 |
| (d-1) Historical holdout, **secondary** | 2025 REG weeks 16–18 (2025-12-18 → 2026-01-04, 48) + 2025 playoffs (13) | 61 |
| consumed dev/val | 2025 weeks 5–15 and 2026 weeks 5–15 | 320 |
| **(d-2) Untouched final test, primary** | **Forward only:** 2026 REG weeks 16–18 (2026-12-24 → 2027-01-10) + 2026 playoffs, scored only after the freeze | 48 REG + 13 playoff once complete |
| (e) Prospective paper | Same games as (d-2), logged before kickoff | — |

Caveats for NFL:
- (d-1) comes before the consumed 2026 weeks 5–15. It is disjoint from the 2,209, but the current configurations were chosen with knowledge of later games. Label it `historical_holdout_not_prospective`.
- 2025 weeks 1–4 and 2026 weeks 1–4 were warm-up history. Don't reuse them as test data.

**Selection-bias caveat for all sports.** The NBA 75/25 blend and other V2.2/V2.3 choices were made on the dev windows. For NBA, NHL and MLB, (d) comes after those windows, so it is a true forward test **only if** parameters are frozen before anyone scores (d), and (d) is scored once. Keep a log of every experiment, including failed ones.

---

## 2. Priority 4 — Exact game start timestamps (live-verified)

### 2.1 NFL
- **Fields:** `gameday` (YYYY-MM-DD) + `gametime` (HH:MM). **`gametime` is US Eastern wall-clock time, and that includes international games.** Convert with `ZoneInfo("America/New_York")`, which handles DST.
- **Check against ESPN** `site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard?dates=YYYYMMDD` → `events[].date` (`YYYY-MM-DDTHH:MMZ`, UTC): 2,185 completed games from 2019–2026, all matched, **2,174 identical**.
- The 11 differences are small kickoff shifts, except one delay:
  - 2024-10-06 DAL@PIT: nflverse 00:20Z, ESPN 01:45Z. ESPN's summary says kickoff was "delayed nearly 90 minutes due to severe weather".
  - So ESPN's `date` on a completed game can be the **actual** start.
- **International 9:30 AM ET games:** 2024-10-06 NYJ@MIN at Tottenham: nflverse 09:30 → 13:30Z = ESPN 13:30Z. 2024-11-10 NYG@CAR at Allianz Arena (Munich): 09:30 → 14:30Z (EST) = ESPN 14:30Z.
- **2025 data quirk:** the six 2025 games at 09:30 list US stadiums in nflverse (for example 2025-09-28 MIN@PIT shows "Acrisure Stadium"). ESPN shows that game at Croke Park, Dublin, 13:30Z. The ET conversion still matches ESPN, but don't use the nflverse `stadium` field to decide whether a 2025 game was international.
- **DST:** 13:00 ET → 17:00Z before the November change and 18:00Z after it (checked 2023, 2024 and 2025 week 9).
- **Rule:** use nflverse `gameday` + `gametime` as the **scheduled** kickoff. `backtest_nfl.py::parse_nflverse_kickoff_utc` already does this. If you cross-check with ESPN, treat a later ESPN time as a delay and keep the scheduled time as the prediction anchor.

### 2.2 NBA
- The team game logs have **no start time**. Use `espn_nba_schedules/nba_schedule_{YYYY}.csv`:
  - `date` and `start_date` are UTC `...Z`, and the two are identical.
  - `game_date_time` is ET with an offset, e.g. `2025-12-25T12:00:00.000000-0500`.
  - `game_date` is the ET date.
  - `date` equals `game_date_time` as an instant in 100% of rows, and `game_date` equals the ET date in 100% of rows (2024-25, 2025-26, 2026-27).
  - `id` is the ESPN event id. `time_valid` is present.
- **Afternoon games:**
  - 2025-12-25 CLE@NY 17:00Z (12:00 EST) and SAS@OKC 19:30Z (14:30 EST).
  - 2026-01-19 MIL@ATL 18:00Z (13:00 EST).
  - 2026-12-25 SAS@NY 17:00Z and MIA@BOS 19:30Z, both scheduled.
  - Regular-season games tipping before 17:00 ET: 75 in 2024-25, 76 in 2025-26, 91 in 2026-27 (including future games).
- **Actual vs scheduled tip:** I compared Action Network `start_time` (UTC) with the ESPN schedule `date` for 4,150 matched games. 4,131 are identical. In the 19 mismatches ESPN is **12–50 minutes later**. Example: SAS@MEM on 2025-02-03, AN 01:00Z vs ESPN 01:50Z. The ESPN summary says the game was "delayed 45 minutes", and the first play's `wallclock` is 01:50:06Z. **So the ESPN schedule `date` for completed games can be the actual tip.**
- **Rule:** scheduled tip = AN `start_time` when present. Otherwise use ESPN `date`, and flag it when AN disagrees. Build horizons T-24h, T-6h, T-1h and T-15m from the scheduled tip. Replace the fixed 22:00 UTC daily injury cutoff with each game's own tip minus the horizon.
- Join ESPN to the NBA game logs on (ET `game_date`, home abbr, away abbr). Watch ESPN abbreviations NY, SA, GS, NO and UTAH.

### 2.3 NHL
- **NHL API** `https://api-web.nhle.com/v1/schedule/{YYYY-MM-DD}` → `gameWeek[].date` + `gameWeek[].games[]`:
  - `startTimeUTC` (e.g. `2026-01-01T18:00:00Z`), `venueUTCOffset` (e.g. `-05:00`), `venueTimezone`, `easternUTCOffset`, `gameType`, `gameState`, `neutralSite`.
  - `gameWeek[].date` is the ET date.
- **sportsdataverse `nhl_schedule_{YYYY}.csv` `game_time` equals `startTimeUTC` in 7,593 of 7,593 matched games.**
- **Trap:** in the sportsdataverse file, regular-season `game_date` is the **ET** date (100%), but playoff `game_date` is the **UTC** date (100%). Example: 2021030416 has `game_date` 2022-06-27 and `game_time` 2022-06-27T00:00:00Z, while the API date is 2022-06-26. Always derive the ET date from `game_time`.
- **Afternoon and overseas games:**
  - COL@NYI 2026-12-07 18:00Z = 13:00 EST.
  - BOS@NJD 2026-12-19 17:00Z = 12:00 EST.
  - Berlin neutral-site games: CHI@OTT 2026-12-18 18:00Z (`venueTimezone` Europe/Berlin +01:00), and OTT@CHI 2026-12-20 13:00Z = 08:00 EST.
  - `venueUTCOffset` is the offset in effect on game day. On 2026-03-08 (DST start), COL shows -06:00 while ET shows -04:00.
- Whether `startTimeUTC` on completed games is scheduled or actual puck drop was **UNVERIFIED**.

### 2.4 MLB
- **statsapi schedule fields:** `gamePk`, `gameDate` (UTC ISO, e.g. `2026-06-24T17:10:00Z`), `officialDate`, `doubleHeader` (`N` / `S` split / `Y` traditional), `gameNumber` (1/2), `status.startTimeTBD`, `rescheduledFrom`, `rescheduledFromDate`, `rescheduleDate`.
- **Doubleheaders, regular season, scored games:**

| Season | Split (S) games | Traditional (Y) games | Same-day DH pairs (S / Y) |
|---|---:|---:|---|
| 2021 | 57 | 62 | 27 / 31 |
| 2022 | 91 | 48 | 45 / 23 |
| 2023 | 44 | 26 | 22 / 13 |
| 2024 | 29 | 30 | 14 / 15 |
| 2025 | 46 | 12 | 22 / 6 |
| 2026 | 42 | 8 | 21 / 4 |

- **Split DH (S):** each game has its own real `gameDate`. CHC@NYM 2026-06-24: `gamePk` 823613 G1 17:10Z and 823611 G2 23:10Z. The first play started 17:10:38Z and 23:10:14Z.
- **Traditional DH (Y): game 2's `gameDate` is a placeholder** equal to game 1's time plus 5 minutes, and `status.startTimeTBD == true`. This held for **every** Y game 2 from 2021 to 2026 (31, 24, 13, 15, 6, 4).
  - BAL@NYY 2026-09-25: G1 `gamePk` 823491 at 20:05Z (first pitch 20:08:40Z). G2 `gamePk` 823489 has `gameDate` 20:10Z with TBD true, but the **actual first pitch was 23:31:25Z**.
  - CHC@CLE 2026-04-05: G2 824460 has placeholder 17:15Z, actual first pitch 20:35:30Z.
- **ESPN and Action Network list the traditional DH game 2 separately, with a realistic time:**
  - BAL@NYY G2: ESPN event 401817073 at 2026-09-25T23:30Z, AN id 302507 at 23:30Z. G1 is ESPN 401817088 / AN 296201 at 20:05Z.
  - CHC@CLE G2: ESPN 401867431 and AN 288013, both at 20:30Z.
  - ESPN `notes[].headline` reads "Doubleheader - Game 2".
  - Each game has its own odds, e.g. AN consensus ML differs between G1 and G2.
- **Join rule:** never join odds on `(date, home, away)`. That collides on doubleheaders. Primary key is `gamePk`. Match ESPN/AN events by (ET date, away, home) plus the **nearest start time**, using ESPN/AN start times rather than the statsapi placeholder for Y game 2. If two candidates are equally close, leave the game unmatched and flag it.
- Also, the schedule date block can differ from `officialDate`: `gamePk` 824912 is under block 2026-06-17 with `officialDate` 2026-06-16. Use `officialDate` or the ET date of `gameDate`.
- The sportsdataverse mirror `mlb_schedules/mlb_schedule_2026.csv.gz` carries the same placeholder `game_datetime` and the postponed duplicate rows.

### 2.5 Historical features that cannot be reconstructed with verified pre-game timestamps

| Sport | Feature | Problem | Leakage-safe rule |
|---|---|---|---|
| All | Odds at T-24h / T-6h / T-1h / T-15m | No free timestamped odds history. Only open and close/last | Use `open` as the market at prediction time, labeled `open_proxy`. Use close only as a benchmark or CLV reference. Never treat close as the price available at T-1h. Log our own timestamped snapshots from now on |
| All | Closing line timestamp | Close/proxy has no capture time | `as_of_verified=False`. Benchmark only |
| NFL | Injury reports 2025 and 2026 | `date_modified` **is absent** from `injuries_2025.csv` and `injuries_2026.csv`. It exists for 2023–2024 (UTC `Z`) | Weekly report, labeled `as_of_verified=False`. For 2023–24, filter `date_modified < t_pred`. One 2024 row was modified after kickoff (2024_01_BAL_KC, Kyle Van Noy, 2.9h after) |
| NFL | Depth charts | 2024 file is weekly with no timestamp. 2025+ files have `dt` snapshots (2025: 221 snapshots; 2026: 365, latest 2026-12-25T07:01:16Z) | 2025+: use the last `dt < t_pred`. 2024 and earlier: `as_of_verified=False` or exclude |
| NFL | Snap counts | Post-game | Only from games finished before t_pred |
| NFL | Weather | `games.csv` `temp`/`wind` are observed game-time values. No archived forecasts | Exclude observed weather (current default). Dome flag is OK. Label any observed-weather run as a sensitivity test |
| NFL | ESPN completed-game `date` | Can be the delayed actual kickoff | Anchor on the nflverse scheduled kickoff |
| NBA | Injury reports | Historical report timestamps are not archived in the feeds used. The runner used a fixed 22:00 UTC cutoff | Per-game scheduled tip minus horizon. Historical injury status = `unreconstructed` unless a timestamped archive is verified. Evaluate a reduced-feature model separately |
| NBA | ESPN schedule `date` | Can be the actual (delayed) tip | Prefer AN `start_time` as scheduled |
| NBA | Lineups / who played | Game rosters and lineups show who actually played | Only for reconstructing past games' results. Never as a pre-game feature for the same game |
| NHL | Confirmed starting goalies | DailyFaceoff pages are dated, but historical confirmation timestamps were **UNVERIFIED**. Boxscore `starter` is known after the game | Actual starter = `unreconstructed` for pre-game use unless a timestamped source is verified. Use a projected or prior-start proxy, labeled |
| NHL | MoneyPuck game xG | Post-game | Only from prior completed games |
| MLB | Probable pitchers | statsapi `hydrate=probablePitcher` returns the probable, but not when it was announced or changed | `as_of_verified=False`. Scratches after announcement can't be detected |
| MLB | Official lineups | Lineup posting time relative to first pitch is not stored | Don't use same-game lineups as pre-game features unless posting time is verified |
| MLB | Traditional DH game 2 start | statsapi `gameDate` is a placeholder (TBD) | Use the ESPN/AN listed start. Otherwise anchor horizons on game 1's scheduled start and flag `start_time_verified=False`. Never use the actual first pitch, which is post-hoc |
| MLB | Weather | statsapi `weather` is game-time observed | Same as NFL: exclude, or label as observed |

**Regression tests to add (Priority 4):**
- Afternoon games: NFL 9:30 ET international, NBA Christmas noon, NHL 12:00–13:00 ET and Berlin 08:00 ET.
- DST transitions in November and March.
- Same-day games and doubleheaders, including traditional DH game 2.
- Delayed starts: NFL DAL@PIT 2024-10-06, NBA SAS@MEM 2025-02-03.
- NHL playoff `game_date` being the UTC date.
- Training games must have finished before t_pred, including the first game of a doubleheader before game 2.

---

## 3. Implementation checklist for Wave 2
1. Build one game table per sport keyed by source game id (`game_id` / `gamePk` / ESPN id), with `scheduled_start_utc`, `start_time_source` and `start_time_verified`.
2. Assign splits by scheduled start, using the windows in §1.3. Assert there is no overlap with the consumed windows in §0.
3. Store `split` and `consumed_dev_val` flags. Freeze parameters, record the freeze timestamp, then score (d) once.
4. Carry `odds_source`, `is_closing_proxy` and `as_of_verified` on every feature and odds row. Report reduced-feature results separately wherever inputs are unreconstructed.
