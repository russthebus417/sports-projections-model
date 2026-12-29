"""Unit tests for multi-book providers, consensus, outlier screening and line shopping."""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import tests.prior_weights  # noqa: F401
from data import odds_api
from data.books import canonical_book
from data.multibook_free import parse_games
from data.types import Game, MarketLine, TeamSide
from markets.consensus import build_consensus, implied_margin, screen_lines
from markets.discrepancy import find_discrepancies
from models.base import Projection
from storage import db


def approx(a, b, tol=1e-4):
    assert abs(a - b) <= tol, f"{a} != {b} (tol {tol})"


def _nba_game(lines):
    return Game("nba", "n1", datetime(2026, 12, 25, 17, tzinfo=timezone.utc),
                TeamSide("18", "NY", "New York Knicks"), TeamSide("24", "SA", "San Antonio Spurs"),
                "STATUS_SCHEDULED", lines=lines)


def _nba_lines(with_bad_mgm=True, pinnacle=False):
    lines = [
        MarketLine("draftkings", spread_home=5.5, spread_home_price=-118, spread_away_price=-102,
                   total=213.5, over_price=-107, under_price=-113, ml_home=170, ml_away=-204),
        MarketLine("fanduel", spread_home=5.5, spread_home_price=-115, spread_away_price=-105,
                   total=213.5, over_price=-106, under_price=-114, ml_home=180, ml_away=-215),
        MarketLine("williamhill_us", spread_home=5.5, spread_home_price=-114, spread_away_price=-106,
                   total=213.5, over_price=-102, under_price=-118, ml_home=180, ml_away=-215),
    ]
    if with_bad_mgm:  # stale BetMGM quote observed on Action Network, Dec 25 2026
        lines.append(MarketLine("betmgm", spread_home=15.5, spread_home_price=-550, spread_away_price=360,
                                total=213.5, over_price=-108, under_price=-110, ml_home=-115, ml_away=-105))
    if pinnacle:
        lines.append(MarketLine("pinnacle", spread_home=5.5, spread_home_price=-110, spread_away_price=-108,
                                total=213.5, over_price=-105, under_price=-113, ml_home=176, ml_away=-206))
    return lines


def test_book_aliases():
    assert canonical_book("DraftKings") == "draftkings"
    assert canonical_book("Caesars") == "williamhill_us"
    assert canonical_book("BetOnline.ag") == "betonlineag"
    assert canonical_book("BetMGM") == "betmgm"


def test_outlier_screen_drops_stale_betmgm():
    kept, dropped = screen_lines(_nba_lines(), "nba")
    assert dropped["spread"] == ["betmgm"], dropped
    assert dropped["moneyline"] == ["betmgm"], dropped
    assert dropped["total"] == [], dropped
    assert "betmgm" in [ln.book for ln in kept["total"]]


def test_consensus_weights_and_quality():
    lines = _nba_lines(with_bad_mgm=False)
    cons, _ = build_consensus(lines, "nba", proj_margin_home=-6.0, proj_total=212.0)
    sp = cons["spread"]
    assert sp.n_books == 3 and not sp.low_quality
    # fair home margin near -5.5 (home underdog)
    assert -6.5 < sp.fair_value < -4.5, sp.fair_value
    assert 211 < cons["total"].fair_value < 216

    # Pinnacle alone lifts the low-consensus demotion; a single retail book does not
    cons1, _ = build_consensus([MarketLine("pinnacle", ml_home=170, ml_away=-204)], "nba",
                               proj_margin_home=-6.0, proj_total=212.0)
    assert cons1["moneyline"].pinnacle and not cons1["moneyline"].low_quality
    cons2, _ = build_consensus([MarketLine("draftkings", ml_home=170, ml_away=-204)], "nba",
                               proj_margin_home=-6.0, proj_total=212.0)
    assert cons2["moneyline"].low_quality
    cons3, _ = build_consensus(lines[:2], "nba", proj_margin_home=-6.0, proj_total=212.0)
    assert cons3["moneyline"].n_books == 2 and cons3["moneyline"].low_quality

    # Weighting: moving Pinnacle moves consensus more than moving BetMGM
    base = [MarketLine("draftkings", ml_home=-110, ml_away=-110), MarketLine("fanduel", ml_home=-110, ml_away=-110)]
    pin = build_consensus(base + [MarketLine("pinnacle", ml_home=-150, ml_away=130)], "nba",
                          proj_margin_home=0, proj_total=220)[0]["moneyline"].fair_value
    mgm = build_consensus(base + [MarketLine("betmgm", ml_home=-150, ml_away=130)], "nba",
                          proj_margin_home=0, proj_total=220)[0]["moneyline"].fair_value
    assert pin > mgm > 0.5, (pin, mgm)

    # Implied margin inversion round trip: -110/-110 at home -3 implies ~+3 margin
    approx(implied_margin("nfl", -3.0, 0.5, 44.0), 3.0, 0.2)  # key-number-3 push mass shifts it slightly


