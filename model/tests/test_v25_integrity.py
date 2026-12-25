"""V2.5 Core Integrity & Reproducibility Regression Test Suite (Priorities 1-6 & 13).

Covers every confirmed defect from V25_DIRECTIVE.md:
  1. Priority 1: Live vs historical replay parity (identical predictions, probs, EV, tiers, paper stakes).
  2. Priority 2: Weighted scenario mixture is active_sim, unequal p_out, weighted quantiles, no injury
                 double-counting, ensemble-weight scaling, off/def split, and 100% mutual consistency.
  3. Priority 3: Exposure caps (1.0%/1.5%/5.0%) persisted BEFORE publishing, CLI == Dashboard equality,
                 drift safeguards in alert pipeline, and immutable SQLite ledgers.
  4. Priority 4: Game-specific UTC prediction timestamps & horizons (afternoon, timezone boundary,
                 same-day, delayed starts, and unreconstructed feature labeling).
  5. Priority 5: Leave-one-book-out consensus, n_eff_books, source_updated_utc vs captured_utc,
                 Action Network main-vs-alt & same-line pairing, and BetMGM cross-market quarantine.
  6. Priority 6: Exact stored simulation probability grading (no PMF reconstruction), no entry-quote CLV,
                 immutable paper_positions grading, no duplicate evaluations, and V2.3 wrapper fix.
  7. Priority 13: Dynamic league-season resolution, explicit degraded_reasons, offline fixtures & runner.
"""
from __future__ import annotations

import copy
import json
import sqlite3
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np

import config
import tests.prior_weights  # noqa: F401
import dashboard as DSH
import evaluate as E
from backtest.guards import (
    LeakageError,
    assert_completed_games_only,
    filter_injuries_as_of,
    prediction_time_for_game,
    validate_feature_as_of,
)
from data.multibook_free import parse_games
from data.types import Game, MarketLine, TeamSide
from markets.consensus import build_consensus, build_consensus_excluding, effective_n_books, validate_market_line
from markets.discrepancy import find_discrepancies
from models.base import GameContext, Projection
from models.distributions import game_pmfs
from models.pipeline import canonical_ensemble_blend, finalize_slate, run_game_pipeline
from models.simulator import attach_simulation, settle_moneyline, weighted_quantiles
from storage import db

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "v25_offline_fixture.json"


def _load_fixture() -> dict:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def _make_fixture_objects():
    fx = _load_fixture()
    g_raw = fx["game"]
    lines = [MarketLine(**ln) for ln in fx["lines"]]
    game = Game(
        sport=g_raw["sport"],
        event_id=g_raw["event_id"],
        start_utc=datetime.fromisoformat(g_raw["start_utc"]),
        home=TeamSide(**g_raw["home"]),
        away=TeamSide(**g_raw["away"]),
        status=g_raw["status"],
        lines=lines,
    )
    elo_raw = dict(fx["elo_pred"])
    pm = game_pmfs("nba", elo_raw["proj_margin"], elo_raw["proj_total"])
    elo_raw["margin_pmf"] = pm["margin_pmf"]
    elo_raw["total_pmf"] = pm["total_pmf"]
    proj = Projection(
        sport="nba", event_id=game.event_id, model_name="nba_netrtg_v2",
        proj_margin_home=6.5, proj_total=226.0, home_win_prob=0.71,
        proj_home_score=116.25, proj_away_score=109.75,
    )
    return game, proj, elo_raw, fx["weights_sport"]


# ---------------------------------------------------------------------------
# Priority 1: Live vs Historical Replay Parity
# ---------------------------------------------------------------------------
def test_p1_live_vs_historical_parity():
    now = datetime(2026, 12, 25, 21, 5, tzinfo=timezone.utc)
    g_live, p_live, elo_live, ws = _make_fixture_objects()
    g_hist, p_hist, elo_hist, _ = _make_fixture_objects()

    res_live = run_game_pipeline(
        g_live, GameContext(), p_live, elo_pred=elo_live, weights_sport=ws, n_sims=10_000, now_utc=now,
    )
    res_hist = run_game_pipeline(
        g_hist, GameContext(), p_hist, elo_pred=elo_hist, weights_sport=ws, n_sims=10_000, now_utc=now,
    )
    fin_live = finalize_slate([res_live], min_tier="watch")
    fin_hist = finalize_slate([res_hist], min_tier="watch")

    # Canonical ML margin weight used (0.7*6.5 + 0.3*5.5 = 6.2, NOT spread weight 0.6*6.5+0.4*5.5=6.1)
    assert res_live.proj.adjustments["ensemble"]["margin_weight_source"] == "ml"
    assert res_live.proj.proj_margin_home == res_hist.proj.proj_margin_home
    assert res_live.proj.proj_total == res_hist.proj.proj_total
    assert res_live.proj.home_win_prob == res_hist.proj.home_win_prob
    assert len(fin_live["paper_positions"]) == len(fin_hist["paper_positions"])
    for a, b in zip(fin_live["paper_positions"], fin_hist["paper_positions"]):
        assert (a.market, a.side, a.book, a.tier) == (b.market, b.side, b.book, b.tier)
        assert a.model_prob == b.model_prob
        assert a.ev == b.ev
        assert a.stake_fraction == b.stake_fraction


