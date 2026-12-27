import copy
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import line_insights as L

T0 = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)


def game(spread=-3.0, total=44.0, books=None, injuries=None, sport="nfl"):
    books = books or {"DraftKings": spread, "FanDuel": spread, "BetMGM": spread}
    return {
        "sport": sport, "event_id": "1", "away": {"abbr": "TB"}, "home": {"abbr": "ATL"},
        "start_utc": L.iso(T0 + timedelta(hours=8)), "status": "STATUS_SCHEDULED", "result": None,
        "injury_report": injuries if injuries is not None else [],
        "movement": {"spread_open": -3.0, "spread_now": spread, "total_open": 44.0, "total_now": total},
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


def injury(status="Questionable", date=None, team="ATL", player="Test Quarterback", position="QB"):
    return {"team": team, "player": player, "position": position, "status": status,
            "date": L.iso(date or T0)}


class LineInsightsTest(unittest.TestCase):
    def run_steps(self, steps):
        state, out = {}, None
        for minutes, g in steps:
            out = L.update(state, {"slate": [g]}, T0 + timedelta(minutes=minutes))
        return state, out

    def test_unexplained_move_says_no_clear_reason(self):
        _, out = self.run_steps([(0, game()), (15, game(spread=-4.0))])
        e = out["games"]["nfl:1"]["explanations"]["spread"]
        self.assertTrue(e["moved"])
        self.assertEqual(e["reasons"], [])
        self.assertIn("No clear reason was found", e["summary"])

    def test_injury_timing_and_direction(self):
        before = game(injuries=[injury()])
        after = game(spread=-1.0, injuries=[injury("Out", T0 + timedelta(minutes=10))])
        _, out = self.run_steps([(0, before), (15, after)])
        e = out["games"]["nfl:1"]["explanations"]["spread"]
        self.assertTrue(e["reasons"])
        self.assertIn("Test Quarterback", e["reasons"][0]["text"])
        self.assertIn("may have contributed", e["reasons"][0]["text"])

        opposite = game(spread=-5.0, injuries=[injury("Out", T0 + timedelta(minutes=10))])
        _, out = self.run_steps([(0, before), (15, opposite)])
        self.assertEqual(out["games"]["nfl:1"]["explanations"]["spread"]["reasons"], [])

    def test_news_after_move_is_not_used(self):
        moved = game(spread=-1.0, injuries=[injury()])
        later = game(spread=-1.0, injuries=[injury("Out", T0 + timedelta(hours=3))])
        _, out = self.run_steps([(0, game(injuries=[injury()])), (15, moved), (180, later)])
        self.assertEqual(out["games"]["nfl:1"]["explanations"]["spread"]["reasons"], [])

    def test_book_order_steam_and_lag(self):
        a = game()
        b = game(spread=-3.0, books={"DraftKings": -4.0, "FanDuel": -3.0, "BetMGM": -3.0, "Caesars": -3.0})
        a = game(books={"DraftKings": -3.0, "FanDuel": -3.0, "BetMGM": -3.0, "Caesars": -3.0})
        c = game(spread=-4.0, books={"DraftKings": -4.0, "FanDuel": -4.0, "BetMGM": -4.0, "Caesars": -3.0})
        _, out = self.run_steps([(0, a), (10, b), (20, c)])
        x = out["games"]["nfl:1"]
        notes = " ".join(x["explanations"]["spread"]["market_notes"])
        self.assertIn("DraftKings was the first book", notes)
        self.assertIn("Possible steam move", notes)
        kinds = [s["kind"] for s in x["forecasts"]["spread"]["signals"]]
        self.assertIn("lagging_book", kinds)
        self.assertIn("momentum", kinds)
        self.assertEqual(x["forecasts"]["spread"]["direction"], -1)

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

    def test_starters_and_weather(self):
        a = game(sport="nhl")
        a["drivers"] = ["G: ATL Goalie One (expected, GSAx60=0.1)", "G: TB Goalie Two (unconfirmed, GSAx60=0.1)"]
        b = copy.deepcopy(a)
        b["drivers"][0] = "G: ATL Goalie Three (confirmed, GSAx60=0.1)"
        b["markets"][0]["consensus"]["line"] = -2.0
        for q in b["markets"][0]["books"]:
            q["b"]["line"] = -2.0
        _, out = self.run_steps([(0, a), (15, b)])
        x = out["games"]["nhl:1"]
        self.assertIn("Goalie Three", x["explanations"]["spread"]["reasons"][0]["text"])
        self.assertIn("unconfirmed_starter", [s["kind"] for s in x["forecasts"]["spread"]["signals"]])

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
        self.assertNotIn("weather", [s["kind"] for s in out["games"]["nfl:1"]["forecasts"]["total"]["signals"]])

    def test_started_games_are_frozen_and_predictions_graded(self):
        first = game(injuries=[injury()])
        state, _ = self.run_steps([(0, first)])
        saved = copy.deepcopy(state["predictions"]["nfl:1|spread"])
        L.update(state, {"slate": [game(spread=-5.0)]}, T0 + timedelta(hours=1))
        p = state["predictions"]["nfl:1|spread"]
        self.assertEqual(p["line"], saved["line"])
        self.assertEqual(p["score"], saved["score"])
        out = L.update(state, {"slate": [game(spread=10.0)]}, T0 + timedelta(hours=9))
        x = out["games"]["nfl:1"]
        self.assertEqual(x["forecasts"], {})
        self.assertEqual(x["explanations"]["spread"]["to"], -5.0)
        self.assertEqual(state["predictions"]["nfl:1|spread"]["status"], "graded")
        self.assertTrue(state["predictions"]["nfl:1|spread"]["moved"])
        L.update(state, {"slate": []}, T0 + timedelta(hours=10))
        self.assertEqual(sum(v["n"] for v in state["evaluation"].values()), 2)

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


if __name__ == "__main__":
    unittest.main()
