# V2.4 Spec: Automated Grading, Self-Evaluation & Mobile Dashboard

Prepared by The Researcher for Chief of Staff (ask-vmbfax), Fri Dec 25, 2026 (ET). Read-only inspection of
V2_DIRECTIVE.md §16 (L516), §17 (L549), §18 (L569), §20 V2.4 (L692), storage/schema.sql, storage/db.py,
run.py, markets/discrepancy.py, markets/kelly.py, models/distributions.py, backtest/metrics.py,
quant_defaults.json, and the live DB (opened read-only). No .py/.sql file was modified.

Endpoint checks run from the box today (all HTTP 200, no key): ESPN site scoreboard for all 4 sports on
past dates, ESPN summary, NHL API /v1/score/{date} and /v1/schedule/{date}, MLB StatsAPI
/api/v1/schedule?sportId=1&hydrate=linescore. Details in §1.2.

---

## 0. Schema Alignment & Minimal V2.4 Additions

### 0.1 Existing objects to reuse (exact names)

| Object | Columns that matter for V2.4 | Notes |
|---|---|---|
| games | sport, event_id, start_utc, home_abbr, away_abbr, home_name, away_name, venue, neutral_site, status, home_score, away_score, updated_at | PK (sport, event_id). event_id is the **ESPN** id. status holds ESPN type names (STATUS_SCHEDULED today). home_score/away_score are 0 pregame, so never grade from these alone. |
| market_snapshots | id, captured_at, sport, event_id, book, spread_home, spread_home_price, spread_away_price, total, over_price, under_price, ml_home, ml_away, open_*, is_closing, source_timestamp, retrieval_timestamp, timestamp_source | Book keys are not normalized in old rows: both 'DraftKings' and 'draftkings' exist. Always pass through data.books.canonical_book() before matching. |
| closing_lines | sport, event_id, book, captured_at, spread_home, spread_home_price, spread_away_price, total, over_price, under_price, ml_home, ml_away | Written by db.update_closing_lines() (latest snapshot with captured_at <= start_utc per book). 0 rows today. |
| prediction_snapshots | id, snapshot_id, captured_at, sport, event_id, model_version, game_json, lines_json, context_json, projection_json, alerts_json, data_quality_json | The immutable record of each prediction (directive §17). **Never UPDATE these rows.** |
| projections | created_at, sport, event_id, model_version, proj_margin_home, proj_total, home_win_prob, adjustments_json, notes_json, data_quality_json | Fallback only. |
| discrepancies | detected_at, sport, event_id, book, market, side, model_value, market_value, edge, price, model_prob, market_prob, ev, stake_fraction, reason, notified | reason is prefixed "[tier] ". |
| alerts_sent | sport, event_id, market, side, tier, market_value, prob_edge, ev, sent_at | Dedupe ledger. |
| context_snapshots | captured_at, sport, event_id, injuries_json, weather_json, extra_json, data_quality_json | |
| schema_migrations | version, applied_at, description | db.SCHEMA_VERSION = 2 now. |

JSON payload shapes (verified from stored rows):
- game_json: sport, event_id, start_utc, home{team_id, abbr, name, record, score}, away{...}, status, venue_name, venue_indoor, neutral_site, week, lines[], espn_weather.
- lines_json[]: book, spread_home, spread_home_price, spread_away_price, total, over_price, under_price, ml_home, ml_away, open_*, source, last_update, captured_utc, timestamp_source.
- projection_json: sport, event_id, model_name, proj_margin_home (home minus away), proj_total, home_win_prob, proj_home_score, proj_away_score, sigma_margin_mult, sigma_total_mult, confidence, adjustments{}, notes[], data_quality{}, generated_utc. **No uncertainty-interval or scenario fields exist yet** (V2.3 pending).
- alerts_json[] (Discrepancy.to_dict): sport, event_id, game, book, market (spread|total|moneyline), side (team abbr, or over/under), model_value, market_value, edge, price, model_prob, market_prob, ev, stake_fraction, reason, tier, raw_model_prob, p_push, prob_edge, method_sensitive, low_consensus_quality, nfl_key_cross, quarantine_reason, best_line, runners_up, n_books, consensus_books, dropped_books, consensus_fair_value, all_quotes[{book, line, price, ev}].
- data_quality_json: completeness, confidence_multiplier, degraded, fallbacks[], missing_fields[], stale_feeds[], provenance[].
- context_json: captured_utc, injuries{abbr: [...]}, weather, extra (MLB: home_pitcher_name, away_pitcher_name, mlb_game_pk, ...).