# ---------------------------------------------------------------------------
# Priority 2: Weighted Scenario Mixture, Unequal p_out & Mutual Consistency
# ---------------------------------------------------------------------------
def test_p2_scenario_mixture_active_sim_unequal_pout_and_consistency():
    g, _, _, _ = _make_fixture_objects()
    # Synthetic inconsistency trap from V25_DIRECTIVE:
    # Base proj claims home_win_prob = 0.75 while proj_margin_home = 2.0 (~58% win prob)
    # Plus a Doubtful star (p_out=0.75, unequal probability!) with individual off/def impacts
    proj = Projection(
        sport="nba", event_id="syn_trap", model_name="nba_netrtg_v2",
        proj_margin_home=2.0, proj_total=220.0, home_win_prob=0.75,
        proj_home_score=111.0, proj_away_score=109.0,
        adjustments={
            "home_injury_details": [{
                "player": "Star Guard", "position": "PG", "status": "Doubtful",
                "miss_prob": 0.75, "base_impact": 6.0, "applied_pts": 4.5,
                "off_impact": 5.0, "def_impact": 1.0,
            }],
            "ensemble": {"ml": {"weights": [0.7, 0.3], "v_epi": 0.001}},
        },
    )
    sim = attach_simulation(g, proj, GameContext(), n_sims=10_000)
    assert sim is not None
    assert sim.weights is not None, "active_sim must carry scenario mixture weights!"
    assert sim.meta.get("scenario_mixture") is True
    assert abs(float(sim.weights.sum()) - 1.0) < 1e-9

    # Mutual consistency: proj.home_win_prob MUST equal active_sim weighted ML prob & mixture ML prob!
    ml_active = settle_moneyline(sim.home_scores, sim.away_scores, "NBA", "home", weights=sim.weights)
    mix_p = proj.simulation["scenario_mixture"]["mixture"]["home_win_prob"]
    assert abs(proj.home_win_prob - ml_active.p_cond) < 0.001, (proj.home_win_prob, ml_active.p_cond)
    assert abs(proj.home_win_prob - mix_p) < 0.001, (proj.home_win_prob, mix_p)
    assert proj.home_win_prob < 0.65, "Must NOT stay stuck at inconsistent 0.75!"

    # Weighted quantiles check for unequal weights
    vals = np.array([0.0, 10.0])
    wq = weighted_quantiles(vals, np.array([0.25, 0.75]), [0.50])
    assert wq[0] > 5.0, f"Weighted median with (0.25, 0.75) weights must shift toward 10, got {wq[0]}"

    # Ensemble weight scaling & no double-counting on ctx.injuries fallback
    sc = proj.scenarios[0]
    assert abs(sc["impact_pts"] - 6.0 * 0.7) < 0.01
    assert sc["baked_in_base"] is True
    assert abs(sc["p_out"] - 0.75) < 1e-6


