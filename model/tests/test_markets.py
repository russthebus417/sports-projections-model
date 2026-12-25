"""Unit tests for odds, devigging, discrete distributions, Kelly caps, alert tiers, storage, and MLB."""
from __future__ import annotations

import tempfile
from datetime import datetime, timezone
from pathlib import Path

import tests.prior_weights  # noqa: F401
from data.types import Game, MarketLine, TeamSide
from markets import kelly
from markets.discrepancy import Discrepancy, find_discrepancies
from markets.odds import (
    american_to_decimal,
    american_to_prob,
    decimal_to_american,
    devig_two_way,
    devig_with_crosscheck,
    logit_consensus,
)
from models.base import GameContext, Projection
from models.distributions import (
    mlb_game_distribution,
    nba_margin_pmf,
    nfl_margin_pmf,
    nhl_game_distribution,
    settle_spread,
    settle_total,
    nfl_total_pmf,
)
from models.mlb import MLBEngine
from storage import db


def approx(a, b, tol=1e-4):
    assert abs(a - b) <= tol, f"{a} != {b} (tol {tol})"


def test_odds_and_devig():
    approx(american_to_decimal(-110), 1.90909, 1e-4)
    approx(american_to_decimal(150), 2.5)
    approx(decimal_to_american(2.5), 150)
    approx(decimal_to_american(1.5), -200)
    for m in ("multiplicative", "additive", "power", "shin"):
        a, b = devig_two_way(-150, 130, m)
        approx(a + b, 1.0, 1e-6)
        assert a > b
    pm, _ = devig_two_way(-400, 320, "multiplicative")
    pp, _ = devig_two_way(-400, 320, "power")
    assert pp > pm
    xc = devig_with_crosscheck(-110, -110)
    approx(xc["p_a"], 0.5, 1e-6)
    assert not xc["method_sensitive"]
    cons = logit_consensus([
        {"book": "Pinnacle", "prob": 0.55, "age_minutes": 2},
        {"book": "DraftKings", "prob": 0.57, "age_minutes": 10},
    ])
    assert 0.55 < cons["prob"] < 0.57
    assert not cons["low_consensus_quality"]


def test_distributions():
    # NFL key-number hybrid preserves mean & elevates 3 and 7
    pmf = nfl_margin_pmf(3.0)
    approx(sum(pmf.values()), 1.0, 1e-8)
    approx(sum(k * p for k, p in pmf.items()), 3.0, 1e-5)
    w, pu, l = settle_spread(pmf, -3.0)
    approx(w + pu + l, 1.0, 1e-9)
    assert pu > 0.04  # meaningful push mass at key number 3

    # NBA zero-margin removed & mean restored
    npmf = nba_margin_pmf(4.5)
    assert npmf[0] == 0.0
    approx(sum(k * p for k, p in npmf.items()), 4.5, 1e-5)

    # NHL NB + empty net + OT/SO
    nhl_d = nhl_game_distribution(3.1, 2.7)
    approx(sum(nhl_d["margin_pmf"].values()), 1.0, 1e-8)
    assert 0.5 < nhl_d["ml_home"] < 0.65

    # MLB NB + Manfred extra innings
    mlb_d = mlb_game_distribution(4.6, 4.1)
    approx(sum(mlb_d["margin_pmf"].values()), 1.0, 1e-8)
    assert 0.5 < mlb_d["ml_home"] < 0.65


def test_kelly_and_caps():
    approx(kelly.kelly_fraction(0.55, 100), 0.10)
    assert kelly.stake_fraction(0.55, 100) == 0.01  # 1% per-bet cap
    assert kelly.stake_fraction(0.45, -110) == 0.0
    approx(kelly.expected_value(0.5, 100), 0.0)
    # Push-aware Kelly
    ev_p = kelly.expected_value_push(0.50, 0.42, -110)
    assert ev_p > 0.03
    fk = kelly.kelly_fraction_push(0.50, 0.42, -110)
    assert 0.03 < fk < 0.05
    # Slate caps: 2 correlated bets on same game capped at 1.5%
    d1 = Discrepancy("nfl", "1", "A@B", "DK", "spread", "B", -7, -3, 4, -110, 0.6, 0.5, 0.05, 0.01, "r", tier="strong")
    d2 = Discrepancy("nfl", "1", "A@B", "DK", "moneyline", "B", 0.7, 0.6, 0.1, -150, 0.7, 0.6, 0.05, 0.01, "r", tier="strong")
    d3 = Discrepancy("nfl", "2", "C@D", "DK", "spread", "D", -15, -3, 12, -110, 0.8, 0.5, 0.20, 0.01, "r", tier="suspect")
    kelly.apply_slate_caps([d1, d2, d3])
    approx(d1.stake_fraction + d2.stake_fraction, 0.015, 1e-3)
    assert d3.stake_fraction == 0.0


