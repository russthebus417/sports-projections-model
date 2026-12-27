"""SQLite persistence for games, line snapshots, projections, discrepancies, alerts, and closing lines."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import config
from data.books import canonical_book
from data.types import Game, MarketLine
from markets.discrepancy import Discrepancy, TIER_ORDER
from models.base import Projection

SCHEMA = Path(__file__).with_name("schema.sql")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    p = Path(path or config.DB_PATH)
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA.read_text())
    migrate_schema(con)
    return con


def upsert_game(con: sqlite3.Connection, g: Game) -> None:
    con.execute("""INSERT INTO games (sport, event_id, start_utc, home_abbr, away_abbr, home_name, away_name,
                   venue, neutral_site, status, home_score, away_score, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(sport, event_id) DO UPDATE SET start_utc=excluded.start_utc, status=excluded.status,
                   home_score=excluded.home_score, away_score=excluded.away_score, venue=excluded.venue,
                   updated_at=excluded.updated_at""",
                (g.sport, g.event_id, g.start_utc.isoformat(), g.home.abbr, g.away.abbr, g.home.name, g.away.name,
                 g.venue_name, int(g.neutral_site), g.status, g.home.score, g.away.score, now_iso()))


_LINE_COLS = ("spread_home", "spread_home_price", "spread_away_price", "total", "over_price", "under_price",
              "ml_home", "ml_away", "open_spread_home", "open_total", "open_ml_home", "open_ml_away")


def save_market_snapshot(con: sqlite3.Connection, g: Game, line: MarketLine, captured_at: str | None = None) -> None:
    vals = [getattr(line, c) for c in _LINE_COLS]
    book = line.book if line.book == "espn_draftkings" else canonical_book(line.book)
    con.execute(f"""INSERT INTO market_snapshots (captured_at, sport, event_id, book, {", ".join(_LINE_COLS)})
                    VALUES (?,?,?,?,{",".join("?" * len(_LINE_COLS))})""",
                [captured_at or now_iso(), g.sport, g.event_id, book, *vals])


def log_odds_api_usage(con: sqlite3.Connection, *, sport: str, status, remaining, used, last_cost,
                      cached: bool, note: str = "") -> None:
    con.execute("""INSERT INTO odds_api_usage (logged_at, sport, status, requests_remaining, requests_used, last_cost,
                   cached, note) VALUES (?,?,?,?,?,?,?,?)""",
                (now_iso(), sport, status, remaining, used, last_cost, int(cached), note))


def latest_odds_api_usage(con: sqlite3.Connection) -> dict | None:
    row = con.execute("SELECT * FROM odds_api_usage WHERE cached=0 ORDER BY id DESC LIMIT 1").fetchone()
    return dict(row) if row else None


def save_projection(con: sqlite3.Connection, p: Projection) -> None:
    mver = getattr(p, "model_name", getattr(p, "model_version", "v1"))
    adj = dict(p.adjustments or {})
    if getattr(p, "uncertainty", None):
        adj["v23_uncertainty"] = p.uncertainty
    if getattr(p, "scenarios", None):
        adj["v23_scenarios"] = p.scenarios
    if getattr(p, "simulation", None):
        adj["v23_simulation"] = p.simulation
    dq = getattr(p, "data_quality", None)
    con.execute("""INSERT INTO projections (created_at, sport, event_id, model_version, proj_margin_home, proj_total,
                   home_win_prob, adjustments_json, notes_json, data_quality_json) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (now_iso(), p.sport, p.event_id, mver, p.proj_margin_home, p.proj_total, p.home_win_prob,
                 json.dumps(adj, default=str), json.dumps(p.notes),
                 json.dumps(dq, default=str) if dq is not None else None))


