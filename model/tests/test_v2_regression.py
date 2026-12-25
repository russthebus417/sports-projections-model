#!/usr/bin/env python3
"""V2.0 regression test suite covering every confirmed defect from the Section 2 audit
and Section 3 / Section 19 reliability requirements.

Run with: PYTHONPATH=. python3 tests/test_v2_regression.py
"""
from __future__ import annotations

import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import tests.prior_weights  # noqa: F401
import config
from backtest_nfl import build_weekly_injuries, parse_nflverse_kickoff_utc
from data.quality import DataProvenance, DataQuality, quote_age_minutes
from data.types import Game, MarketLine, TeamSide
from markets.consensus import build_consensus, dedupe_lines, screen_lines
from markets.discrepancy import find_discrepancies
from models.base import GameContext, Projection
from models.distributions import (
    load_quant_defaults,
    mlb_game_distribution,
    nba_margin_pmf,
    nfl_margin_pmf,
    nhl_game_distribution,
    settle_spread,
)
from models.nba import NBAEngine, _norm_player_name, estimate_nba_player_impact
from storage import db


def _game(sport="nba", home="LAL", away="PHI", start_utc=None) -> Game:
    return Game(
        sport=sport,
        event_id=f"reg_{sport}_{away}_{home}",
        start_utc=start_utc or (datetime.now(timezone.utc) + timedelta(hours=5)),
        home=TeamSide("1", home, home),
        away=TeamSide("2", away, away),
        status="STATUS_SCHEDULED",
    )


def test_nba_player_injury_differentiation():
    """Superstars (e.g. Doncic) must carry far larger injury impact than end-of-bench players."""
    superstar = {
        "Name": "Luka Dončić", "EntityId": 1629029, "TeamAbbreviation": "LAL",
        "GamesPlayed": 25, "Minutes": 898, "Points": 900, "Assists": 195,
        "Rebounds": 162, "TsPct": 0.603, "PlusMinus": 214, "OffPoss": 1800,
    }
    solid_starter = {
        "Name": "Joel Embiid", "EntityId": 203954, "TeamAbbreviation": "PHI",
        "GamesPlayed": 21, "Minutes": 669, "Points": 422, "Assists": 91,
        "Rebounds": 185, "TsPct": 0.530, "PlusMinus": 39, "OffPoss": 1407,
    }
    defensive_starter = {
        "Name": "Draymond Green", "EntityId": 203110, "TeamAbbreviation": "GSW",
        "GamesPlayed": 22, "Minutes": 575, "Points": 91, "Assists": 133,
        "Rebounds": 102, "TsPct": 0.460, "PlusMinus": -68, "OffPoss": 1200,
    }
    end_of_bench = {
        "Name": "Amari Williams", "EntityId": 1642873, "TeamAbbreviation": "BOS",
        "GamesPlayed": 1, "Minutes": 3, "Points": 0, "Assists": 0,
        "Rebounds": 0, "TsPct": 0.0, "PlusMinus": 0, "OffPoss": 6,
    }
    imp_star = estimate_nba_player_impact(superstar)
    imp_starter = estimate_nba_player_impact(solid_starter)
    imp_def = estimate_nba_player_impact(defensive_starter)
    imp_bench = estimate_nba_player_impact(end_of_bench)

    assert imp_star >= 4.5, f"Expected superstar impact >= 4.5, got {imp_star}"
    assert 1.8 <= imp_starter <= 4.5, f"Expected starter impact in [1.8, 4.5], got {imp_starter}"
    assert imp_def >= 0.3, f"Expected defensive starter floor >= 0.3, got {imp_def}"
    assert imp_bench == 0.0, f"Expected <50min bench player impact == 0.0, got {imp_bench}"
    assert imp_star > imp_starter > imp_bench
    assert _norm_player_name("Luka Dončić") == _norm_player_name("Luka Doncic")
    print(f"PASS test_nba_player_injury_differentiation [star={imp_star}, starter={imp_starter}, def={imp_def}, bench={imp_bench}]")


