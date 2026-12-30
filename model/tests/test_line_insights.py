import copy
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import line_insights as L

T0 = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)


def game(spread=-3.0, total=44.0, books=None, injuries=None, sport="nfl", spread_open=-3.0, total_open=44.0):
    books = books or {"DraftKings": spread, "FanDuel": spread, "BetMGM": spread}
    return {
        "sport": sport, "event_id": "1", "away": {"abbr": "TB"}, "home": {"abbr": "ATL"},
        "start_utc": L.iso(T0 + timedelta(hours=8)), "status": "STATUS_SCHEDULED", "result": None,
        "injury_report": injuries if injuries is not None else [],
        "movement": {"spread_open": spread_open, "spread_now": spread, "total_open": total_open, "total_now": total},
        "context_chips": [], "drivers": [],
        "markets": [
            {"market": "spread", "consensus": {"line": spread},
             "books": [{"book": b, "a": {"line": -v, "price": -110}, "b": {"line": v, "price": -110}, "stale": False}
                       for b, v in books.items()]},
            {"market": "total", "consensus": {"line": total},
             "books": [{"book": b, "a": {"line": total, "price": -110}, "b": {"line": total, "price": -110}, "stale": False}
                       for b in books]},
        ],
    }


def injury(status="Questionable", date=None, team="ATL", player="Test Quarterback", position="QB", detail=""):
    return {"team": team, "player": player, "position": position, "status": status, "detail": detail,
            "date": L.iso(date or T0)}