def save_discrepancy(con: sqlite3.Connection, d: Discrepancy) -> None:
    con.execute("""INSERT INTO discrepancies (detected_at, sport, event_id, book, market, side, model_value,
                   market_value, edge, price, model_prob, market_prob, ev, stake_fraction, reason)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (now_iso(), d.sport, d.event_id, d.book, d.market, d.side, d.model_value, d.market_value, d.edge,
                 d.price, d.model_prob, d.market_prob, d.ev, d.stake_fraction, f"[{d.tier}] {d.reason}"))


def should_alert_and_record(con: sqlite3.Connection, d: Discrepancy) -> bool:
    """Return True if this alert is new or materially changed (tier upgrade, +1.5pp edge, or >=0.5 line move)."""
    row = con.execute(
        "SELECT tier, market_value, prob_edge, ev FROM alerts_sent WHERE sport=? AND event_id=? AND market=? AND side=?",
        (d.sport, d.event_id, d.market, d.side),
    ).fetchone()
    if row is not None:
        old_rank = TIER_ORDER.index(row["tier"]) if row["tier"] in TIER_ORDER else 0
        new_rank = TIER_ORDER.index(d.tier) if d.tier in TIER_ORDER else 0
        tier_up = new_rank > old_rank
        edge_up = (d.prob_edge - float(row["prob_edge"] or 0.0)) >= 0.015
        line_move = d.market in ("spread", "total") and abs(float(d.market_value) - float(row["market_value"] or 0.0)) >= 0.5
        if not (tier_up or edge_up or line_move):
            return False
    con.execute(
        """INSERT INTO alerts_sent (sport, event_id, market, side, tier, market_value, prob_edge, ev, sent_at)
           VALUES (?,?,?,?,?,?,?,?,?)
           ON CONFLICT(sport, event_id, market, side) DO UPDATE SET
             tier=excluded.tier, market_value=excluded.market_value, prob_edge=excluded.prob_edge,
             ev=excluded.ev, sent_at=excluded.sent_at""",
        (d.sport, d.event_id, d.market, d.side, d.tier, d.market_value, d.prob_edge, d.ev, now_iso()),
    )
    return True


def save_context(con: sqlite3.Connection, g: Game, injuries: dict, weather: dict | None,
                 extra: dict | None = None, data_quality: dict | None = None) -> None:
    con.execute("""INSERT INTO context_snapshots
                   (captured_at, sport, event_id, injuries_json, weather_json, extra_json, data_quality_json)
                   VALUES (?,?,?,?,?,?,?)""",
                (now_iso(), g.sport, g.event_id, json.dumps(injuries, default=str),
                 json.dumps(weather, default=str) if weather else None,
                 json.dumps(extra, default=str) if extra else None,
                 json.dumps(data_quality, default=str) if data_quality else None))


def update_closing_lines(con: sqlite3.Connection) -> int:
    """For games that have started, store the latest pregame snapshot per book as the closing line."""
    rows = con.execute("""SELECT g.sport, g.event_id, g.start_utc FROM games g
                          WHERE g.status != 'STATUS_SCHEDULED'
                          AND NOT EXISTS (SELECT 1 FROM closing_lines c WHERE c.sport=g.sport AND c.event_id=g.event_id)""").fetchall()
    n = 0
    for r in rows:
        snaps = con.execute("""SELECT * FROM market_snapshots
                               WHERE sport=? AND event_id=? AND captured_at <= ?
                               ORDER BY captured_at DESC""", (r["sport"], r["event_id"], r["start_utc"])).fetchall()
        seen = set()
        for s in snaps:
            if s["book"] in seen:
                continue
            seen.add(s["book"])
            con.execute(f"""INSERT OR REPLACE INTO closing_lines (sport, event_id, book, captured_at,
                            {", ".join(_LINE_COLS[:8])}) VALUES (?,?,?,?,{",".join("?" * 8)})""",
                        [s["sport"], s["event_id"], s["book"], s["captured_at"], *[s[c] for c in _LINE_COLS[:8]]])
            con.execute("UPDATE market_snapshots SET is_closing=1 WHERE id=?", (s["id"],))
            n += 1
    return n


def clv_report(con: sqlite3.Connection) -> list[dict]:
    """Compare each flagged discrepancy's price/line with the closing line (same book)."""
    out = []
    for d in con.execute("""SELECT d.*, c.spread_home AS close_spread, c.total AS close_total,
                                   c.ml_home AS close_ml_home, c.ml_away AS close_ml_away,
                                   g.home_abbr, g.away_abbr
                            FROM discrepancies d
                            JOIN closing_lines c ON c.sport=d.sport AND c.event_id=d.event_id AND c.book=d.book
                            JOIN games g ON g.sport=d.sport AND g.event_id=d.event_id""").fetchall():
        row = dict(d)
        if d["market"] == "spread" and d["close_spread"] is not None:
            bet_line = d["market_value"]
            close_line = d["close_spread"] if d["side"] == d["home_abbr"] else -d["close_spread"]
            row["clv_points"] = round(bet_line - close_line, 2)
        elif d["market"] == "total" and d["close_total"] is not None:
            mv = d["market_value"]
            row["clv_points"] = round((d["close_total"] - mv) if d["side"] == "over" else (mv - d["close_total"]), 2)
        out.append(row)
    return out

SCHEMA_VERSION = 4

_V2_TABLES = """
CREATE TABLE IF NOT EXISTS schema_migrations (
  version INT PRIMARY KEY,
  applied_at TEXT NOT NULL,
  description TEXT
);
CREATE TABLE IF NOT EXISTS prediction_snapshots (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  snapshot_id TEXT NOT NULL UNIQUE,
  captured_at TEXT NOT NULL,
  sport TEXT NOT NULL,
  event_id TEXT NOT NULL,
  model_version TEXT NOT NULL,
  game_json TEXT NOT NULL,
  lines_json TEXT NOT NULL,
  context_json TEXT NOT NULL,
  projection_json TEXT NOT NULL,
  alerts_json TEXT NOT NULL,
  data_quality_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pred_snap_event ON prediction_snapshots(sport, event_id, captured_at);
"""


def _ensure_column(con: sqlite3.Connection, table: str, col: str, col_def: str) -> None:
    cols = {r["name"] for r in con.execute(f"PRAGMA table_info({table})").fetchall()}
    if col not in cols:
        con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_def}")


