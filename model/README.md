# Sports projections & line-discrepancy model (NFL, NBA, NHL, MLB)

Phase 1 scaffold: live data feeds, market math, storage, and CLI. Projection engines are
placeholders until the sport rating models are built (see `quant_spec.md` / `research-brief.md`).

## Layout
- `config.py` — sport settings and alert thresholds; stadium coordinates and roof type for 32 NFL + 30 MLB home venues
- `data/` — `http.py` (retries/cache), `espn.py` (schedules, DraftKings odds with open/current, injuries, team stats), `nhl.py`, `mlb.py`, `weather.py` (Open-Meteo), `advanced.py` (nflverse EPA, MoneyPuck xG, pbpstats NBA), `types.py`
- `models/` — `base.py` engine/adjustment interfaces, `adjustments.py` (injury/weather/trend placeholders), `registry.py`
- `markets/` — `odds.py` (conversions, multiplicative/additive/power/Shin devig), `discrepancy.py`, `kelly.py`
- `storage/` — SQLite schema + helpers (games, line snapshots, projections, discrepancies, context, closing lines, CLV)
- `run.py` — CLI: `slate`, `audit`, `closing`, `clv`
- `tests/test_markets.py` — sanity checks
- `audit/` — feed probe scripts and results

## Usage
    python run.py audit
    python run.py slate --date 2026-12-25 --days 3
    python -m tests.test_markets

## Multi-book odds (Phase 3)
Provider priority (`data/odds_sources.py`):
1. The Odds API (`data/odds_api.py`) when `ODDS_API_KEY` is set: DraftKings, FanDuel, BetMGM, Caesars, BetOnline, Pinnacle.
   Uses `bookmakers=` (6 books = 1 region) so h2h+spreads+totals costs 3 credits per sport call instead of 6 for `regions=us,eu`.
   10-minute cache (`--fresh` bypasses); `x-requests-remaining/used/last` logged to the `odds_api_usage` table.
2. Action Network public scoreboard JSON (`data/multibook_free.py`), no key: DraftKings, FanDuel, BetMGM, Caesars (no Pinnacle/BetOnline).
3. ESPN DraftKings fallback.

Consensus & shopping (`markets/consensus.py`, `markets/discrepancy.py`): stale/bad quotes are screened per market,
each book's devigged spread/total is inverted to a fair line, books are averaged with sharpness weights
(Pinnacle 3.0, BetOnline 2.0, DK/FD 1.5, BetMGM/Caesars 1.0), and each side is shopped across retail books
for the best line + price. Low-consensus demotion is lifted when >= 3 books or Pinnacle is present.

    python3 run.py scan --sports nfl,nba,nhl --min-tier watch --dedupe
    python3 run.py scan --odds-provider espn     # force single-book DraftKings
    python3 -m tests.test_multibook