Conventions to keep:
- Sport codes: nfl, nba, nhl, mlb. CLI uses --sports (comma list), not --sport. Entry is python3 run.py <cmd>.
- Tiers: watch, actionable, strong, suspect. TIER_ORDER = ("none", "watch", "actionable", "strong"); suspect is quarantined (EV > 12% spread/total, > 15% ML) and gets stake 0.
- Markets: spread (puck line / run line), total, moneyline. Spread sign: spread_home, and home covers when margin_home + spread_home > 0 (distributions.settle_spread).
- Kelly: quarter-Kelly, caps 1% per bet, 1.5% per game, 5% per slate (quant_defaults.kelly). stake_fraction is a bankroll fraction.
- Model versions seen: nfl_epa_v1, nfl_epa_v2, nba_netrtg_v1, nba_netrtg_v2, nhl_xg_gsax_v1, mlb_3comp_v2.

### 0.2 Proposed V2.4 additions (migration version 3, idempotent, same pattern as db.migrate_schema)

~~~sql
-- schema_migrations version 3: 'V2.4 grading, evaluation, drift, champion/challenger'
CREATE TABLE IF NOT EXISTS game_results (
  sport TEXT NOT NULL, event_id TEXT NOT NULL,
  source TEXT NOT NULL,                 -- espn_scoreboard | espn_summary | nhl_api | mlb_statsapi
  source_game_id TEXT,                  -- NHL game id / MLB gamePk when cross-checked
  status_name TEXT,                     -- ESPN type.name or statsapi detailedState
  status_detail TEXT,                   -- e.g. 'Final/OT', 'Final/SO', 'Final/10', 'Postponed'
  result_state TEXT NOT NULL,           -- final | pending | postponed | canceled | suspended | void
  home_score INTEGER, away_score INTEGER,
  end_type TEXT,                        -- REG | OT | SO | EXTRA_INNINGS
  periods INTEGER,                      -- ESPN status.period or statsapi linescore.currentInning
  home_reg_score INTEGER, away_reg_score INTEGER,  -- NHL regulation only (optional)
  start_utc TEXT,
  fetched_at TEXT NOT NULL,
  PRIMARY KEY (sport, event_id)
);

CREATE TABLE IF NOT EXISTS graded_predictions (      -- one row per graded snapshot x market (model accuracy)
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  snapshot_id TEXT NOT NULL, sport TEXT NOT NULL, event_id TEXT NOT NULL, model_version TEXT NOT NULL,
  market TEXT NOT NULL,                 -- moneyline | spread | total
  side TEXT NOT NULL,                   -- home abbr | over (reference side)
  line REAL,                            -- consensus line at snapshot (NULL for moneyline)
  p_model REAL NOT NULL,                -- conditional prob of reference side (push excluded)
  p_market_close REAL,                  -- devigged closing consensus prob of reference side
  outcome INTEGER,                      -- 1 ref side won, 0 lost, NULL push/void
  result TEXT NOT NULL,                 -- win | loss | push | void
  graded_at TEXT NOT NULL,
  UNIQUE (snapshot_id, market, side)
);

CREATE TABLE IF NOT EXISTS graded_bets (             -- one row per alert in the graded snapshot (paper track)
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  snapshot_id TEXT NOT NULL, sport TEXT NOT NULL, event_id TEXT NOT NULL, model_version TEXT NOT NULL,
  book TEXT NOT NULL, market TEXT NOT NULL, side TEXT NOT NULL, tier TEXT NOT NULL,
  line REAL, price INTEGER, model_prob REAL, market_prob REAL, ev REAL, stake_fraction REAL,
  result TEXT NOT NULL,                 -- win | loss | push | void
  pnl_flat_units REAL,                  -- 1u flat
  pnl_kelly_units REAL,                 -- stake_fraction*100 units risked (1u = 1% bankroll)
  close_book TEXT, close_line REAL, close_price INTEGER, close_captured_at TEXT,
  clv_source TEXT,                      -- snapshot_close_t15 | snapshot_close_early | closing_lines | espn_core_close_proxy | missing
  clv_points REAL, clv_cents REAL, clv_prob REAL, clv_ev REAL,
  graded_at TEXT NOT NULL,
  UNIQUE (snapshot_id, book, market, side)
);