def migrate_schema(con: sqlite3.Connection) -> int:
    """Idempotently migrate existing SQLite DB to V2.0 schema without losing data."""
    con.executescript(_V2_TABLES)
    _ensure_column(con, "market_snapshots", "source_timestamp", "TEXT")
    _ensure_column(con, "market_snapshots", "retrieval_timestamp", "TEXT")
    _ensure_column(con, "market_snapshots", "timestamp_source", "TEXT")
    _ensure_column(con, "projections", "data_quality_json", "TEXT")
    _ensure_column(con, "context_snapshots", "extra_json", "TEXT")
    _ensure_column(con, "context_snapshots", "data_quality_json", "TEXT")
    row = con.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
    cur = int(row["v"]) if row and row["v"] is not None else 0
    if cur < 2:
        con.execute(
            "INSERT OR REPLACE INTO schema_migrations (version, applied_at, description) VALUES (?,?,?)",
            (2, now_iso(), "V2.0 timestamped provenance, data_quality, and prediction_snapshots"),
        )
        con.commit()
    migrate_schema_v3(con)
    migrate_schema_v4(con)
    return 4



# --- V2.4 migration v3: additive grading / evaluation / drift / champion-challenger tables.
# No existing table is altered; prediction_snapshots stays immutable.
_V3_TABLES = """
CREATE TABLE IF NOT EXISTS game_results (
  sport TEXT NOT NULL, event_id TEXT NOT NULL,
  source TEXT NOT NULL,
  source_game_id TEXT,
  status_name TEXT,
  status_detail TEXT,
  result_state TEXT NOT NULL,
  home_score INTEGER, away_score INTEGER,
  end_type TEXT,
  periods INTEGER,
  home_reg_score INTEGER, away_reg_score INTEGER,
  start_utc TEXT,
  fetched_at TEXT NOT NULL,
  PRIMARY KEY (sport, event_id)
);

CREATE TABLE IF NOT EXISTS graded_predictions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  snapshot_id TEXT NOT NULL, sport TEXT NOT NULL, event_id TEXT NOT NULL, model_version TEXT NOT NULL,
  market TEXT NOT NULL,
  side TEXT NOT NULL,
  line REAL,
  p_model REAL NOT NULL,
  p_market_close REAL,
  outcome INTEGER,
  result TEXT NOT NULL,
  graded_at TEXT NOT NULL,
  UNIQUE (snapshot_id, market, side)
);

CREATE TABLE IF NOT EXISTS graded_bets (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  snapshot_id TEXT NOT NULL, sport TEXT NOT NULL, event_id TEXT NOT NULL, model_version TEXT NOT NULL,
  book TEXT NOT NULL, market TEXT NOT NULL, side TEXT NOT NULL, tier TEXT NOT NULL,
  line REAL, price INTEGER, model_prob REAL, market_prob REAL, ev REAL, stake_fraction REAL,
  result TEXT NOT NULL,
  pnl_flat_units REAL,
  pnl_kelly_units REAL,
  close_book TEXT, close_line REAL, close_price INTEGER, close_captured_at TEXT,
  clv_source TEXT,
  clv_points REAL, clv_cents REAL, clv_prob REAL, clv_ev REAL,
  graded_at TEXT NOT NULL,
  UNIQUE (snapshot_id, book, market, side)
);

CREATE TABLE IF NOT EXISTS evaluation_runs (
  run_id TEXT PRIMARY KEY, started_at TEXT NOT NULL, finished_at TEXT,
  sports TEXT NOT NULL, date_from TEXT, date_to TEXT,
  n_final INTEGER, n_graded INTEGER, n_pending INTEGER, n_void INTEGER,
  summary_json TEXT
);

CREATE TABLE IF NOT EXISTS drift_alerts (
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, detected_at TEXT NOT NULL,
  sport TEXT NOT NULL, model_version TEXT NOT NULL, market TEXT,
  window TEXT NOT NULL,
  rule TEXT NOT NULL,
  value REAL, threshold REAL, n INTEGER,
  severity TEXT NOT NULL,
  action TEXT NOT NULL,
  resolved_at TEXT
);

CREATE TABLE IF NOT EXISTS model_registry (
  sport TEXT NOT NULL, model_version TEXT NOT NULL,
  role TEXT NOT NULL,
  registered_at TEXT NOT NULL, promoted_at TEXT, retired_at TEXT,
  params_version TEXT, criteria_json TEXT, notes TEXT,
  PRIMARY KEY (sport, model_version)
);
CREATE INDEX IF NOT EXISTS idx_graded_bets_sport ON graded_bets(sport, graded_at);
CREATE INDEX IF NOT EXISTS idx_graded_pred_sport ON graded_predictions(sport, model_version, market);
"""