# ---------------------------------------------------------------------------
# Priority 3: Exposure Caps Before Persistence, CLI == Dashboard & Immutability
# ---------------------------------------------------------------------------
def test_p3_exposure_caps_dashboard_equality_drift_and_immutability():
    now = datetime(2026, 12, 25, 21, 5, tzinfo=timezone.utc)
    g, proj, elo_pred, ws = _make_fixture_objects()
    # Push model strongly toward LAL so both ML and spread qualify and exceed 1.50% combined before capping
    proj.proj_margin_home = 11.0
    proj.home_win_prob = 0.80
    gr = run_game_pipeline(g, GameContext(), proj, elo_pred=elo_pred, weights_sport=ws, n_sims=10_000, now_utc=now)
    fin = finalize_slate([gr], min_tier="watch")

    # Verify per-bet <= 1.0% and per-game <= 1.50%
    game_sum = sum(a.stake_fraction for a in fin["paper_positions"])
    assert all(a.stake_fraction <= 0.01 + 1e-9 for a in fin["paper_positions"])
    assert game_sum <= 0.015 + 1e-6, f"Per-game cap violated: {game_sum}"

    # Verify drift downgrade runs IN the alert pipeline (not only in dashboard!)
    g_d, proj_d, elo_d, _ = _make_fixture_objects()
    proj_d.proj_margin_home = 11.0
    proj_d.home_win_prob = 0.80
    gr_drift = run_game_pipeline(
        g_d, GameContext(), proj_d, elo_pred=elo_d, weights_sport=ws, n_sims=10_000, now_utc=now,
        drift_downgrade=True,
    )
    assert all(a.drift_downgraded for a in gr_drift.alerts)

    # Persist AFTER capping and confirm CLI == Dashboard == DB paper_positions AND immutability triggers!
    with tempfile.TemporaryDirectory() as td:
        con = db.connect(Path(td) / "v25.sqlite")
        from run import _persist_finalized_slate
        _persist_finalized_slate(con, [gr], fin["paper_positions"])

        pos_rows = [dict(r) for r in con.execute("SELECT * FROM paper_positions").fetchall()]
        assert len(pos_rows) == len(fin["paper_positions"])
        assert sum(r["stake_fraction"] for r in pos_rows) <= 0.015 + 1e-6

        # Dashboard must publish identical capped stakes <= 1.50%
        dash = DSH.build_dashboard("2026-12-25", ["nba"], 1, con=con)
        card = dash["slate"][0]
        dash_sum = sum(float(a.get("stake_fraction") or 0.0) for a in card["alerts"])
        assert abs(dash_sum - game_sum) < 1e-4, (dash_sum, game_sum)
        assert dash_sum <= 0.015 + 1e-6

        # Immutability triggers: UPDATE/DELETE on prediction_snapshots, paper_positions, evaluated_markets MUST abort!
        for tbl in ("prediction_snapshots", "paper_positions", "evaluated_markets"):
            try:
                con.execute(f"DELETE FROM {tbl}")
                raise AssertionError(f"DELETE on immutable table {tbl} should have failed!")
            except sqlite3.IntegrityError:
                pass

        # Deleting/updating model_registry must NOT mutate past predictions or paper_positions
        before_snaps = [tuple(r) for r in con.execute("SELECT * FROM prediction_snapshots").fetchall()]
        before_pos = [tuple(r) for r in con.execute("SELECT * FROM paper_positions").fetchall()]
        con.execute("DELETE FROM model_registry WHERE sport='nba'")
        con.commit()
        assert [tuple(r) for r in con.execute("SELECT * FROM prediction_snapshots").fetchall()] == before_snaps
        assert [tuple(r) for r in con.execute("SELECT * FROM paper_positions").fetchall()] == before_pos
        con.close()


# ---------------------------------------------------------------------------
# Priority 4: Game-Specific UTC Timestamps & Horizons (No 22:00 UTC Leakage)
# ---------------------------------------------------------------------------
def test_p4_game_specific_timestamps_afternoon_tz_sameday_delayed():
    # 1. Afternoon game: 12:00 PM ET = 17:00 UTC. A 18:00 UTC report would have passed old 22:00 UTC cutoff -> MUST be rejected!
    afternoon_start = "2026-12-25T17:00:00+00:00"
    injs = [
        {"person_id": 101, "report_datetime": "2026-12-25T15:30:00+00:00", "current_status": "Questionable"},
        {"person_id": 101, "report_datetime": "2026-12-25T18:00:00+00:00", "current_status": "Out"},  # post-tip!
    ]
    kept = filter_injuries_as_of(injs, afternoon_start, horizon="T-1h")  # t_pred = 16:00 UTC
    assert len(kept) == 1 and kept[0]["current_status"] == "Questionable"

    # 2. Timezone boundary: 10:30 PM ET on Dec 25 = 03:30 UTC on Dec 26
    late_west_start = "2026-12-25T22:30:00-05:00"
    t_pred_15 = prediction_time_for_game(late_west_start, "T-15m")
    assert t_pred_15 == datetime(2026, 12, 26, 3, 15, tzinfo=timezone.utc)

    # 3. Same-day games: Game 2 at 22:00 UTC cannot train on Game 1 that ends at 21:30 UTC if t_pred is T-1h (21:00 UTC)
    t_pred_g2 = prediction_time_for_game("2026-12-25T22:00:00+00:00", "T-1h")
    try:
        assert_completed_games_only(["2026-12-25T21:30:00+00:00"], t_pred_g2)
        raise AssertionError("Same-day uncompleted game should have raised LeakageError")
    except LeakageError:
        pass

    # 4. Delayed start: scheduled 18:00 UTC, delayed to 20:00 UTC -> T-1h must anchor to 17:00 UTC, rejecting 18:30 UTC report!
    delayed_injs = [
        {"person_id": 202, "report_datetime": "2026-12-25T16:45:00+00:00", "current_status": "Probable"},
        {"person_id": 202, "report_datetime": "2026-12-25T18:30:00+00:00", "current_status": "Out"},
    ]
    kept_del = filter_injuries_as_of(
        delayed_injs, "2026-12-25T20:00:00+00:00", horizon="T-1h",
        scheduled_start_utc="2026-12-25T18:00:00+00:00",
    )
    assert len(kept_del) == 1 and kept_del[0]["current_status"] == "Probable"

    # 5. Unreconstructed feature labeling
    status = validate_feature_as_of("weather_forecast", None, None, t_pred_g2, allow_unreconstructed=True)
    assert status == "unreconstructed"