CREATE TABLE IF NOT EXISTS evaluation_runs (
  run_id TEXT PRIMARY KEY, started_at TEXT NOT NULL, finished_at TEXT,
  sports TEXT NOT NULL, date_from TEXT, date_to TEXT,
  n_final INTEGER, n_graded INTEGER, n_pending INTEGER, n_void INTEGER,
  summary_json TEXT                     -- rolling metrics by window/sport/market/tier
);

CREATE TABLE IF NOT EXISTS drift_alerts (
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, detected_at TEXT NOT NULL,
  sport TEXT NOT NULL, model_version TEXT NOT NULL, market TEXT,   -- NULL = all markets
  window TEXT NOT NULL,                 -- 30d | season
  rule TEXT NOT NULL,                   -- clv_negative | brier_vs_market | ece_high | slope_low | ll_degraded
  value REAL, threshold REAL, n INTEGER,
  severity TEXT NOT NULL,               -- WARN | CRITICAL
  action TEXT NOT NULL,                 -- monitor | flag_recalibration | downgrade_tier | shadow_only
  resolved_at TEXT
);

CREATE TABLE IF NOT EXISTS model_registry (
  sport TEXT NOT NULL, model_version TEXT NOT NULL,
  role TEXT NOT NULL,                   -- champion | challenger | retired | rollback
  registered_at TEXT NOT NULL, promoted_at TEXT, retired_at TEXT,
  params_version TEXT, criteria_json TEXT, notes TEXT,
  PRIMARY KEY (sport, model_version)
);
CREATE INDEX IF NOT EXISTS idx_graded_bets_sport ON graded_bets(sport, graded_at);
CREATE INDEX IF NOT EXISTS idx_graded_pred_sport ON graded_predictions(sport, model_version, market);
~~~

Seed model_registry with the current engine per sport from models/registry.py as role='champion' on first run.
Optional: no ALTER on existing tables is required.

---

## 1. Automated Game Grading & Self-Evaluation (evaluate.py)

### 1.1 CLI
~~~
python3 run.py evaluate [--sports nfl,nba,nhl,mlb] [--date YYYY-MM-DD] [--days N] [--json] [--no-store]
~~~
- --date = last ET slate date to grade (default: yesterday ET). --days N grades the N dates ending on --date (default 3, to catch late finals and resumed games).
- --sports matches the existing flag name. Add the subparser next to backtest in run.py main().
- Steps: (1) fetch results -> game_results; (2) db.update_closing_lines(con); (3) pick graded snapshot; (4) settle forecasts + alerts; (5) CLV; (6) rolling metrics; (7) drift rules; (8) champion/challenger check; (9) write evaluation_runs.
- --json prints the evaluation_runs.summary_json payload. Exit 0 even when nothing is final.

### 1.2 Final-score sources and status checks (verified today)

Primary for all sports (same ids as games.event_id):
GET https://site.api.espn.com/apis/site/v2/sports/{football/nfl|basketball/nba|hockey/nhl|baseball/mlb}/scoreboard?dates=YYYYMMDD
(dates must be YYYYMMDD; YYYY-MM-DD returns 400.) Per event:
- status: events[].competitions[0].status.type.{name, state, completed, detail}; period: .status.period
- scores: competitions[0].competitors[] with homeAway = home|away, .score (string), .linescores[]
- Fallback per game: .../summary?event={event_id} -> header.competitions[0].status.type and .competitors[].score (verified for NHL SO game 401892507).

