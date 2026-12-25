# Sports Projection & Line-Discrepancy Research Brief
*Compiled by The Researcher (verified Dec 2026)*

## 1. Sport-by-Sport Sharp Projection Blueprints

### Universal Architecture (All 4 Sports)
- **Market-Prior Blending (crucial):** Pure stat models lag sharp markets early in seasons and on roster turnover. Blend preseason/market priors (regressed closing lines or win-total priors) with live performance ratings using exponential decay (recency weighting) and ridge regression for strength-of-schedule (SoS).
- **Avoid double-counting:** Never stack raw trends (e.g., "ATS on road") on top of ratings that already capture home/road splits or opponent quality. Only add *orthogonal* situational factors (rest, travel, weather, confirmed lineup/injury delta vs. what is already baked into the team rating).
- **Spreads/Totals → Moneylines:** Project mean margin and mean total (or Poisson/NB goal/run rates for NHL/MLB), then convert to win probabilities and compare against devigged market lines (accounting for key numbers in NFL: 3, 7, 6, 10, 4).

### NFL (Spreads, Totals, MLs)
- **Core Power Rating:** Schedule-adjusted **EPA/play** split into Passing Offense/Defense (dropbacks incl. sacks/scrambles) and Rushing Offense/Defense, weighted ~65–70% Pass / 30–35% Rush (pass EPA is far more predictive and stable than rush EPA), blended with **Success Rate** (lower variance than raw EPA) and an **Elo/prior** anchor. Cap garbage-time plays (e.g., WP < 5% or > 95%) and downweight fumble recoveries/turnovers (high luck).
- **Totals:** Model expected plays (pace/neutral pass rate) × expected points/play, plus red-zone TD% regression toward league mean.
- **QB & Injury Adjustments:** Team ratings bake in whoever played. Calculate **QB delta** = `(starter_shrunk_EPA/dropback - team_rated_QB_mix) × expected_dropbacks`. Elite-to-backup QB drop = ~4.5–7.5 pts; average-to-backup = ~2.5–4.5 pts. Non-QB skill/OL/CB1/EDGE starters = ~0.3–1.2 pts each (stacking injuries on one unit—e.g., 2+ OL or 2+ CBs—is non-linear).
- **Situational / HFA:** Modern NFL HFA is ~1.5–1.8 pts (0 neutral; slightly higher at Denver altitude/Arrowhead/Seattle). Rest edge: off-bye (+1.0–1.5 pts), Thursday short-week road team (-0.5 to -1.0 pts), 3rd straight road game / cross-country 1pm ET body-clock spot.
- **Weather (Outdoor only — hits Totals hardest, favors run-heavy teams on Spread):**
  - Sustained wind **>15 mph** (especially crosswind): -2.5 to -4.5 pts on total; **>20 mph**: -5 to -7+ pts (hurts passing efficiency & FG range).
  - Heavy rain/snow: -2.0 to -4.0 pts on total; extreme cold (<20°F): -1.0 to -2.0 pts. Indoor/retractable domes = 0.

### NBA (Spreads, Totals, MLs)
- **Core Power Rating:** **Bottom-up player-weighted ratings** beat pure team ratings because of constant load management/injuries. Combine team **Adjusted Net Rating** (ORtg - DRtg per 100 poss, garbage-time filtered, SoS-adjusted) with player impact metrics (**EPM**, **DARKO**, or **LEBRON/BPM** proxy) weighted by projected minutes (`Σ (player_impact × min_share)`).
- **Totals:** Project game pace (`(TeamA_Pace + TeamB_Pace)/2` regressed to league mean, adjusted for opponent pace-forcing) × combined expected ORtg/100 poss.
- **Injury Adjustments:** Absent player impact = `(absent_player_impact - replacement_player_impact) × redistributed_minutes`. Superstar out = 3.5–6.5 pts; key starter = 1.5–3.0 pts. For Questionable tags, either hold alert until official hourly injury report confirms or weight by historical play probability (with lower confidence flag).
- **Situational / Rest / Altitude:** HFA ≈ ~2.0–2.5 pts (Denver/Utah altitude ≈ +3.0–3.5 pts). **Rest penalties are huge and reliable:** road back-to-back (B2B) ≈ -1.5 to -2.2 pts (worse on 3-in-4 nights or 4-in-5); home B2B ≈ -0.8 to -1.3 pts; rest advantage (3+ days vs B2B) also slightly depresses totals due to tired legs on jump shots.