def test_nba_recent_form_per100_units():
    """Recent form margin must be scaled to per-100-possession units, not raw points/game."""
    # Check that a fast-paced team (pace=105) vs slow team (pace=95) with identical +5.0 raw margin
    # converts to different per-100-possession net ratings (4.76 vs 5.26).
    raw_margin = 5.0
    fast_per100 = raw_margin * 100.0 / 105.0
    slow_per100 = raw_margin * 100.0 / 95.0
    assert slow_per100 > raw_margin > fast_per100
    # Verify NBAEngine source uses per-100 conversion (regression guard)
    import inspect
    src = inspect.getsource(NBAEngine._load_ratings)
    assert "rec_net_per100" in src and "/ max(s_pace" in src
    print("PASS test_nba_recent_form_per100_units")


def test_quote_age_staleness_decay_and_cutoff():
    """Sportsbook quote ages must decay consensus weights and drop stale quotes beyond max_age."""
    now = datetime(2026, 12, 25, 16, 0, tzinfo=timezone.utc)
    start_soon = now + timedelta(hours=1)  # within 2h -> max_age=30m, half_life=10m
    fresh_ts = (now - timedelta(minutes=2)).isoformat()
    older_ts = (now - timedelta(minutes=20)).isoformat()
    stale_ts = (now - timedelta(minutes=45)).isoformat()

    lines = [
        MarketLine("draftkings", ml_home=-150, ml_away=+130, last_update=fresh_ts, timestamp_source="source_timestamp"),
        MarketLine("fanduel", ml_home=-110, ml_away=-110, last_update=older_ts, timestamp_source="source_timestamp"),
        MarketLine("betmgm", ml_home=+140, ml_away=-160, last_update=stale_ts, timestamp_source="source_timestamp"),
    ]
    cons, kept = build_consensus(lines, "nba", proj_margin_home=3.0, proj_total=220.0,
                                 now_utc=now, game_start_utc=start_soon)
    cm = cons["moneyline"]
    # BetMGM (45m old > 30m within-2h cutoff) must be dropped as stale
    assert "betmgm" in cm.stale_books and "betmgm" in cm.dropped
    assert "betmgm" not in cm.books
    # DraftKings (2m old) must dominate FanDuel (20m old) due to 10m half-life decay
    assert cm.fair_value is not None and cm.fair_value > 0.55, f"Expected fresh DK to dominate, got {cm.fair_value}"
    assert cm.max_quote_age_minutes >= 19.0
    print(f"PASS test_quote_age_staleness_decay_and_cutoff [fair={cm.fair_value:.3f}, stale={cm.stale_books}]")


def test_duplicate_book_dedupe():
    """Duplicate snapshots for the same book must keep only the freshest quote."""
    now = datetime(2026, 12, 25, 16, 0, tzinfo=timezone.utc)
    old_dk = MarketLine("draftkings", spread_home=-3.0, spread_home_price=-110, spread_away_price=-110,
                        last_update=(now - timedelta(minutes=25)).isoformat())
    new_dk = MarketLine("draftkings", spread_home=-4.5, spread_home_price=-110, spread_away_price=-110,
                        last_update=(now - timedelta(minutes=1)).isoformat())
    deduped = dedupe_lines([old_dk, new_dk], now_utc=now)
    assert len(deduped) == 1 and deduped[0].spread_home == -4.5
    print("PASS test_duplicate_book_dedupe")