| Status (verified) | state | completed | detail | Action |
|---|---|---|---|---|
| STATUS_FINAL | post | true | Final | grade, REG |
| STATUS_FINAL | post | true | Final/OT (NFL, NBA, NHL) | grade, OT |
| STATUS_FINAL | post | true | Final/SO (NHL) | grade, SO |
| STATUS_FINAL | post | true | Final/10, Final/11, Final/12 (MLB) | grade, EXTRA_INNINGS |
| STATUS_FINAL | post | true | Final/6 (MLB rain-shortened, official) | grade on final score |
| STATUS_POSTPONED | post | false | Postponed | result_state=postponed; leave ungraded; re-check on later runs (makeup may get a new ESPN id -> if the original never turns STATUS_FINAL within 7 days, mark void) |
| STATUS_CANCELED | post | false | Canceled | void (all bets push, excluded from metrics) |
| in-progress / STATUS_SCHEDULED | in / pre | false | | pending |

Also treat as pending/void by name when seen: STATUS_SUSPENDED, STATUS_DELAYED, STATUS_ABANDONED, STATUS_FORFEIT (forfeit: void unless the book rules it official). These were not observed in today's samples.

Cross-checks (optional, recommended for NHL/MLB):
- NHL: GET https://api-web.nhle.com/v1/score/{YYYY-MM-DD}. games[]: id (NHL id, not ESPN), gameState (OFF = finished), gameScheduleState (OK; PPD/SUSP/CNCL for postponed/suspended/cancelled per NHL API convention, not observed in samples), periodDescriptor.periodType = REG | OT | SO, gameOutcome.lastPeriodType, homeTeam.score / awayTeam.score. Match to ESPN by date + team abbrevs (normalize with config.norm_nhl).
- MLB: GET https://statsapi.mlb.com/api/v1/schedule?sportId=1&date=YYYY-MM-DD&hydrate=linescore. **Trap:** postponed games carry status.abstractGameState = "Final" with detailedState = "Postponed" (codedGameState D; statusCode DR/DI/DD). Grade only when detailedState in ("Final", "Completed Early") and codedGameState = "F". detailedState "Cancelled" (C/CR) = void. linescore.currentInning > 9 = extra innings. Match by date + teams (+ gameDate for doubleheaders).

Settlement conventions (scores as reported, which already include OT/SO/extra innings):
- NFL: OT counts for ML, spread, total. ML tie (e.g. BAL 13-13 OT, 2026-12-20) = push.
- NBA: OT counts for all markets.
- NHL: moneyline is the 2-way including OT/SO (the market the pipeline prices; settle_moneyline only pushes ties for NFL). Puck line includes OT/SO. Totals include OT/SO, and a shootout adds exactly 1 goal to the winner (verified: NYI 1 @ OTT 2, Final/SO, SO period linescore 1 for OTT). Regulation 3-way ML is not a tracked market; do not grade it.
- MLB: extra innings count for ML, run line, total. Completed Early official games grade on the final score.

### 1.3 Which prediction gets graded
- For each (sport, event_id, model_version): the latest prediction_snapshots row with captured_at < start_utc (parse both as aware UTC datetimes). Snapshots captured at/after start are ignored (leak guard).
- If start_utc moved (reschedule), use game_results.start_utc.
- Champion and each challenger are graded separately by model_version.

### 1.4 Settlement formulas (push-aware)
Let d = decimal price = american_to_decimal(price) (markets.odds), b = d - 1. margin = home_score - away_score. total = home_score + away_score.

| Market / side | Win | Push | Loss |
|---|---|---|---|
| moneyline, home | margin > 0 | margin == 0 (NFL only) | margin < 0 |
| moneyline, away | margin < 0 | margin == 0 (NFL only) | margin > 0 |
| spread, home at line L_home | margin + L_home > 0 | == 0 | < 0 |
| spread, away at line L_away (= -L_home) | -margin + L_away > 0 | == 0 | < 0 |
| total over at T | total > T | == | < |
| total under at T | total < T | == | > |

For an alert, the side's line is alerts_json[].market_value for spread/total (already side-oriented for spreads: "market spread (for side)"). Verify sign on one home-side and one away-side row in tests.