def _game():
    return Game("nfl", "1", datetime(2026, 12, 25, 18, tzinfo=timezone.utc),
                TeamSide("3", "CHI", "Chicago Bears"), TeamSide("9", "GB", "Green Bay Packers"),
                "STATUS_SCHEDULED",
                lines=[
                    MarketLine("Pinnacle", spread_home=-3.5, spread_home_price=-105, spread_away_price=-115,
                               total=47.5, over_price=-110, under_price=-110, ml_home=-180, ml_away=155),
                    MarketLine("DraftKings", spread_home=-3.5, spread_home_price=-103, spread_away_price=-117,
                               total=47.5, over_price=-114, under_price=-105, ml_home=-181, ml_away=152),
                ])


def test_discrepancy_tiers_and_sanity_cap():
    g = _game()
    assert find_discrepancies(g, Projection("nfl", "1", "placeholder")) == []
    # Moderate edge with 2 books -> should trigger watch/actionable
    proj = Projection("nfl", "1", "test", proj_margin_home=10.0, proj_total=38.0, home_win_prob=0.80)
    ds = find_discrepancies(g, proj, apply_caps=True)
    kinds = {(d.market, d.side) for d in ds}
    assert ("spread", "CHI") in kinds, kinds
    assert ("total", "under") in kinds, kinds
    # Extreme edge without market anchor -> quarantined as suspect
    extreme = Projection("nfl", "1", "test", proj_margin_home=30.0, proj_total=15.0, home_win_prob=0.98)
    ds_ext = find_discrepancies(g, extreme, use_market_anchor=False)
    assert any(d.tier == "suspect" and d.stake_fraction == 0.0 for d in ds_ext), ds_ext


def test_storage_and_dedupe():
    with tempfile.TemporaryDirectory() as td:
        con = db.connect(Path(td) / "t.sqlite")
        g = _game()
        db.upsert_game(con, g)
        db.save_market_snapshot(con, g, g.lines[0])
        d = Discrepancy("nfl", "1", "GB @ CHI", "DK", "spread", "CHI", -6.0, -3.5, 2.5, -105, 0.56, 0.51, 0.04, 0.008, "r",
                        tier="actionable", prob_edge=0.05)
        assert db.should_alert_and_record(con, d) is True
        assert db.should_alert_and_record(con, d) is False  # deduped
        d.tier = "strong"
        assert db.should_alert_and_record(con, d) is True   # tier upgrade re-alerts
        con.commit()
        assert con.execute("SELECT COUNT(*) FROM market_snapshots").fetchone()[0] == 1


def test_mlb_sept_2026():
    eng = MLBEngine(season=2026)
    g = Game("mlb", "sept_test", datetime(2026, 9, 25, 23, 10, tzinfo=timezone.utc),
             TeamSide("111", "BOS", "Boston Red Sox"), TeamSide("112", "CHC", "Chicago Cubs"),
             "STATUS_FINAL")
    ctx = GameContext(weather={"venue": "Fenway Park", "roof": "open", "indoor": False,
                               "temperature_2m": 76.0, "wind_speed_10m": 12.0, "wind_direction_10m": 225.0,
                               "precipitation": 0.0})
    p = eng.project(g, ctx)
    assert p.is_ready
    assert 6.5 < p.proj_total < 13.5, p.proj_total
    assert 0.30 < p.home_win_prob < 0.70, p.home_win_prob


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
    print("ALL TESTS PASSED")