### NHL (Moneylines, Puck Lines -1.5/+1.5, Totals)
- **Core Power Rating:** **5v5 Expected Goals share (xGF% / xGF60 & xGA60)** adjusted for score effects and venue (shot-tracking bias varies by arena), plus **Special Teams** (PP/PK xG rates + penalty differential) and **Finishing talent** (heavily regressed shooting % above expected).
- **Goalies (Biggest Single Swing — Do NOT bet/alert without goalie status):** Use multi-season regressed **GSAx/60** (Goals Saved Above Expected per 60) rather than raw SV%. Starter vs. backup swing is commonly **0.35–0.70 goals** (~4–8% win prob, moving MLs by 20–40 cents). Always tag alerts with `goalie_status: confirmed | expected | unconfirmed`.
- **Totals & Puck Line:** Model home/away expected goals (λ_H, λ_A) via Poisson / Dixon-Coles (or Negative Binomial) + empty-net goal adjustment (~0.18–0.25 goals added when 1-goal game late, which disproportionately affects -1.5 puck lines and 5.5/6.5 totals).
- **Situational:** HFA ≈ ~0.18–0.25 goals (~53–54% baseline, includes last-change matchup edge). Road B2B with travel (especially backup goalie + tired skaters) ≈ -0.20 to -0.35 goals.