PnL:
- pnl_flat_units = b if win, 0.0 if push or void, -1.0 if loss.
- units_risked_kelly = stake_fraction * 100 (stake_fraction is a bankroll fraction; 1u = 1% bankroll). pnl_kelly_units = units_risked_kelly * (b | 0 | -1). Suspect tier: stake 0, so kelly PnL 0; still flat-grade it separately and report suspect results apart.
- Record W-L-P-V. Win rate = W / (W + L). Flat ROI = sum(pnl_flat) / (W + L) (pushes excluded from denominator; report both "per bet placed" and "per decided bet" if they differ). Kelly ROI = sum(pnl_kelly_units) / sum(units_risked_kelly over non-void bets).
- Reuse backtest.metrics.settle_bet_profit(outcome, decimal_odds) for flat PnL.

Forecast grading (graded_predictions), one row per market from the graded snapshot:
- moneyline: p_model = projection_json.home_win_prob (reference side home).
- spread / total: line = consensus at snapshot time (alerts_json[].consensus_fair_value when an alert exists for that market; otherwise median across lines_json of spread_home / total). p_model = conditional cover/over prob from models.distributions.game_pmfs(...) + settle_spread / settle_total + conditional_win_prob, using sigma_*_mult from projection_json.
- Pushes: outcome NULL, excluded from Brier/LogLoss.

### 1.5 Realized CLV
Closing line for the bet's book (canonical_book on both sides):
1. snapshot_close_t15: last market_snapshots row for (sport, event_id, book) with start_utc - 15 min <= captured_at < start_utc.
2. snapshot_close_early: else last row with captured_at < start_utc (record close age = start_utc - captured_at).
3. closing_lines row for that book (same rule as 2, already stored).
4. espn_core_close_proxy: GET https://sports.core.api.espn.com/v2/sports/{sport}/leagues/{lg}/events/{id}/competitions/{id}/odds, apply the validation traps in v2_data_research.md §1.2.A (spread holding juice, MLB run line != ±1.5).
5. missing: CLV fields NULL; exclude from mean CLV and report coverage %.
Consensus close = logit consensus (markets.odds.logit_consensus) over all books' closes for the market baseline.

Metrics (reuse backtest.metrics.compute_clv):
- clv_points: spread = bet_line_side - close_line_side (same sign convention as db.clv_report); total over = close_total - bet_total, under = bet_total - close_total.
- clv_cents: moneyline, in implied-prob cents = 100 * (implied(close_price_side) - implied(bet_price)). Also compute no-vig version.
- clv_prob = p_close_cond - 1/d_bet; clv_ev = push-aware EV of the bet price at the closing devigged probability (compute_clv outputs).
- Positive = bet beat the close.

### 1.6 Rolling metrics (windows 7d, 30d, season)
Window by game start date in ET. Season start: NFL Sep 1, NBA/NHL Oct 1, MLB Mar 15 (of the season year).
Report per sport, market, tier, model_version, and overall:
- n, W-L-P, flat ROI, Kelly ROI, max drawdown (metrics.equity_and_drawdown).
- Brier (metrics.brier_score), Log-Loss (metrics.log_loss) on conditional probs.
- ECE: metrics.ece_and_reliability = 10 equal-width bins (+ decile ECE, Wilson CIs). Guard: if n < 50 report ECE as "insufficient" (still show bins).
- Calibration slope/intercept: IRLS fit inside ece_and_reliability.
- Mean CLV (prob and points/cents), CLV beat rate, CLV coverage %.
- Market-baseline skill: BSS = metrics.brier_skill_score(BS_model, BS_close); LL skill = metrics.log_loss_skill.
- Scoring: margin/total MAE, RMSE, bias (metrics.scoring_errors).
- 95% CIs by date-cluster bootstrap (metrics.paired_cluster_bootstrap, n_boot=10000, seed=42).
Never present small-sample win% as evidence (directive §14).

### 1.7 Drift detection (champion, per sport; market-level when n allows)
Evaluate on rolling 30d; if n < 50 use season-to-date; if still n < 50 -> status "insufficient", no alert.
Compare the last 30d against the V2.1 backtest baseline for that sport/market (output/backtest_v21_report.json).