class LineInsightsTest(unittest.TestCase):
    def run_steps(self, steps, team_stats=None):
        state, out = {}, None
        for minutes, g in steps:
            out = L.update(state, {"slate": [g]}, T0 + timedelta(minutes=minutes), team_stats=team_stats)
        return state, out

    def test_unexplained_move_says_no_clear_reason(self):
        b0 = {"DraftKings": -3.0, "FanDuel": -3.0}
        b1 = {"DraftKings": -4.0, "FanDuel": -4.0}
        _, out = self.run_steps([(0, game(books=b0)), (15, game(spread=-4.0, books=b1))])
        e = out["games"]["nfl:1"]["explanations"]["spread"]
        self.assertTrue(e["moved"])
        self.assertEqual(e["reasons"], [])
        self.assertIn("No clear reason was found", e["summary"])

    def test_tiny_wiggle_is_not_explained(self):
        _, out = self.run_steps([(0, game(total=44.0, total_open=44.0)), (15, game(total=44.25, total_open=44.0))])
        self.assertNotIn("total", (out["games"].get("nfl:1") or {}).get("explanations", {}))

    def test_injury_timing_and_direction(self):
        before = game(injuries=[injury()])
        after = game(spread=-1.0, injuries=[injury("Out", T0 + timedelta(minutes=10))])
        _, out = self.run_steps([(0, before), (15, after)])
        e = out["games"]["nfl:1"]["explanations"]["spread"]
        self.assertTrue(e["reasons"])
        self.assertIn("Test Quarterback", e["reasons"][0]["text"])

        opposite = game(spread=-5.0, injuries=[injury("Out", T0 + timedelta(minutes=10))])
        _, out = self.run_steps([(0, before), (15, opposite)])
        inj_reasons = [r for r in out["games"]["nfl:1"]["explanations"]["spread"]["reasons"] if r["kind"] == "injury"]
        self.assertEqual(inj_reasons, [])

    def test_bowl_tracker_dates_do_not_time_a_move(self):
        t = T0 + timedelta(minutes=16)      # when the page was read, right after the line moved
        men = [{**injury("Out", t, player=n, position=q), "source_checks": [{"name": "Covers"}]} for n, q in (("New Man", "QB"), ("Old Man", "LB/S"))]
        def bowl(spread, inj):
            g = game(spread=spread, spread_open=3.0, sport="ncaaf", injuries=inj)
            g["availability_adjustment"] = {"players": [{"team": "ATL", "player": "New Man", "coverage": "usage_estimate"}, {"team": "ATL", "player": "Old Man", "coverage": "not_a_regular"}]}
            return g
        _, out = self.run_steps([(0, bowl(3.0, men)), (15, bowl(9.0, men)), (30, bowl(9.0, men))])
        said = " ".join(r["text"] for r in out["games"]["ncaaf:1"]["explanations"]["spread"]["reasons"])
        self.assertIn("New Man", said); self.assertNotIn("Old Man", said); self.assertNotIn("shortly after", said)

    def test_total_direction_offense_down_defense_up(self):
        # Offensive absence matches downward total, not upward total
        g_down = game(total=41.0, total_open=44.0, injuries=[injury("Out", T0 - timedelta(hours=12), "ATL", "Star RB", "RB")])
        stats = {"nfl": {"ATL": {"star rb": {"pos": "RB", "gp": 10, "stats": {"rush_yds": 90.0, "rec_yds": 25.0}}}}}
        _, out = self.run_steps([(0, g_down)], team_stats=stats)
        self.assertIn("Star RB", out["games"]["nfl:1"]["explanations"]["total"]["reasons"][0]["text"])

        g_up = game(total=47.0, total_open=44.0, injuries=[injury("Out", T0 - timedelta(hours=12), "ATL", "Star RB", "RB")])
        _, out = self.run_steps([(0, g_up)], team_stats=stats)
        self.assertEqual(out["games"]["nfl:1"]["explanations"]["total"]["reasons"], [])

    def test_player_importance_grouping_and_confirmed_out_leads(self):
        t_rep = T0 - timedelta(hours=12)
        injs = [
            injury("Out", t_rep + timedelta(hours=2), "ATL", "Billy Bowman Jr.", "CB"),
            injury("Out", t_rep, "ATL", "Bijan Robinson", "RB"),
            injury("Out", t_rep, "ATL", "Drake London", "WR"),
            injury("Questionable", t_rep, "ATL", "Backup QB", "QB"),
        ]
        stats = {"nfl": {"ATL": {
            "bijan robinson": {"pos": "RB", "gp": 14, "stats": {"rush_yds": 87.0, "rec_yds": 30.0}},
            "drake london": {"pos": "WR", "gp": 14, "stats": {"rec_yds": 80.0, "tgt": 8.0}},
        }}}
        g = game(spread=-1.0, spread_open=-3.0, injuries=injs)
        _, out = self.run_steps([(0, g)], team_stats=stats)
        e = out["games"]["nfl:1"]["explanations"]["spread"]
        self.assertTrue(e["early_timing"])
        lead = e["reasons"][0]["text"]
        self.assertEqual(lead, "ATL is missing Bijan Robinson, Drake London and Billy Bowman Jr.")
        self.assertNotIn("Jr..", lead)

    def test_minor_player_not_blamed_for_large_move(self):
        t_rep = T0 - timedelta(hours=12)
        g = game(total=51.5, total_open=42.5, injuries=[injury("Out", t_rep, "ATL", "Depth End", "DE")])
        _, out = self.run_steps([(0, g)])
        e = out["games"]["nfl:1"]["explanations"]["total"]
        self.assertEqual(e["reasons"], [])
        self.assertTrue(e["minor_only"])
        self.assertIn("only minor injuries matched", e["summary"])

    def test_news_after_move_is_not_used(self):
        moved = game(spread=-1.0, injuries=[injury()])
        later = game(spread=-1.0, injuries=[injury("Out", T0 + timedelta(hours=3))])
        _, out = self.run_steps([(0, game(injuries=[injury()])), (15, moved), (180, later)])
        inj_reasons = [r for r in out["games"]["nfl:1"]["explanations"]["spread"]["reasons"] if r["kind"] == "injury"]
        self.assertEqual(inj_reasons, [])

    def test_book_order_steam_and_lag(self):
        a = game(books={"DraftKings": -3.0, "FanDuel": -3.0, "BetMGM": -3.0, "Caesars": -3.0})
        b = game(spread=-3.0, books={"DraftKings": -4.0, "FanDuel": -3.0, "BetMGM": -3.0, "Caesars": -3.0})
        c = game(spread=-4.0, books={"DraftKings": -4.0, "FanDuel": -4.0, "BetMGM": -4.0, "Caesars": -3.0})
        _, out = self.run_steps([(0, a), (10, b), (20, c)])
        x = out["games"]["nfl:1"]
        notes = " ".join(x["explanations"]["spread"]["market_notes"])
        reasons = " ".join(r["text"] for r in x["explanations"]["spread"]["reasons"])
        self.assertIn("DraftKings was the first book", notes)
        self.assertIn("Possible steam move", reasons)
        kinds = [s["kind"] for s in x["forecasts"]["spread"]["signals"]]
        self.assertIn("lagging_book", kinds)
        self.assertIn("momentum", kinds)
        self.assertEqual(x["forecasts"]["spread"]["direction"], -1)

    def test_nhl_fixed_puck_line_no_false_price_pressure(self):
        g = game(sport="nhl", spread=1.5, spread_open=1.5, total=6.0, total_open=6.0)
        for q in g["markets"][0]["books"]:
            q["a"]["price"] = 140
            q["b"]["price"] = -170
        _, out = self.run_steps([(0, g)])
        f = (out["games"].get("nhl:1") or {}).get("forecasts", {}).get("spread")
        if f:
            self.assertNotIn("price_pressure", [s["kind"] for s in f["signals"]])

    def test_duplicate_and_stale_books_are_ignored(self):
        g = game(books={"DraftKings": -3.0, "DraftKings (ESPN)": -3.0, "FanDuel": -3.0})
        g["markets"][0]["books"][1]["stale"] = False
        self.assertEqual(set(L.quotes(g, "spread")), {"DraftKings", "FanDuel"})
        g["markets"][0]["books"][2]["stale"] = True
        self.assertEqual(set(L.quotes(g, "spread")), {"DraftKings"})

    def test_pending_injury_and_no_model_signal(self):
        g = game(injuries=[injury()])
        g["proj"] = {"margin_home": 30}
        _, out = self.run_steps([(0, g)])
        f = out["games"]["nfl:1"]["forecasts"]["spread"]
        self.assertEqual([s["kind"] for s in f["signals"]], ["pending_injury"])
        self.assertEqual(f["direction"], 0)
        self.assertEqual(f["score"], sum(s["points"] for s in f["signals"]))

    def test_starters_weather_suspension_and_venue(self):
        a = game(sport="nhl", spread=-1.5, spread_open=-1.5)
        a["drivers"] = ["G: ATL Goalie One (expected, GSAx60=0.1)", "G: TB Goalie Two (unconfirmed, GSAx60=0.1)"]
        b = copy.deepcopy(a)
        b["drivers"][0] = "G: ATL Goalie Three (confirmed, GSAx60=0.1)"
        b["line_context"] = {"starters":{"ATL":{"role":"goalie","name":"Goalie Three","status":"confirmed","source":"Daily Faceoff reported confirmation + MoneyPuck rating"}}}
        b["markets"][0]["consensus"]["line"] = -2.0
        for q in b["markets"][0]["books"]:
            q["b"]["line"] = -2.0
        _, out = self.run_steps([(0, a), (15, b)])
        x = out["games"]["nhl:1"]
        self.assertIn("Goalie Three", x["explanations"]["spread"]["reasons"][0]["text"])
        self.assertIn("unconfirmed_starter", [s["kind"] for s in x["forecasts"]["total"]["signals"]])

        w1, w2 = game(), game(total=42.0)
        w1["line_context"] = {"weather": {"indoor": False, "wind_speed_10m": 5, "precipitation_probability": 10}}
        w2["line_context"] = {"weather": {"indoor": False, "wind_speed_10m": 20, "precipitation_probability": 10}}
        _, out = self.run_steps([(0, w1), (15, w2)])
        x = out["games"]["nfl:1"]
        self.assertEqual(x["explanations"]["total"]["reasons"][0]["kind"], "weather")
        self.assertIn("weather", [s["kind"] for s in x["forecasts"]["total"]["signals"]])

        indoor = game()
        indoor["line_context"] = {"weather": {"indoor": True}}
        _, out = self.run_steps([(0, indoor)])
        f = (out["games"].get("nfl:1") or {}).get("forecasts", {}).get("total")
        if f:
            self.assertNotIn("weather", [s["kind"] for s in f["signals"]])

        # Suspension distinguished from injury
        s_game = game(spread=-1.0, spread_open=-3.0, injuries=[injury("Suspended", T0 - timedelta(hours=12), "ATL", "Star QB", "QB")])
        _, out = self.run_steps([(0, s_game)])
        self.assertEqual(out["games"]["nfl:1"]["explanations"]["spread"]["reasons"][0]["kind"], "suspension")
        self.assertIn("suspended", out["games"]["nfl:1"]["explanations"]["spread"]["reasons"][0]["text"])

    def test_started_games_are_frozen_and_predictions_graded(self):
        first = game(injuries=[injury()])
        state, _ = self.run_steps([(0, first)])
        sp_keys = [k for k in state["predictions"] if k.startswith("nfl:1|spread|")]
        self.assertEqual(len(sp_keys), 1)
        pk = sp_keys[0]
        saved = copy.deepcopy(state["predictions"][pk])
        self.assertIsNotNone(saved["hours_to_start"])
        L.update(state, {"slate": [game(spread=-5.0)]}, T0 + timedelta(hours=1))
        p = state["predictions"][pk]
        self.assertEqual(p["line"], saved["line"])
        self.assertEqual(p["score"], saved["score"])
        out = L.update(state, {"slate": [game(spread=10.0)]}, T0 + timedelta(hours=9))
        x = out["games"]["nfl:1"]
        self.assertEqual(x["forecasts"], {})
        self.assertEqual(x["explanations"]["spread"]["to"], -5.0)
        self.assertEqual(state["predictions"][pk]["status"], "graded")
        self.assertTrue(state["predictions"][pk]["moved"])
        L.update(state, {"slate": []}, T0 + timedelta(hours=10))
        self.assertGreaterEqual(sum(v["n"] for k, v in state["evaluation"].items() if k in ("Higher", "Moderate", "Lower")), 2)

    def test_betting_splits_rlm_heavy_and_forecast(self):
        # RLM: total moved Under despite 71% of tickets on Over
        g_rlm = game(total=41.0, total_open=45.5)
        g_rlm["line_context"] = {"splits": {"num_bets": 12000, "total": {"over": {"tickets": 71, "money": 66}, "under": {"tickets": 29, "money": 34}}}}
        _, out = self.run_steps([(0, g_rlm)])
        reasons = out["games"]["nfl:1"]["explanations"]["total"]["reasons"]
        self.assertEqual(reasons[0]["kind"], "betting_splits")
        self.assertIn("Reverse line movement", reasons[0]["text"])

        # Heavy action: TEN @ LV style 42.5 -> 51.5 with 70% money / 64% tickets on Over
        g_heavy = game(total=51.5, total_open=42.5)
        g_heavy["line_context"] = {"splits": {"num_bets": 28343, "total": {"over": {"tickets": 64, "money": 70}, "under": {"tickets": 36, "money": 30}}}}
        _, out2 = self.run_steps([(0, g_heavy)])
        r2 = out2["games"]["nfl:1"]["explanations"]["total"]["reasons"]
        self.assertEqual(r2[0]["kind"], "betting_splits")
        self.assertIn("Heavy Over action", r2[0]["text"])
        self.assertIn("70% of money", r2[0]["text"])

        # Forecast sharp split: money% well above tickets%
        g_fc = game(spread=-3.0, spread_open=-3.0)
        g_fc["line_context"] = {"splits": {"num_bets": 2000, "spread": {"home": {"tickets": 38, "money": 66}, "away": {"tickets": 62, "money": 34}}}}
        _, out3 = self.run_steps([(0, g_fc)])
        fc = out3["games"]["nfl:1"]["forecasts"]["spread"]
        self.assertIn("betting_splits", [s["kind"] for s in fc["signals"]])
        self.assertEqual(fc["direction"], -1)  # toward home (ATL)

    def test_team_news_filtering_and_direction(self):
        self.assertIsNone(L._classify_news("Kings face the Jazz on 3-game skid"))
        self.assertEqual(L._classify_news("Team fires head coach after loss"), "coaching")
        self.assertEqual(L._classify_news("Panthers activate lineman Ickey Ekwonu from PUP list"), "return")
        self.assertIsNone(L._classify_tx("Recalled F Alex Bump from Lehigh Valley (AHL)."))
        self.assertEqual(L._classify_tx("Activated S Andrew Wingard from injured reserve."), "return")
        self.assertEqual(L._classify_tx("Acquired G Guard from Clippers in trade."), "trade")

        # Return news matching move direction is included; opposite direction is excluded
        g_ok = game(spread=-5.0, spread_open=-3.0)  # moved toward ATL (home)
        g_ok["line_context"] = {"team_news": [
            {"team": "ATL", "category": "return", "text": "Activated star LT from PUP list", "t": L.iso(T0 - timedelta(hours=4)), "source": "ESPN"},
            {"team": "TB", "category": "return", "text": "Activated starter from IR", "t": L.iso(T0 - timedelta(hours=4)), "source": "ESPN"},
        ]}
        _, out = self.run_steps([(0, g_ok)])
        tn_reasons = [r for r in out["games"]["nfl:1"]["explanations"]["spread"]["reasons"] if r["kind"] == "team_news"]
        self.assertEqual(len(tn_reasons), 1)
        self.assertIn("ATL", tn_reasons[0]["text"])

    def test_nhl_puck_line_excluded_from_forecast_and_tiers_recorded(self):
        g_nhl = game(spread=-1.5, spread_open=-1.5, sport="nhl", injuries=[injury("Questionable", T0, "ATL", "Star Goalie", "G")])
        _, out = self.run_steps([(0, g_nhl)])
        self.assertNotIn("spread", (out["games"].get("nhl:1") or {}).get("forecasts", {}))

        # Per-tier recording captures both Lower and Moderate/Higher when signals grow
        g1 = game(spread=-3.0, books={"DraftKings": -3.0, "FanDuel": -4.0, "BetMGM": -3.0})
        g2 = game(spread=-5.0, books={"DraftKings": -5.0, "FanDuel": -3.0, "BetMGM": -5.0}, injuries=[injury("Questionable", T0, "ATL", "Star QB", "QB")])
        g2["line_context"] = {"splits": {"num_bets": 5000, "spread": {"home": {"tickets": 35, "money": 65}, "away": {"tickets": 65, "money": 35}}}}
        state, _ = self.run_steps([(0, g1), (60, g2)])
        sp_tiers = {k.split("|")[2] for k in state["predictions"] if k.startswith("nfl:1|spread|")}
        self.assertGreaterEqual(len(sp_tiers), 2)

    def test_seed_from_existing_prices_and_cli(self):
        g = game(spread=-4.0)
        g["start_utc"] = L.iso(datetime.now(timezone.utc) + timedelta(hours=5))
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "prices").mkdir()
            t = datetime.now(timezone.utc) - timedelta(hours=1)
            (d / "prices" / "day.json").write_text(json.dumps({"nfl:1": {"history": [
                {"t": L.iso(t), "fair": {"spread": {"line": -3.0, "p_a": .5}}}]}}))
            (d / "dashboard.json").write_text(json.dumps({"slate": [g]}))
            L.main(["--dashboard", str(d / "dashboard.json"), "--data-dir", str(d), "--no-weather"])
            state = json.loads((d / "line_insights_state.json").read_text())
            self.assertEqual([h[1] for h in state["games"]["nfl:1"]["markets"]["spread"]["history"]], [-3.0, -4.0])
            self.assertTrue((d / "line_insights.json").exists())
            self.assertEqual(json.loads((d / "dashboard.json").read_text()), {"slate": [g]})

    def test_soccer_three_way_moneyline(self):
        q = {"book": "FanDuel", "a": {"price": 150}, "d": {"price": 220}, "b": {"price": 180}}
        p = L.fair_b(q)
        self.assertGreater(p, 0)
        self.assertLess(p, .5)

    def test_potential_move_normalization_scenarios_and_book_copy(self):
        # Single-team questionable star QB -> conditional scenario with span consistent with est_move
        g_qb = game(spread=-3.0, injuries=[injury("Questionable", T0, "ATL", "Star Quarterback", "QB")])
        state, out = self.run_steps([(0, g_qb)])
        fc = out["games"]["nfl:1"]["forecasts"]["spread"]
        self.assertGreaterEqual(fc["tier"], 3)
        self.assertGreater(fc["norm_move"], 0)
        self.assertEqual(fc["projected_close"]["kind"], "conditional")
        self.assertEqual(fc["lean"]["kind"], "conditional")
        self.assertEqual(fc["lean"]["team"], "TB")
        self.assertEqual("If Star Quarterback sits", fc["lean"]["detail"])
        self.assertIn("If Star Quarterback sits:", fc["projected_close"]["text"])
        span = abs(fc["projected_close"]["high"] - fc["projected_close"]["low"])
        self.assertAlmostEqual(fc["est_move"], L.snap_move("nfl", "spread", span), places=2)

        # Directional non-injury move -> range (not single-point forecast) containing current line
        g_dir = game(spread=-3.0, books={"DraftKings": -3.0, "FanDuel": -3.0, "BetMGM": -4.0})
        g_dir["line_context"] = {"splits": {"num_bets": 3000, "spread": {"home": {"tickets": 35, "money": 65}, "away": {"tickets": 65, "money": 35}}}}
        _, out2 = self.run_steps([(0, g_dir)])
        fc2 = out2["games"]["nfl:1"]["forecasts"]["spread"]
        self.assertEqual(fc2["projected_close"]["kind"], "range")
        self.assertEqual(fc2["lean"]["kind"], "market")
        self.assertEqual(fc2["lean"]["team"], "ATL")
        self.assertLessEqual(fc2["projected_close"]["low"], -3.0)
        self.assertGreaterEqual(fc2["projected_close"]["high"], -3.0)

        # Natural book consensus copy (no awkward "; different:")
        g_mv = game(total=51.5, total_open=42.5, books={"DraftKings": -3.0, "FanDuel": -3.0, "Caesars": -3.0, "BetMGM": -3.0})
        g_mv["markets"][1]["books"][3]["a"]["line"] = 52.0
        g_mv["markets"][1]["books"][3]["b"]["line"] = 52.0
        _, out3 = self.run_steps([(0, g_mv)])
        notes = " ".join(out3["games"]["nfl:1"]["explanations"]["total"]["market_notes"])
        self.assertNotIn("; different:", notes)
        self.assertIn("3 of 4 books have 51.5. BetMGM is at 52.", notes)

        # Range grading records centered_hit baseline alongside range_hit
        L.update(state, {"slate": [game(spread=-3.5)]}, T0 + timedelta(hours=1))
        L.update(state, {"slate": []}, T0 + timedelta(hours=9))
        pc_eval = state["evaluation"].get("projected_close") or {}
        self.assertGreaterEqual(pc_eval.get("range_n", 0), 1)
        self.assertIn("centered_hit", pc_eval)

    def test_total_callouts_use_betting_and_conditional_injuries(self):
        def splits(side, money=78):
            other = "under" if side == "over" else "over"
            return {"splits": {"num_bets": 3000, "total": {
                side: {"tickets": money, "money": money},
                other: {"tickets": 100 - money, "money": 100 - money}}}}

        for side in ("over", "under"):
            g = game(total=44.25)
            g["line_context"] = splits(side)
            _, out = self.run_steps([(0, g)])
            f = out["games"]["nfl:1"]["forecasts"]["total"]
            self.assertEqual(f["lean"]["kind"], "market")
            self.assertEqual(f["lean"]["side"], side)
            self.assertEqual(f["lean"]["label"], "Leans " + side.title())

        for pos, side in (("QB", "under"), ("CB", "over")):
            g = game(injuries=[injury(position=pos)])
            g["drivers"] = ["Test Quarterback 5.0 pts"]
            _, out = self.run_steps([(0, g)])
            f = out["games"]["nfl:1"]["forecasts"]["total"]
            self.assertEqual(f["lean"]["kind"], "conditional")
            self.assertEqual(f["lean"]["side"], side)
            self.assertEqual(f["lean"]["detail"], "If Test Quarterback sits")
            self.assertEqual(f["projected_close"]["kind"], "conditional")
            self.assertEqual(f["direction"], 0)

        g = game(injuries=[injury()])
        g["line_context"] = splits("over")
        _, out = self.run_steps([(0, g)])
        f = out["games"]["nfl:1"]["forecasts"]["total"]
        self.assertEqual(f["lean"]["side"], "over")
        self.assertEqual(f["lean"]["detail"], "Could drop if Test Quarterback sits")

        g = game(injuries=[injury(), injury(team="TB", player="Test Corner", position="CB")])
        g["drivers"] = ["Test Corner 5.0 pts"]
        _, out = self.run_steps([(0, g)])
        f = out["games"]["nfl:1"]["forecasts"]["total"]
        self.assertEqual(f["lean"]["kind"], "neutral")

        g = game(books={"DraftKings": -3.0, "FanDuel": -3.0, "BetMGM": -3.0})
        g["markets"][1]["books"] = [
            {"book": b, "a": {"line": v, "price": -110}, "b": {"line": v, "price": -110}, "stale": False}
            for b, v in (("DraftKings", 44.0), ("FanDuel", 44.0), ("BetMGM", 45.0))]
        _, out = self.run_steps([(0, g)])
        self.assertEqual(out["games"]["nfl:1"]["forecasts"]["total"]["lean"]["kind"], "neutral")

    def test_callout_amount_matches_displayed_lines(self):
        self.assertEqual(L.displayed_move_text("nfl", "total", 40.75, 43), "~2.25 pts")
        self.assertEqual(L.displayed_move_text("nba", "spread", -16.25, -17), "~0.75 pts")
        self.assertEqual(L.displayed_move_text("nba", "moneyline", 47.14, 56), "~8.9%")
        g = game(total=44.25, injuries=[injury()])
        _, out = self.run_steps([(0, g)])
        for m in ("spread", "total"):
            f = out["games"]["nfl:1"]["forecasts"][m]
            ln = f["lean"]
            self.assertNotEqual(ln["kind"], "neutral")
            sw = ln["swings"]
            key = "a" if sw["a_side"] == ln["side"] else "b"
            self.assertEqual(ln["move_text"], "up to " + sw[key + "_text"])
            if m == "total":
                target = f["projected_close"]["high" if ln["side"] == "over" else "low"]
            else:
                target = f["projected_close"]["high" if ln["side"] == "away" else "low"]
            self.assertEqual(ln["move_text"], "up to " + L.displayed_move_text("nfl", m, f["line"], target))
            self.assertNotIn("Bigger swing if", ln["detail"])

    def test_readable_card_rows_and_short_reasons(self):
        g = game(injuries=[injury(player="Victor Wembanyama")])
        _, out = self.run_steps([(0, g)])
        for m in ("spread", "total"):
            f = out["games"]["nfl:1"]["forecasts"][m]
            rows = f["projected_close"]["rows"]
            self.assertEqual([r["label"] for r in rows], ["If Wembanyama sits", "If he plays"])
            for r in rows:
                self.assertIn(r["value"], f["projected_close"]["text"])
            self.assertEqual(f["signals"][0]["short"], "Wembanyama is questionable")
            self.assertIn("Victor Wembanyama", f["signals"][0]["text"])
        short = L.short_reason("betting_splits", "Heavy Over action: 76% of money and 78% of tickets (Action Network).")
        self.assertEqual(short, "76% of money on Over")
        self.assertEqual(L.card_line(g, "moneyline", 47.1), "ATL 47%")

if __name__ == "__main__":
    unittest.main()