# Current live engine per sport (models/registry.py names + the V2.2 Elo/stacking suffix set in run.py).
CHAMPION_VERSIONS = {
    "nfl": "nfl_epa_v2+elo_v22",
    "nba": "nba_netrtg_v2_altitude+elo_v22",
    "nhl": "nhl_xg_gsax_v1+elo_v22",
    "mlb": "mlb_3comp_v2+elo_v22",
}


def migrate_schema_v3(con: sqlite3.Connection) -> int:
    """Idempotently apply V2.4 migration v3 (additive tables only) and seed champions."""
    con.executescript(_V3_TABLES)
    # Preserve the prior NBA version and grades, retiring only the superseded champion.
    con.execute("UPDATE model_registry SET role='retired', retired_at=? WHERE sport='nba' AND model_version='nba_netrtg_v2+elo_v22' AND role='champion'", (now_iso(),))
    for sport, mv in CHAMPION_VERSIONS.items():
        con.execute(
            """INSERT OR IGNORE INTO model_registry (sport, model_version, role, registered_at, notes)
               VALUES (?,?,?,?,?)""",
            (sport, mv, "champion", now_iso(), "Seeded by migration v3 from the live V2.3 engine"),
        )
    row = con.execute("SELECT 1 FROM schema_migrations WHERE version=3").fetchone()
    if row is None:
        con.execute(
            "INSERT INTO schema_migrations (version, applied_at, description) VALUES (?,?,?)",
            (3, now_iso(), "V2.4 grading, evaluation, drift, champion/challenger"),
        )
    con.commit()
    return 3