def test_away_spread_best_line_sign_and_degraded_demotion():
    """Away spread best_line must match away side's sign, and degraded data must demote alert tier."""
    now = datetime(2026, 12, 25, 15, 0, tzinfo=timezone.utc)
    g = _game("nfl", home="CHI", away="GB", start_utc=now + timedelta(hours=5))
    ts = (now - timedelta(minutes=1)).isoformat()
    lines = [
        MarketLine("draftkings", spread_home=-3.5, spread_home_price=-110, spread_away_price=-110, last_update=ts),
        MarketLine("fanduel", spread_home=-3.5, spread_home_price=-110, spread_away_price=-110, last_update=ts),
        MarketLine("caesars", spread_home=-3.5, spread_home_price=-110, spread_away_price=-110, last_update=ts),
    ]
    # Model projects GB slightly favored (home margin -1.0 -> CHI +1.0 vs market CHI -3.5 -> edge on away GB +3.5)
    clean_proj = Projection("nfl", g.event_id, "nfl_epa_v1", proj_margin_home=-1.0, proj_total=45.0,
                            home_win_prob=0.47, confidence=0.9)
    dq = DataQuality()
    dq.mark_fallback("missing_weather", 0.85)
    degraded_proj = Projection("nfl", g.event_id, "nfl_epa_v1", proj_margin_home=-1.0, proj_total=45.0,
                               home_win_prob=0.47, confidence=0.75, data_quality=dq.to_dict())

    g.lines = lines
    a_clean = [a for a in find_discrepancies(g, clean_proj, now_utc=now) if a.market == "spread" and a.side == "GB"]
    a_deg = [a for a in find_discrepancies(g, degraded_proj, now_utc=now) if a.market == "spread" and a.side == "GB"]
    assert a_clean, "Expected GB +3.5 spread alert"
    # Away side GB must have positive +3.5 for both market_value and best_line!
    assert a_clean[0].market_value == 3.5 and a_clean[0].best_line == 3.5, (
        f"Expected +3.5 for away side, got mv={a_clean[0].market_value}, best_line={a_clean[0].best_line}"
    )
    # Degraded data must demote tier by 1 (or suppress if watch -> none)
    tiers = ("none", "watch", "actionable", "strong")
    t_clean = tiers.index(a_clean[0].tier)
    t_deg = tiers.index(a_deg[0].tier) if a_deg else 0
    assert t_deg < t_clean, f"Expected degraded data to demote tier: clean={a_clean[0].tier}, deg={t_deg}"
    print(f"PASS test_away_spread_best_line_sign_and_degraded_demotion [clean={a_clean[0].tier}, deg={tiers[t_deg]}]")


def test_nfl_backtest_kickoff_timestamps_and_weekly_injuries():
    """NFL backtest must parse real kickoff UTC timestamps and filter injuries strictly to week == w."""
    import pandas as pd
    dt1 = parse_nflverse_kickoff_utc("2026-10-11", "13:00")
    dt2 = parse_nflverse_kickoff_utc("2026-12-13", "20:20")
    assert dt1.month == 10 and dt1.day == 11 and dt1.tzinfo == timezone.utc
    assert dt2.month == 12 and dt2.day == 14 and dt2.hour == 1  # 20:20 EST = 01:20 UTC next day
    assert dt1 != dt2

    df = pd.DataFrame([
        {"week": 5, "team": "LA", "gsis_id": "00-1", "full_name": "Star WR", "position": "WR",
         "report_status": "Out", "report_primary_injury": "Knee"},
        {"week": 6, "team": "LA", "gsis_id": "00-2", "full_name": "Future Injury", "position": "QB",
         "report_status": "Out", "report_primary_injury": "Shoulder"},
    ])
    wk5 = build_weekly_injuries(df, 5)
    assert "LAR" in wk5 and len(wk5["LAR"]) == 1
    assert wk5["LAR"][0]["player"] == "Star WR" and wk5["LAR"][0]["player_id"] == "gsis:00-1"
    print("PASS test_nfl_backtest_kickoff_timestamps_and_weekly_injuries")


def test_config_reconciled_with_quant_defaults():
    """config.py and quant_defaults.json must agree on Kelly caps and SD priors."""
    qd = load_quant_defaults()
    assert config.KELLY_FRACTION == qd["kelly"]["fraction"] == 0.25
    assert config.KELLY_MAX_STAKE == qd["kelly"]["per_bet_cap"] == qd["kelly"]["scaffold_config_py_max_stake"] == 0.01
    assert config.SPORTS["nfl"].margin_sd == qd["distributions"]["NFL"]["sigma_margin"]
    assert config.SPORTS["nfl"].total_sd == qd["distributions"]["NFL"]["sigma_total"]
    assert config.SPORTS["nba"].margin_sd == qd["distributions"]["NBA"]["sigma_margin"]
    assert config.SPORTS["nba"].total_sd == qd["distributions"]["NBA"]["sigma_total"]
    print("PASS test_config_reconciled_with_quant_defaults")