| Rule | WARN | CRITICAL |
|---|---|---|
| Mean clv_prob of graded bets (n_bets >= 50) | < -0.5% | < -1.5% |
| Brier minus market-close Brier | > +0.010 | > +0.015 |
| ECE (n >= 100) | > 0.05 | > 0.06 |
| Calibration slope | < 0.80 or > 1.25 | < 0.50 or slope CI excludes 1 and slope < 0.7 |
| Log-loss vs baseline | worse by > 0.02 | worse by > 0.03 and bootstrap p < 0.05 |

Persistence: a WARN must hold on 2 consecutive daily runs before it is raised; CRITICAL on 2 consecutive runs too, except CLV < -3% which raises immediately.
Actions:
- WARN: write drift_alerts(action='flag_recalibration'); dashboard banner; no model change (directive §17: no retraining on a few bad days).
- CRITICAL: action='downgrade_tier' for that sport: displayed tiers drop one level (strong->actionable, actionable->watch, watch->none) until 2 consecutive clean runs; action also flag_recalibration. Stored snapshots and tiers inside alerts_json are not modified; the downgrade is applied at display/alert time from the latest unresolved drift_alerts row.
- Scheduled retraining only with minimum samples (suggest >= 300 settled games per sport since last fit) and only via champion/challenger.

### 1.8 Champion vs challenger
- Challengers write prediction_snapshots with their own model_version for the same games at the same scan times (shadow logging). Compare only on the intersection of (sport, event_id) where both have a pregame graded snapshot.
- Minimum paired games: NFL 150, NBA 250, NHL 250, MLB 400 (about one third of a season).
- Promotion gates (all required, per sport):
  1. Log-loss: paired date-cluster bootstrap of (LL_challenger - LL_champion), alternative='less'; upper 95% CI < 0.
  2. Brier: same test, mean diff <= 0 and not significantly worse.
  3. Holm correction (metrics.holm_correction) across the sport's 3 markets.
  4. CLV: mean clv_prob(challenger) - mean clv_prob(champion) >= 0 on the same alerts universe; if CLV coverage < 70%, gate waived and flagged.
  5. ECE_challenger <= max(ECE_champion + 0.005, 0.05).
  6. No unresolved CRITICAL drift on the challenger.
- Promotion is a model_registry change (challenger -> champion, old champion -> rollback), logged with criteria_json. Never auto-promote without the gates; default stays paper-tracking for unvalidated models (directive §16).
- Rollback: within 30 days of promotion, if the new champion hits CRITICAL drift, or paired LL vs the rollback model is worse with upper CI < 0 on >= 100 games, restore the rollback model.

---

## 2. Mobile-Friendly Dashboard (run.py dashboard)

### 2.1 CLI and outputs
~~~
python3 run.py dashboard [--date YYYY-MM-DD] [--sports nfl,nba,nhl,mlb] [--days N] [--out output/dashboard] [--json]
~~~
Writes {out}/dashboard.json (canonical contract) and {out}/dashboard.html (single file). Reads the DB only; it does not fetch odds unless today's slate has no stored snapshot, in which case it may call the same collect() path as slate. --json prints dashboard.json to stdout.
HTML = inline <style> + inline vanilla <script> + <script type="application/json" id="data">…<\/script>. Zero external CDN, fonts, images, or chart libs. Escape "</" in embedded JSON. Works offline and as a chat attachment on iOS/Android.

### 2.2 dashboard.json contract
~~~ts
type Sport = "nfl" | "nba" | "nhl" | "mlb";
type Tier = "none" | "watch" | "actionable" | "strong" | "suspect";
type Market = "moneyline" | "spread" | "total";