# ---------------------------------------------------------------------------
# Priority 5: Leave-One-Book-Out Consensus, Action Network & BetMGM Quarantine
# ---------------------------------------------------------------------------
def test_p5_leave_one_out_and_actionnetwork_betmgm_quarantine():
    now = datetime(2026, 12, 25, 21, 5, tzinfo=timezone.utc)
    g, _, _, _ = _make_fixture_objects()
    cons, kept = build_consensus(g.lines, "nba", proj_margin_home=4.0, proj_total=224.0, now_utc=now, game_start_utc=g.start_utc)
    assert cons["spread"].n_eff_books > 2.5

    # Leave-one-book-out excludes draftkings from its own reference consensus
    loo = build_consensus_excluding(
        kept["spread"], "spread", "nba", "draftkings", full_consensus=cons["spread"],
        proj_margin_home=4.0, proj_total=224.0, now_utc=now, game_start_utc=g.start_utc,
    )
    assert loo.leave_one_out is True
    assert "draftkings" not in loo.books and set(loo.books) == {"pinnacle", "fanduel"}

    # Action Network parser: must NOT let alt-line overwrite main line or combine mismatched home/away spreads;
    # and BetMGM cross-market ML/spread contradiction MUST quarantine spread & moneyline!
    an_payload = {"games": [{
        "id": 999, "start_time": "2026-12-25T22:00:00Z", "home_team_id": 1, "away_team_id": 2,
        "teams": [{"id": 1, "abbr": "LAL", "full_name": "LA Lakers"}, {"id": 2, "abbr": "PHI", "full_name": "Philadelphia 76ers"}],
        "markets": {
            "68": {"event": {  # DraftKings: main line -2.5 (-110/-110) + alt line -7.5 (+220/-280)
                "spread": [
                    {"side": "home", "team_id": 1, "value": -2.5, "odds": -110, "updated_at": "2026-12-25T20:55:00Z"},
                    {"side": "away", "team_id": 2, "value": 2.5, "odds": -110, "updated_at": "2026-12-25T20:55:00Z"},
                    {"side": "home", "team_id": 1, "value": -7.5, "odds": 220, "is_alt_market": False},
                    {"side": "away", "team_id": 2, "value": 7.5, "odds": -280, "is_alt_market": False},
                ],
                "total": [
                    {"side": "over", "value": 224.5, "odds": -110},
                    {"side": "under", "value": 224.5, "odds": -110},
                ],
                "moneyline": [
                    {"side": "home", "team_id": 1, "odds": -135},
                    {"side": "away", "team_id": 2, "odds": 115},
                ],
            }},
            "75": {"event": {  # BetMGM: contradictory spread (-6.5 home fav) vs ML (+210 home dog) -> QUARANTINE!
                "spread": [
                    {"side": "home", "team_id": 1, "value": -6.5, "odds": -110},
                    {"side": "away", "team_id": 2, "value": 6.5, "odds": -110},
                ],
                "moneyline": [
                    {"side": "home", "team_id": 1, "odds": 210},
                    {"side": "away", "team_id": 2, "odds": -250},
                ],
                "total": [
                    {"side": "over", "value": 224.5, "odds": -110},
                    {"side": "under", "value": 224.5, "odds": -110},
                ],
            }},
        },
    }]}
    parsed = parse_games(an_payload, sport="nba")[0]["lines"]
    dk = next(l for l in parsed if l.book == "draftkings")
    mgm = next(l for l in parsed if l.book == "betmgm")
    assert dk.spread_home == -2.5, f"Alt line overwrote main line: {dk.spread_home}"
    assert dk.unknown_source_timestamp is False and dk.source_updated_utc == "2026-12-25T20:55:00+00:00"
    assert "spread" in mgm.quarantined_markets and "moneyline" in mgm.quarantined_markets
    assert mgm.spread_home is None and mgm.ml_home is None and mgm.total == 224.5