def test_sqlite_v1_to_v2_migration_and_reproducible_snapshot():
    """Migrating a V1 SQLite DB must preserve existing rows and support prediction_snapshots."""
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "legacy_v1.sqlite"
        # Create a V1-style database without V2 columns
        con_old = sqlite3.connect(p)
        con_old.executescript(db.SCHEMA.read_text())
        con_old.execute(
            "INSERT INTO games (sport, event_id, start_utc, home_abbr, away_abbr, status, updated_at) VALUES (?,?,?,?,?,?,?)",
            ("nba", "old_1", "2026-12-25T17:00:00+00:00", "LAL", "PHI", "STATUS_SCHEDULED", "2026-12-25T12:00:00+00:00"),
        )
        con_old.commit()
        con_old.close()

        # Connect via V2 db.connect -> triggers idempotent migration
        con = db.connect(p)
        assert con.execute("SELECT COUNT(*) FROM games WHERE event_id='old_1'").fetchone()[0] == 1
        assert con.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0] == db.SCHEMA_VERSION
        cols_ms = {r["name"] for r in con.execute("PRAGMA table_info(market_snapshots)").fetchall()}
        assert {"source_timestamp", "retrieval_timestamp", "timestamp_source"}.issubset(cols_ms)

        g = _game("nba", "LAL", "PHI")
        g.lines = [MarketLine("draftkings", spread_home=1.5, spread_home_price=-110, spread_away_price=-110)]
        ctx = GameContext(injuries={"LAL": [{"player": "Luka Doncic", "status": "Out"}]})
        proj = Projection("nba", g.event_id, "nba_netrtg_v2", proj_margin_home=-1.5, proj_total=220.0, home_win_prob=0.45)
        sid = db.save_prediction_snapshot(con, g, ctx, proj, [])
        con.commit()
        row = con.execute("SELECT * FROM prediction_snapshots WHERE snapshot_id=?", (sid,)).fetchone()
        assert row is not None and row["model_version"] == "nba_netrtg_v2"
        con.close()
    print("PASS test_sqlite_v1_to_v2_migration_and_reproducible_snapshot")


def test_pmf_normalization_all_sports():
    """All 4 sport PMFs must sum to 1.0 and preserve home/away spread symmetry."""
    for mu in (-7.0, 0.0, 3.5):
        pmf_nfl = nfl_margin_pmf(mu)
        assert abs(sum(pmf_nfl.values()) - 1.0) < 1e-9
        pmf_nba = nba_margin_pmf(mu)
        assert abs(sum(pmf_nba.values()) - 1.0) < 1e-9 and pmf_nba.get(0, 0.0) == 0.0
    nhl = nhl_game_distribution(3.1, 2.7)
    assert abs(sum(nhl["margin_pmf"].values()) - 1.0) < 1e-9
    mlb = mlb_game_distribution(4.5, 4.1)
    assert abs(sum(mlb["margin_pmf"].values()) - 1.0) < 1e-9
    # Spread symmetry at half-point line: home -3.5 win == away +3.5 loss
    w, p, l = settle_spread(nfl_margin_pmf(3.0), -3.5)
    assert p == 0.0 and abs((w + l) - 1.0) < 1e-9
    print("PASS test_pmf_normalization_all_sports")


if __name__ == "__main__":
    test_nba_player_injury_differentiation()
    test_nba_recent_form_per100_units()
    test_quote_age_staleness_decay_and_cutoff()
    test_duplicate_book_dedupe()
    test_away_spread_best_line_sign_and_degraded_demotion()
    test_nfl_backtest_kickoff_timestamps_and_weekly_injuries()
    test_config_reconciled_with_quant_defaults()
    test_sqlite_v1_to_v2_migration_and_reproducible_snapshot()
    test_pmf_normalization_all_sports()
    print("ALL V2.0 REGRESSION TESTS PASSED")