interface Dashboard {
  meta: {
    schema_version: "v2.4";
    generated_at_et: string;          // ISO with -05:00/-04:00
    date: string;                     // ET slate date
    sports: Sport[];
    paper_tracking: boolean;          // true while models unvalidated
    model_versions: Record<Sport, { champion: string; challengers: string[] }>;
    feed_health: { name: string; ok: boolean; status: number | null; checked_at_et: string }[]; // from output/feed_audit.json
    data_quality: { games: number; degraded: number; stale_quotes: number; missing_odds: number };
    drift_status: { level: "ok" | "warn" | "critical" | "insufficient";
                    items: { sport: Sport; rule: string; severity: "WARN" | "CRITICAL"; action: string; value: number; n: number }[] };
    odds_api_usage?: { requests_remaining: string | null; logged_at: string } | null;
  };
  performance: {
    windows: Record<"7d" | "30d" | "season", PerfBlock>;
    by_sport: Record<Sport, Record<"7d" | "30d" | "season", PerfBlock>>;
    by_tier: Record<Tier, PerfBlock>;          // season
    by_market: Record<Market, PerfBlock>;      // season
    versions: { sport: Sport; model_version: string; role: string; n: number; brier: number | null; log_loss: number | null; ece: number | null }[];
    cumulative: { date: string; flat_units: number; kelly_units: number; drawdown_units: number }[];
  };
  slate: GameCard[];
  upcoming: { sport: Sport; event_id: string; matchup: string; start_time_et: string }[];
  archive: { snapshot_id: string; sport: Sport; event_id: string; model_version: string; captured_at: string; result?: string }[]; // last 50
}

interface PerfBlock {
  n_games: number; n_bets: number; record: { w: number; l: number; p: number; v: number };
  roi_flat: number | null; roi_kelly: number | null; max_drawdown_units: number | null;
  mean_clv_prob: number | null; mean_clv_points: number | null; clv_coverage: number | null;
  brier: number | null; brier_market: number | null; brier_skill: number | null;
  log_loss: number | null; log_loss_market: number | null;
  ece: number | null; cal_slope: number | null; cal_intercept: number | null;
  reliability: { bin_lo: number; bin_hi: number; n: number; mean_p: number | null; obs_rate: number | null; ci_low: number | null; ci_high: number | null }[]; // 10 bins
  insufficient: boolean;
}

interface GameCard {
  sport: Sport; event_id: string; snapshot_id: string | null; model_version: string | null;
  away: { abbr: string; name: string; record: string | null };
  home: { abbr: string; name: string; record: string | null };
  start_time_et: string;              // "Fri Dec 25 08:15 PM ET"
  start_utc: string;
  status: string;                     // ESPN status name
  result?: { home_score: number; away_score: number; end_type: string } | null;
  data_quality_badge: "good" | "degraded" | "stale" | "missing_odds";
  top_tier: Tier;                     // best active tier on the card, after drift downgrade
  markets: MarketRow[];
  alerts: AlertRow[];
  suspects: AlertRow[];
  uncertainty: {
    source: "v2_3_simulation" | "sigma_prior";
    margin_home: Quantiles;   // 50% = q25..q75, 90% = q05..q95
    total: Quantiles;
    home_win_prob_ci80: [number, number] | null;
  };
  scenarios: {                        // Questionable-star splits; [] when none
    player: string; team: string; status: string;
    plays: { proj_margin_home: number; proj_total: number; home_win_prob: number; best_edge: number | null };
    out:   { proj_margin_home: number; proj_total: number; home_win_prob: number; best_edge: number | null };
    p_out: number | null;
  }[];
  context_chips: { kind: "weather" | "injury" | "rest" | "goalie" | "pitcher" | "line_move"; text: string; tone: "neutral" | "warn" }[];
  drivers: string[];                  // projection notes / main drivers
  movement: { spread_open: number | null; spread_now: number | null; total_open: number | null; total_now: number | null };
}

interface Quantiles { q05: number; q25: number; q50: number; q75: number; q95: number }  // keys match v23_sim_prototype score_summary quantiles

interface MarketRow {
  market: Market;
  side_labels: { a: string; b: string };          // away/home abbr, or over/under
  model: { line: number | null; prob_a: number; prob_b: number; proj_value: number | null };  // independent model
  market_informed?: { line: number | null; prob_a: number; prob_b: number } | null;          // blended prob if present
  consensus: { line: number | null; fair_prob_a: number; fair_prob_b: number; n_books: number; books: string[] };
  best: Quote[];                                   // best price per side
}

interface Quote { side: string; book: string; book_display: string; line: number | null; price: number; ev: number | null; edge: number | null; quote_age_min: number | null; stale: boolean }