def test_line_shopping_best_book():
    lines = _nba_lines()
    # Make FanDuel clearly best for NY moneyline
    lines[1].ml_home = 200
    g = _nba_game(lines)
    proj = Projection("nba", "n1", "test", proj_margin_home=-1.0, proj_total=213.5, home_win_prob=0.47)
    ds = find_discrepancies(g, proj)
    ml = [d for d in ds if d.market == "moneyline" and d.side == "NY"]
    assert ml, [(d.market, d.side) for d in ds]
    d = ml[0]
    assert d.book == "fanduel", d.book
    assert d.price == 200
    assert "betmgm" in d.dropped_books
    assert d.n_books == 3 and not d.low_consensus_quality
    assert all(q["book"] != "betmgm" for q in d.all_quotes)
    # stale BetMGM spread must never be shopped
    for d in ds:
        if d.market == "spread":
            assert d.book != "betmgm" and abs(d.market_value) < 10

    # Different spread numbers: a book offering NY +6.5 should beat +5.5 for NY
    lines2 = _nba_lines(with_bad_mgm=False)
    lines2.append(MarketLine("betmgm", spread_home=6.5, spread_home_price=-110, spread_away_price=-110,
                             total=213.5, over_price=-110, under_price=-110, ml_home=175, ml_away=-210))
    g2 = _nba_game(lines2)
    proj2 = Projection("nba", "n1", "test", proj_margin_home=-2.0, proj_total=213.5, home_win_prob=0.42)
    ds2 = find_discrepancies(g2, proj2)
    ny = [d for d in ds2 if d.market == "spread" and d.side == "NY"]
    assert ny and ny[0].book == "betmgm" and ny[0].market_value == 6.5, [(d.side, d.book, d.market_value) for d in ds2]


def test_pinnacle_not_shopped():
    lines = _nba_lines(with_bad_mgm=False, pinnacle=True)
    lines[-1].ml_home = 230  # best price, but Pinnacle is benchmark only
    g = _nba_game(lines)
    proj = Projection("nba", "n1", "test", proj_margin_home=-1.0, proj_total=213.5, home_win_prob=0.47)
    ds = find_discrepancies(g, proj)
    for d in ds:
        assert d.book != "pinnacle", d
    ml = [d for d in ds if d.market == "moneyline" and d.side == "NY"]
    assert ml and "pinnacle" in ml[0].consensus_books


ODDS_API_SAMPLE = [{
    "id": "abc", "sport_key": "basketball_nba", "commence_time": "2026-12-26T01:00:00Z",
    "home_team": "Los Angeles Lakers", "away_team": "Philadelphia 76ers",
    "bookmakers": [
        {"key": "pinnacle", "title": "Pinnacle", "last_update": "2026-12-25T12:00:00Z", "markets": [
            {"key": "h2h", "outcomes": [{"name": "Los Angeles Lakers", "price": -105}, {"name": "Philadelphia 76ers", "price": -113}]},
            {"key": "spreads", "outcomes": [{"name": "Los Angeles Lakers", "price": -108, "point": 1.5},
                                            {"name": "Philadelphia 76ers", "price": -110, "point": -1.5}]},
            {"key": "totals", "outcomes": [{"name": "Over", "price": -104, "point": 220.0},
                                           {"name": "Under", "price": -114, "point": 220.0}]},
        ]},
        {"key": "williamhill_us", "title": "Caesars", "markets": [
            {"key": "h2h", "outcomes": [{"name": "Philadelphia 76ers", "price": -110}, {"name": "Los Angeles Lakers", "price": -108}]},
        ]},
    ],
}]