def save_prediction_snapshot(
    con: sqlite3.Connection,
    g: Game,
    ctx,
    proj: Projection,
    alerts: list[Discrepancy],
    *,
    snapshot_id: str | None = None,
) -> str:
    """Persist a complete, self-contained historical snapshot to reproduce predictions exactly."""
    import hashlib
    cap = now_iso()
    if snapshot_id is None:
        raw = f"{cap}|{g.sport}|{g.event_id}|{proj.model_name}|{len(g.lines)}".encode()
        snapshot_id = f"{g.sport}_{g.event_id}_{hashlib.sha1(raw).hexdigest()[:10]}"
    ctx_payload = {
        "captured_utc": getattr(ctx, "captured_utc", cap),
        "injuries": getattr(ctx, "injuries", {}),
        "weather": getattr(ctx, "weather", None),
        "extra": getattr(ctx, "extra", {}),
    }
    con.execute(
        """INSERT OR IGNORE INTO prediction_snapshots
           (snapshot_id, captured_at, sport, event_id, model_version,
            game_json, lines_json, context_json, projection_json, alerts_json, data_quality_json)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (
            snapshot_id, cap, g.sport, g.event_id, proj.model_name,
            json.dumps(g.to_dict(), default=str),
            json.dumps([l.to_dict() for l in g.lines], default=str),
            json.dumps(ctx_payload, default=str),
            json.dumps(proj.to_dict(), default=str),
            json.dumps([a.to_dict() for a in alerts], default=str),
            json.dumps(proj.data_quality, default=str),
        ),
    )
    return snapshot_id


# --- V2.5 migration v4: immutable paper-position ledger & exact evaluated-markets store ---
_V4_TABLES = """
CREATE TABLE IF NOT EXISTS paper_positions (
  position_id TEXT PRIMARY KEY,
  snapshot_id TEXT NOT NULL,
  created_at TEXT NOT NULL,
  sport TEXT NOT NULL,
  event_id TEXT NOT NULL,
  game_label TEXT,
  start_utc TEXT,
  book TEXT NOT NULL,
  market TEXT NOT NULL,
  side TEXT NOT NULL,
  tier TEXT NOT NULL,
  line REAL,
  price INTEGER,
  win_prob REAL,
  loss_prob REAL,
  push_prob REAL,
  market_independent_prob REAL,
  market_informed_prob REAL,
  market_prob REAL,
  ev REAL,
  research_stake_fraction REAL,
  stake_fraction REAL NOT NULL,
  data_quality_status TEXT,
  model_version TEXT NOT NULL,
  model_revision TEXT,
  parameter_revision TEXT,
  drift_downgraded INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_paper_pos_event ON paper_positions(sport, event_id, created_at);
CREATE INDEX IF NOT EXISTS idx_paper_pos_snap ON paper_positions(snapshot_id);

CREATE TABLE IF NOT EXISTS evaluated_markets (
  snapshot_id TEXT NOT NULL,
  sport TEXT NOT NULL,
  event_id TEXT NOT NULL,
  market TEXT NOT NULL,
  side TEXT NOT NULL,
  reference_line REAL,
  win_prob REAL NOT NULL,
  loss_prob REAL NOT NULL,
  push_prob REAL NOT NULL,
  market_independent_prob REAL,
  market_informed_prob REAL,
  offered_price INTEGER,
  data_quality_status TEXT,
  model_version TEXT NOT NULL,
  model_revision TEXT,
  parameter_revision TEXT,
  captured_at TEXT NOT NULL,
  PRIMARY KEY (snapshot_id, market, side)
);
CREATE INDEX IF NOT EXISTS idx_eval_mkts_event ON evaluated_markets(sport, event_id, market);

CREATE TRIGGER IF NOT EXISTS trg_pred_snap_no_update
BEFORE UPDATE ON prediction_snapshots
BEGIN
  SELECT RAISE(ABORT, 'prediction_snapshots ledger is immutable');
END;

CREATE TRIGGER IF NOT EXISTS trg_pred_snap_no_delete
BEFORE DELETE ON prediction_snapshots
BEGIN
  SELECT RAISE(ABORT, 'prediction_snapshots ledger is immutable');
END;

CREATE TRIGGER IF NOT EXISTS trg_paper_pos_no_update
BEFORE UPDATE ON paper_positions
BEGIN
  SELECT RAISE(ABORT, 'paper_positions ledger is immutable');
END;

CREATE TRIGGER IF NOT EXISTS trg_paper_pos_no_delete
BEFORE DELETE ON paper_positions
BEGIN
  SELECT RAISE(ABORT, 'paper_positions ledger is immutable');
END;

CREATE TRIGGER IF NOT EXISTS trg_eval_mkts_no_update
BEFORE UPDATE ON evaluated_markets
BEGIN
  SELECT RAISE(ABORT, 'evaluated_markets ledger is immutable');
END;

CREATE TRIGGER IF NOT EXISTS trg_eval_mkts_no_delete
BEFORE DELETE ON evaluated_markets
BEGIN
  SELECT RAISE(ABORT, 'evaluated_markets ledger is immutable');
END;
"""


def migrate_schema_v4(con: sqlite3.Connection) -> int:
    """Idempotently apply V2.5 migration v4 (immutable paper_positions + evaluated_markets + triggers)."""
    con.executescript(_V4_TABLES)
    row = con.execute("SELECT 1 FROM schema_migrations WHERE version=4").fetchone()
    if row is None:
        con.execute(
            "INSERT INTO schema_migrations (version, applied_at, description) VALUES (?,?,?)",
            (4, now_iso(), "V2.5 immutable paper_positions ledger, evaluated_markets, and immutability triggers"),
        )
    con.commit()
    return 4


def save_evaluated_markets(
    con: sqlite3.Connection,
    snapshot_id: str,
    sport: str,
    event_id: str,
    markets: list[dict],
    *,
    captured_at: str | None = None,
) -> int:
    cap = captured_at or now_iso()
    n = 0
    for m in markets:
        con.execute(
            """INSERT OR IGNORE INTO evaluated_markets
               (snapshot_id, sport, event_id, market, side, reference_line,
                win_prob, loss_prob, push_prob, market_independent_prob, market_informed_prob,
                offered_price, data_quality_status, model_version, model_revision,
                parameter_revision, captured_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                snapshot_id, sport, event_id, m["market"], m["side"], m.get("reference_line"),
                float(m["win_prob"]), float(m["loss_prob"]), float(m["push_prob"]),
                m.get("market_independent_prob"), m.get("market_informed_prob"),
                m.get("offered_price"), m.get("data_quality_status", "clean"),
                m.get("model_version", "unknown"), m.get("model_revision", "v2.5"),
                m.get("parameter_revision", "v2.5.0"), cap,
            ),
        )
        n += 1
    return n


def save_paper_position(
    con: sqlite3.Connection,
    snapshot_id: str,
    disc: Discrepancy,
    g: Game,
    *,
    model_version: str,
    data_quality_status: str = "clean",
    created_at: str | None = None,
) -> str:
    import hashlib
    cap = created_at or now_iso()
    line = disc.market_value if disc.market in ("spread", "total") else None
    raw = f"{snapshot_id}|{disc.book}|{disc.market}|{disc.side}|{line}|{disc.price}".encode()
    pos_id = f"pos_{hashlib.sha1(raw).hexdigest()[:14]}"
    p_push = float(getattr(disc, "p_push", 0.0) or 0.0)
    p_inf = float(disc.market_informed_prob if disc.market_informed_prob is not None else (disc.model_prob or 0.5))
    p_win = getattr(disc, "p_win", None)
    p_loss = getattr(disc, "p_loss", None)
    if p_win is None:
        p_win = round(p_inf * (1.0 - p_push), 6)
    if p_loss is None:
        p_loss = round((1.0 - p_inf) * (1.0 - p_push), 6)
    con.execute(
        """INSERT OR IGNORE INTO paper_positions
           (position_id, snapshot_id, created_at, sport, event_id, game_label, start_utc,
            book, market, side, tier, line, price, win_prob, loss_prob, push_prob,
            market_independent_prob, market_informed_prob, market_prob, ev,
            research_stake_fraction, stake_fraction, data_quality_status,
            model_version, model_revision, parameter_revision, drift_downgraded)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            pos_id, snapshot_id, cap, disc.sport, disc.event_id, disc.game,
            g.start_utc.isoformat() if getattr(g, "start_utc", None) else None,
            disc.book, disc.market, disc.side, disc.tier, line, disc.price,
            p_win, p_loss, p_push,
            disc.market_independent_prob, disc.market_informed_prob, disc.market_prob,
            disc.ev,
            disc.research_stake_fraction if disc.research_stake_fraction is not None else disc.stake_fraction,
            float(disc.stake_fraction),
            data_quality_status,
            model_version,
            getattr(disc, "model_revision", "v2.5"),
            getattr(disc, "parameter_revision", "v2.5.0"),
            1 if getattr(disc, "drift_downgraded", False) else 0,
        ),
    )
    return pos_id