interface AlertRow {
  market: Market; side: string; tier: Tier; tier_displayed: Tier;   // after drift downgrade
  book: string; book_display: string; line: number | null; price: number;
  quote_age_min: number | null; captured_utc: string | null; timestamp_source: string | null;
  raw_model_prob: number | null; model_prob: number | null; market_prob: number | null;
  consensus_fair_value: number | null; ev: number | null; conservative_ev: number | null;
  prob_edge: number; p_push: number; stake_fraction: number;
  model_agreement: number | null; data_quality_score: number | null;
  flags: ("KEY_3/7" | "LOW_CONSENSUS" | "DEVIG_SENS" | "STALE")[];
  runners_up: Quote[]; all_quotes: Quote[];
  reason: string; quarantine_reason: string | null;
  historical_comparable?: { n: number; roi_flat: number | null; mean_clv_prob: number | null } | null;
}
~~~

Field sources:
- Model: latest pregame prediction_snapshots.projection_json. Market-informed: blended model_prob from alerts_json when present.
- Consensus: markets.consensus.build_consensus over lines_json (canonical_lines first).
- Best-book pills: alerts_json[].all_quotes (book, line, price, ev); quote_age_min = generated time - (last_update or captured_utc) from lines_json; stale if > staleness threshold in markets/consensus._staleness_params.
- Uncertainty: use V2.3 interval fields if present in projection_json; otherwise derive from the sport PMF in models.distributions.game_pmfs with sigma_margin_mult/sigma_total_mult and label source="sigma_prior". Do not invent simulation output.
  V2.3 note: a standalone prototype, v23_sim_prototype.py, appeared at 08:10 ET while this spec was being written. Its score_summary() returns margin/total quantiles keyed "0.05","0.25","0.5","0.75","0.95". Map those to q05..q95. It is not wired into projection_json yet.
- Scenarios: only from V2.3 scenario output if present; otherwise []. Questionable/Day-To-Day players can still appear as injury chips from context_json.injuries. The prototype's scenario_grid()/mix_availability_scenarios() name scenarios like "Player=in|Player=out"; per-scenario means can fill plays/out once persisted.
- Performance: graded_bets / graded_predictions / evaluation_runs.summary_json. If no graded rows exist, show "No graded games yet" rather than backtest numbers; V2.1 backtest figures may appear only in a separate, clearly labeled "Backtest (V2.1)" block.
- Feed health: output/feed_audit.json written by run.py audit.

### 2.3 Mobile-first layout
- Viewport 375-430 px: single column. >= 900 px: 2-column card grid; >= 1280 px: 3 columns. Use CSS grid + media queries only.
- Sticky top bar: date, sport chips (All | NFL | NBA | NHL | MLB), "Alerts only" toggle, drift banner (hidden when ok). Chips filter client-side.
- Order: drift banner -> daily overview (game count, alert count by tier, feed health, DQ summary) -> slate cards -> performance -> diagnostics -> archive.
- Card collapsed view: sport tag, matchup, ET start, status, DQ badge, top tier badge, model spread/total/win%, best alert pill. Tap to expand (<details>/<summary>) for the Model vs Market vs Consensus table, line-shopping pills, uncertainty bands, scenarios, chips, drivers, movement.
- Tier badges: strong (green), actionable (blue), watch (amber), suspect (gray outline, in a separate "Held back" area). Always pair color with text.
- Best-book pills: "{Book} {line} ({price}) EV +x.x%", dimmed with "stale {age}m" when stale.
- Charts as inline SVG generated by JS: cumulative units + drawdown sparkline, reliability plot (observed vs predicted with Wilson bars and diagonal), version comparison bars.
- Palette: prefers-color-scheme dark/light; contrast >= 4.5:1; system font stack; tap targets >= 44 px; numbers in tabular-nums.
- Times shown in ET with "ET" label.
- Size budget: HTML < 150 KB for a full day (<= 40 games). Drop archive to 20 rows and all_quotes to best + 3 runners-up if over.
- Print CSS: expand all cards, hide filter bar.

### 2.4 Tests to add (directive §19)
Settlement incl. NFL tie push, NHL SO +1 goal, MLB extra innings, postponed/canceled voids; closing-line selection windows; CLV sign for home/away/over/under; migration idempotence (version 3 twice); snapshot immutability (no UPDATE on prediction_snapshots); dashboard HTML has no external http(s) references and is < 150 KB; JSON validates against the contract keys above.