def test_odds_api_parse_cost_and_missing_key():
    ev = odds_api.parse_event(ODDS_API_SAMPLE[0])
    pin = next(l for l in ev["lines"] if l.book == "pinnacle")
    assert pin.spread_home == 1.5 and pin.spread_home_price == -108 and pin.spread_away_price == -110
    assert pin.total == 220.0 and pin.over_price == -104 and pin.under_price == -114
    assert pin.ml_home == -105 and pin.ml_away == -113
    cz = next(l for l in ev["lines"] if l.book == "williamhill_us")
    assert cz.ml_home == -108 and cz.ml_away == -110
    assert odds_api.estimate_cost() == 3            # 3 markets x ceil(6/10) region
    assert odds_api.estimate_cost(bookmakers=None, regions="us,eu") == 6
    saved = os.environ.pop("ODDS_API_KEY", None)
    try:
        events, meta = odds_api.fetch_sport_odds("nba")
        assert events is None and "ODDS_API_KEY" in meta["error"]
    finally:
        if saved is not None:
            os.environ["ODDS_API_KEY"] = saved


def test_actionnetwork_parse():
    sample = {"games": [{
        "id": 1, "start_time": "2026-12-25T17:00:00.000Z", "home_team_id": 10, "away_team_id": 20,
        "teams": [{"id": 10, "abbr": "NYK", "full_name": "New York Knicks"},
                  {"id": 20, "abbr": "SAS", "full_name": "San Antonio Spurs"}],
        "markets": {
            "68": {"event": {
                "spread": [{"side": "away", "team_id": 20, "value": -5.5, "odds": -102},
                           {"side": "home", "team_id": 10, "value": 5.5, "odds": -118}],
                "moneyline": [{"side": "home", "team_id": 10, "odds": 170}, {"side": "away", "team_id": 20, "odds": -204}],
                "total": [{"side": "over", "value": 213.5, "odds": -107}, {"side": "under", "value": 213.5, "odds": -113}],
            }},
            "30": {"event": {"spread": [{"side": "home", "team_id": 10, "value": 1.5, "odds": -110}]}},
        },
    }]}
    games = parse_games(sample)
    assert len(games) == 1
    ln = games[0]["lines"][0]
    assert ln.book == "draftkings" and ln.spread_home == 5.5 and ln.spread_away_price == -102
    assert ln.ml_home == 170 and ln.ml_away == -204 and ln.total == 213.5 and ln.under_price == -113
    assert ln.open_spread_home == 1.5


def test_swapped_moneyline_is_dropped():
    two = lambda h, a, v=None: [{"side": "home", "team_id": 10, "odds": h, **({"value": v} if v else {})}, {"side": "away", "team_id": 20, "odds": a, **({"value": -v} if v else {})}]
    sample = {"games": [{"id": 1, "start_time": "2026-12-29T23:00:00.000Z", "home_team_id": 10, "away_team_id": 20, "teams": [{"id": 10, "abbr": "SC"}, {"id": 20, "abbr": "SCST"}],
        "markets": {"69": {"event": {"spread": two(-110, -110, -25.5), "moneyline": two(-20000, 2400)}}, "75": {"event": {"moneyline": two(2800, -8000), "total": [{"side": "over", "value": 142.5, "odds": -110}, {"side": "under", "value": 142.5, "odds": -110}]}}}}]}
    lines = {ln.book: ln for ln in parse_games(sample, sport="ncaab")[0]["lines"]}
    assert lines["fanduel"].ml_home == -20000 and lines["betmgm"].ml_home is None and lines["betmgm"].total == 142.5 and "moneyline" in lines["betmgm"].quarantined_markets


def test_usage_log_table():
    with tempfile.TemporaryDirectory() as td:
        con = db.connect(Path(td) / "t.sqlite")
        db.log_odds_api_usage(con, sport="nba", status=200, remaining="497", used="3", last_cost="3", cached=False)
        con.commit()
        row = db.latest_odds_api_usage(con)
        assert row["requests_remaining"] == "497" and row["last_cost"] == "3"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
    print("ALL MULTIBOOK TESTS PASSED")