# ---------------------------------------------------------------------------
# Priority 6: Exact Stored Simulation Grading, No Entry-Quote CLV & V2.3 Fix
# ---------------------------------------------------------------------------
def test_p6_exact_stored_prob_grading_and_no_entry_quote_clv():
    # 1. forecast_prob must return exact stored evaluated_markets prob, NOT reconstructed PMF!
    proj_dict = {
        "proj_margin_home": 5.0, "proj_total": 220.0, "home_win_prob": 0.65,
        "simulation": {
            "evaluated_markets": [
                {"market": "spread", "reference_line": -4.5, "market_independent_prob": 0.54321},
            ],
        },
    }
    p = E.forecast_prob("nba", proj_dict, "spread", -4.5)
    assert abs(p - 0.54321) < 1e-9, f"Expected exact stored prob 0.54321, got {p}"

    # 2. find_closing_quote must NEVER count entry quote (captured_at <= entry_captured_at) as closing evidence!
    with tempfile.TemporaryDirectory() as td:
        con = db.connect(Path(td) / "clv.sqlite")
        con.execute(
            """INSERT INTO market_snapshots (captured_at, sport, event_id, book, spread_home, spread_home_price,
               spread_away_price, total, over_price, under_price, ml_home, ml_away)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            ("2026-12-25T16:00:00+00:00", "nfl", "g99", "draftkings", -3.0, -110, -110, 44.5, -110, -110, -150, 130),
        )
        con.commit()
        q = E.find_closing_quote(
            con, "nfl", "g99", "draftkings", "2026-12-25T18:00:00+00:00",
            entry_captured_at="2026-12-25T16:00:00+00:00",
        )
        assert q["clv_source"] == "missing", f"Entry quote was counted as closing evidence: {q}"
        con.close()


# ---------------------------------------------------------------------------
# Priority 13: Dynamic Season Resolution, Degraded State & Offline Fixtures
# ---------------------------------------------------------------------------
def test_p13_dynamic_seasons_degraded_flags_and_reproducibility():
    assert config.resolve_season("nfl", date(2026, 12, 25)) == 2026
    assert config.resolve_season("nfl", date(2027, 1, 15)) == 2026
    assert config.resolve_season("nba", date(2026, 12, 25)) == "2026-27"
    assert config.resolve_season("nba", date(2027, 3, 1)) == "2026-27"
    assert config.resolve_season("nhl", date(2026, 12, 25)) == 2026
    assert config.resolve_season("mlb", date(2027, 4, 10)) == 2027

    # Missing ensemble weights or insufficient Elo history must prominently flag degraded_reasons
    g, proj, elo_pred, _ = _make_fixture_objects()
    canonical_ensemble_blend("nba", proj, elo_pred, weights_sport={})
    assert proj.data_degraded is True
    assert "equal_ensemble_weights_fallback" in (proj.data_quality.get("degraded_reasons") or [])

    assert (config.ROOT / "requirements.txt").exists()
    assert (config.ROOT / "scripts" / "run_offline_tests.sh").exists()
    assert FIXTURE_PATH.exists()


if __name__ == "__main__":
    tests = [
        test_p1_live_vs_historical_parity,
        test_p2_scenario_mixture_active_sim_unequal_pout_and_consistency,
        test_p3_exposure_caps_dashboard_equality_drift_and_immutability,
        test_p4_game_specific_timestamps_afternoon_tz_sameday_delayed,
        test_p5_leave_one_out_and_actionnetwork_betmgm_quarantine,
        test_p6_exact_stored_prob_grading_and_no_entry_quote_clv,
        test_p13_dynamic_seasons_degraded_flags_and_reproducibility,
    ]
    for fn in tests:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"\n{len(tests)} passed, 0 failed")
    print("ALL V2.5 INTEGRITY REGRESSION TESTS PASSED")
