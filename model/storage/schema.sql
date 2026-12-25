CREATE TABLE IF NOT EXISTS games (
    sport TEXT NOT NULL,
    event_id TEXT NOT NULL,
    start_utc TEXT NOT NULL,
    home_abbr TEXT NOT NULL,
    away_abbr TEXT NOT NULL,
    home_name TEXT,
    away_name TEXT,
    venue TEXT,
    neutral_site INTEGER DEFAULT 0,
    status TEXT,
    home_score INTEGER,
    away_score INTEGER,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (sport, event_id)
);

CREATE TABLE IF NOT EXISTS market_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    captured_at TEXT NOT NULL,
    sport TEXT NOT NULL,
    event_id TEXT NOT NULL,
    book TEXT NOT NULL,
    spread_home REAL,
    spread_home_price INTEGER,
    spread_away_price INTEGER,
    total REAL,
    over_price INTEGER,
    under_price INTEGER,
    ml_home INTEGER,
    ml_away INTEGER,
    open_spread_home REAL,
    open_total REAL,
    open_ml_home INTEGER,
    open_ml_away INTEGER,
    is_closing INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_snaps_game ON market_snapshots(sport, event_id, book, captured_at);

CREATE TABLE IF NOT EXISTS closing_lines (
    sport TEXT NOT NULL,
    event_id TEXT NOT NULL,
    book TEXT NOT NULL,
    captured_at TEXT NOT NULL,
    spread_home REAL,
    spread_home_price INTEGER,
    spread_away_price INTEGER,
    total REAL,
    over_price INTEGER,
    under_price INTEGER,
    ml_home INTEGER,
    ml_away INTEGER,
    PRIMARY KEY (sport, event_id, book)
);

CREATE TABLE IF NOT EXISTS projections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    sport TEXT NOT NULL,
    event_id TEXT NOT NULL,
    model_version TEXT NOT NULL,
    proj_margin_home REAL,
    proj_total REAL,
    home_win_prob REAL,
    adjustments_json TEXT,
    notes_json TEXT
);

CREATE TABLE IF NOT EXISTS discrepancies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    detected_at TEXT NOT NULL,
    sport TEXT NOT NULL,
    event_id TEXT NOT NULL,
    book TEXT NOT NULL,
    market TEXT NOT NULL,
    side TEXT NOT NULL,
    model_value REAL,
    market_value REAL,
    edge REAL,
    price INTEGER,
    model_prob REAL,
    market_prob REAL,
    ev REAL,
    stake_fraction REAL,
    reason TEXT
);

CREATE TABLE IF NOT EXISTS alerts_sent (
    sport TEXT NOT NULL,
    event_id TEXT NOT NULL,
    market TEXT NOT NULL,
    side TEXT NOT NULL,
    tier TEXT NOT NULL,
    market_value REAL,
    prob_edge REAL,
    ev REAL,
    sent_at TEXT NOT NULL,
    PRIMARY KEY (sport, event_id, market, side)
);

CREATE TABLE IF NOT EXISTS context_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    captured_at TEXT NOT NULL,
    sport TEXT NOT NULL,
    event_id TEXT NOT NULL,
    injuries_json TEXT,
    weather_json TEXT
);

CREATE TABLE IF NOT EXISTS odds_api_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    logged_at TEXT NOT NULL,
    sport TEXT,
    status INTEGER,
    requests_remaining TEXT,
    requests_used TEXT,
    last_cost TEXT,
    cached INTEGER DEFAULT 0,
    note TEXT
);