### MLB (Moneylines, Run Lines -1.5/+1.5, Totals)
- **Core Power Rating (3-Component Decomposition):**
  1. **Starting Pitcher (~35–45% of game weight):** Regressed **FIP / xFIP / SIERA** + Statcast **Stuff+/K-BB%** (ignore raw ERA), weighted by projected innings (pitch count/recent workload). Include **platoon splits** (LHP/RHP vs. opponent's projected 9-man lineup).
  2. **Lineup Offense (~35–40%):** Projected daily batting order's **wRC+ / wOBA / xwOBA** vs. starter's handedness (regressed to career/projection priors).
  3. **Bullpen (~15–25%):** Reliever xFIP/K-BB% weighted by **availability/fatigue** (pitches thrown in last 1–3 days; taxed high-leverage arms materially shift late-inning win prob and totals).
- **Park Factors & Weather (Massive on Totals):**
  - Apply 3-year **Statcast Park Factors** (Coors Field ~1.15–1.20x runs; T-Mobile/Oracle ~0.88–0.92x).
  - **Temperature:** Every +10°F ≈ +0.25 to +0.35 runs (air density/ball carry).
  - **Wind (Speed + Direction relative to stadium CF azimuth):** Wrigley/Fenway/Oracle are huge movers—15 mph blowing straight out can add +1.5 to +2.5 runs; 15 mph blowing in can cut -1.5 to -2.0 runs. Humidity & barometric pressure are secondary modifiers.
- **Situational:** HFA is small (~0.15–0.20 runs, ~53.5% win rate). Umpire strike-zone run factor (optional v2 enhancer, worth ±0.3–0.6 runs on totals).

---

## 2. Recommended Live API & Data Feed Stack (Free / Low-Cost)

### A. Sportsbook Odds (Spreads, Totals, Moneylines)
| Provider | Free Tier | Best Paid Tier | Auth & Notes |
|---|---|---|---|
| **The Odds API** (`api.the-odds-api.com`) | **500 credits/mo** (no card) | **$30/mo = 20,000 credits**; $59/mo = 100K | **API key.** `1 credit = 1 market × 1 region` (`/sports` & `/events` free). Pulling `h2h,spreads,totals` in `us` = 3 credits/call (~166 calls/mo free; 6,666 calls/mo on $30 plan). Add `eu` region for **Pinnacle** (sharp benchmark). Historical odds = 10 credits/market/region (paid only). **Best primary choice.** |
| **OddsPapi** | **250 req/mo** | Paid tiers | **API key.** 1 req = full fixture board; includes sharp books (Pinnacle) on free tier. Great secondary/sharp reference. |
| **dino.markets** | **2,500 credits/mo** | **$29/mo = 50K credits** | **API key.** Good budget alternative if polling many markets simultaneously. |
| **SportsGameOdds** | **2,500 objects/mo** (9 books, 8 leagues) | $99/mo (annual) / $149/mo | **API key.** Free tier works for prototyping. |

*Cost-control tip:* Only poll odds for sports currently in-season, poll at 10–15 min intervals early in the day, and tighten to 2–5 min only within 90 min of game start (when lineups/injuries lock).

### B. Schedules, Stats, Lineups & Injuries (Sport-by-Sport)
- **Cross-Sport Baseline (Free, No Key — Unofficial):**
  - **ESPN Site/Core/Web APIs:**
    - Scoreboards/Schedules: `https://site.api.espn.com/apis/site/v2/sports/{sport}/{league}/scoreboard`
    - League-wide Injuries (NFL/NBA/NHL/MLB): `https://site.api.espn.com/apis/site/v2/sports/{sport}/{league}/injuries`
    - Player stats/splits: `https://site.web.api.espn.com/apis/common/v3/sports/{sport}/{league}/athletes/{id}/stats`
    - *Caveat:* Unofficial, no published SLA/rate limit (throttle politely, cache aggressively).
  - **Statyx (`api.statyx.io/v1/...`):** Free tier (API key, no card) gives clean OpenAPI endpoints for MLB probable pitchers/lineups/injuries, NFL depth charts, NBA/NHL schedules & standings.
  - **BALLDONTLIE (`api.balldontlie.io`):** API key. Free tier is too limited for production (5 req/min, 1 sport, teams/players/games only). Paid is **$9.99/mo per sport** (60 req/min, adds player stats + injuries) or $39.99/mo per sport (advanced stats). Skip unless you want a unified paid SLA.
- **NFL:**
  - **`nflreadpy` (Python) / `nflverse/nflverse-data` GitHub releases:** Free, no key, updated daily in Parquet/CSV. **Note:** `nfl_data_py` is officially deprecated—use `nflreadpy`. Provides full play-by-play with precomputed **EPA, WPA, CPOE**, schedules, depth charts, rosters, and `injuries_2026.parquet`.
- **NBA:**
  - **Stats/Box Scores/Lineups:** `nba_api` (Python wrapper for `stats.nba.com`) — free, no key, rich advanced team/player ratings & pace. *Caveat:* `stats.nba.com` aggressively rate-limits/blocks datacenter IPs; use custom headers, 1–2s delays, and local caching.
  - **Official Injury Reports:** NBA publishes official hourly game-day PDFs at `https://ak-static.cms.nba.com/referee/injury/Injury-Report_YYYY-MM-DD_HH_MM{AM|PM}.pdf` (free, no key — parse with `pdfplumber`/`pypdf` or use ESPN `/injuries` as JSON fallback).
- **NHL:**
  - **Schedules/Rosters/PBP/Box Scores:** Official NHL Web API (`https://api-web.nhle.com/v1/schedule/{date}`, `/v1/gamecenter/{id}/play-by-play`) — free, no key, fast JSON.
  - **xG & GSAx:** **MoneyPuck** free CSV downloads (`moneypuck.com/data.htm`) or GitHub `nightlydata-official/nhl-analytics-open-data` (CC BY 4.0, updated weekly with xG and goalie GSAx).
  - **Confirmed Starting Goalies:** No free official NHL pre-game starter endpoint. Best options: **PuckAPI** (`POST https://mcp.puckapi.com/v1/get_starting_goalies` — 500 free credits/mo, 5 credits/call = 100 daily pulls/mo, returns `confirmed | expected | likely`), or scrape **Daily Faceoff** / **PuckPedia** starting goalies page.
- **MLB:**
  - **Official MLB Stats API (`https://statsapi.mlb.com/api/v1`):** Free, no key. `/schedule?sportId=1&date=YYYY-MM-DD&hydrate=probablePitcher,lineups,weather,venue` gives schedules, **probable starting pitchers**, confirmed lineups, rosters, and box scores in one call. Live feed is on `/api/v1.1/game/{gamePk}/feed/live`.
  - **Advanced Stats (FIP/xFIP/wRC+/Statcast/Park Factors):** **`pybaseball`** (Python, free, no key) pulls FanGraphs, Baseball Savant (Statcast), and Baseball Reference—cache daily snapshots.

### C. Stadium Weather (NFL & MLB)
- **Open-Meteo (`https://api.open-meteo.com/v1/forecast` + `archive-api.open-meteo.com/v1/archive`):**
  - **Free, no API key** for non-commercial/personal use. **Rate limits:** 10,000 calls/day (600/min, 5,000/hr).
  - Returns hourly temp, wind speed, **wind direction (degrees)**, precipitation, humidity, pressure at exact stadium lat/lon — plus ERA5 historical weather back to 1940 for backtesting. (Commercial plan is $29/mo for 1M calls/mo.)
- **NWS (`https://api.weather.gov`):**
  - **Free, no key** (pass a descriptive `User-Agent` header), public domain (commercial OK), US-only, 2.5km grid out to 7 days. Great backup for US stadiums (Toronto Blue Jays = Rogers Centre retractable dome).
- *Implementation note:* Store a static `stadiums.json` lookup table with `(lat, lon, roof_type: open|retractable|dome, altitude_ft, cf_azimuth_deg)` so wind direction can be decomposed into out-to-CF vs. in-from-CF / crosswind vectors.

---

## 3. Recommended MVP Stack Summary (Zero/Minimal Cost)
- **Odds:** The Odds API (Free 500 credits/mo for dev → **$30/mo** 20K plan for live multi-sport polling + Pinnacle `eu` benchmark).
- **Weather:** Open-Meteo (free, no key) + static `stadiums.json`.
- **NFL:** `nflreadpy` (`nflverse` parquet) + ESPN `/injuries`.
- **NBA:** `nba_api` (cached) + official NBA hourly injury PDF + ESPN `/injuries`.
- **NHL:** `api-web.nhle.com` + MoneyPuck CSVs + PuckAPI (or Daily Faceoff) for confirmed goalies.
- **MLB:** `statsapi.mlb.com` (schedules + probable pitchers + lineups) + `pybaseball` (FanGraphs/Statcast).
