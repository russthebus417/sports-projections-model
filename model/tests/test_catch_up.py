import copy, json, sys, tempfile, unittest
from pathlib import Path
from datetime import datetime, timezone
from unittest import mock
import catch_up as C


def card(**k):
    g = {"sport": "ncaaf", "event_id": "1", "start_utc": "2026-12-30T22:00:00+00:00", "total_probability_order": "over_under", "away": {"abbr": "DUKE", "short": "Duke"}, "home": {"abbr": "ARIZ", "short": "Arizona"},
         "model_weight": {"moneyline": 0, "spread": 0, "total": 0}, "drivers": ["x"], "scenarios": [{"plays": {"proj_margin_home": 6.0, "proj_total": 50.0, "home_win_prob": .64}, "out": {"proj_margin_home": 5.0, "proj_total": 50.0, "home_win_prob": .62}}],
         "proj": {"margin_home": 5.45, "total": 50.25, "home_win_prob": .6334, "home_score": 27.85, "away_score": 22.4}, "movement": {"spread_open": -6.5, "spread_now": -12.5, "total_open": 50.5, "total_now": 50.5},
         "uncertainty": {"margin_home": {"q05": -20.9, "q50": 5.5, "q95": 31.8}, "total": {"q05": 23.9, "q50": 50.3, "q95": 76.6}, "home_win_prob_ci80": [.6, .66]},
         "how": {"margin_home": 5.45, "pieces": [["a_home", 6.0], ["other", -.55]], "notes": {}, "total": {"total": 50.25, "start": 52.0, "pieces": [["a_home", -1.75]]}},
         "markets": [{"market": "moneyline", "model": {"line": None, "prob_a": .3666, "prob_b": .6334, "proj_value": .6334}, "consensus": {"line": None, "fair_prob_b": .806}},
                     {"market": "spread", "model": {"line": -5.45, "prob_a": .6702, "prob_b": .3298, "proj_value": 5.45}, "consensus": {"line": -12.5}},
                     {"market": "total", "model": {"line": 50.25, "prob_a": .4938, "prob_b": .5062, "proj_value": 50.25}, "consensus": {"line": 50.5}}]}
    g.update(k); return g


class CatchUp(unittest.TestCase):
    def test_moves_most_of_the_way_and_everything_agrees(self):
        g = card(); self.assertTrue(C.apply(g)); p = g["proj"]
        self.assertAlmostEqual(p["margin_home"], 5.45 + .75 * 7.05, places=1); self.assertEqual(p["total"], 50.25)
        self.assertAlmostEqual(p["home_score"] - p["away_score"], p["margin_home"], places=1)
        m = {x["market"]: x["model"] for x in g["markets"]}
        self.assertEqual(m["spread"]["line"], -p["margin_home"]); self.assertGreater(m["spread"]["prob_b"], .44); self.assertLess(m["spread"]["prob_b"], .5)
        self.assertEqual(m["moneyline"]["prob_b"], p["home_win_prob"]); self.assertTrue(.72 < p["home_win_prob"] < .78); self.assertEqual(m["total"]["prob_b"], .5062)
        self.assertAlmostEqual(sum(v for _, v in g["how"]["pieces"]), p["margin_home"], places=2); self.assertIn("line_move", dict(g["how"]["pieces"])); self.assertIn("toward Arizona", g["drivers"][0])
        self.assertAlmostEqual(g["scenarios"][0]["plays"]["proj_margin_home"], 6 + p["line_pull"]["margin"], places=2)

    def test_undo_restores_our_own_number_exactly_and_twice_is_once(self):
        g = card(); first = copy.deepcopy(g); C.apply(g); once = copy.deepcopy(g); C.apply(g); self.assertEqual(g, once); C.undo(g); self.assertEqual(g, first)

    def test_left_alone(self):
        for k in (dict(sport="nhl"), dict(start_utc="2026-12-28T19:00:00+00:00"), dict(movement={"spread_open": None, "total_open": None}), dict(movement={"spread_open": -11, "total_open": 50.5}),
                  dict(proj={"margin_home": 11.0, "total": 50.25, "home_win_prob": .75}), dict(movement={"spread_open": -40.5, "total_open": 50.5})):
            g = card(**k); before = copy.deepcopy(g); self.assertFalse(C.apply(g)); self.assertEqual(g, before)
        self.assertEqual(C.pull("nba", "total", 210, 212, 225), 0)      # did not clear the bar

    def test_never_passes_the_line_and_eases_in(self):
        for sport in C.MOVE:
            for opened in (-3.0, 0.0, 4.5):
                for line in range(-12, 13):
                    for ours in range(-15, 16):
                        d = C.pull(sport, "spread", ours, opened, line)
                        if d: self.assertLess(abs(line - ours - d), abs(line - ours)); self.assertGreater(d * (line - ours), 0); self.assertGreater(d * (line - opened), 0); self.assertLessEqual(abs(d), .75 * abs(line - ours) + .01)
        self.assertEqual(C.pull("nfl", "spread", 0, 0, 1.5), 0); self.assertAlmostEqual(C.pull("nfl", "spread", 0, 0, 2.0), .75); self.assertAlmostEqual(C.pull("nfl", "spread", 0, 0, 2.5), 1.88, places=1)

    def test_away_team_and_totals(self):
        g = card(movement={"spread_open": 2.5, "total_open": 58.5}, proj={"margin_home": -2.0, "total": 57.0, "home_win_prob": .45}); g["markets"][1]["consensus"]["line"] = 9.5
        self.assertTrue(C.apply(g)); self.assertLess(g["proj"]["margin_home"], -6); self.assertLess(g["proj"]["total"], 53); self.assertLess(g["proj"]["home_win_prob"], .4); self.assertIn("toward Duke", g["drivers"][0]); self.assertIn("down", g["drivers"][1])
        self.assertGreater(g["markets"][2]["model"]["prob_b"], .5062)      # b is the under here, and the total came down

    def test_research_leaves_all_production_fields_exactly_the_same(self):
        g=card(); before=copy.deepcopy(g); now=datetime(2026,12,28,22,tzinfo=timezone.utc)
        self.assertTrue(C.research(g,now))
        review=g.pop("market_follow_research")
        self.assertEqual(g,before)
        self.assertTrue(review["research_only"]); self.assertFalse(review["verified_news"])
        self.assertEqual(review["metrics"]["spread"]["independent"],5.45)
        self.assertAlmostEqual(review["metrics"]["spread"]["challenger"],10.74,places=2)
        C.apply(g); self.assertIn("line_pull",g["proj"])
        C.research(g,now); self.assertEqual(g.pop("market_follow_research"),review); self.assertEqual(g,before)
        C.research(g,now); once=copy.deepcopy(g); C.research(g,now); self.assertEqual(g,once)

    def test_no_challenger_for_started_stale_or_carried_games(self):
        now=datetime(2026,12,28,22,tzinfo=timezone.utc)
        for g in (card(start_utc="2026-12-28T21:45:00Z"),card(status="STATUS_FINAL"),card(carried_snapshot=True)):
            before=copy.deepcopy(g); self.assertFalse(C.research(g,now)); self.assertEqual(g,before)
        g=card(); g["markets"][1]["stale"]=True; self.assertFalse(C.research(g,now))

    def test_file_with_a_broken_card(self):
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "d.json"; g=card(start_utc="2099-12-30T22:00:00+00:00")
            f.write_text(json.dumps({"slate": [g, {"sport": "nfl", "proj": 3}], "recent": [card(start_utc="2026-12-01T22:00:00Z")]}))
            with mock.patch.object(sys, "argv", ["x", str(f)]): C.main()
            d = json.loads(f.read_text()); self.assertIn("market_follow_research", d["slate"][0]); self.assertEqual(d["slate"][0]["proj"], g["proj"]); self.assertEqual(d["slate"][1], {"sport": "nfl", "proj": 3})
            self.assertNotIn("market_follow_research",d["recent"][0])
            with mock.patch.object(sys, "argv", ["x", "--undo", str(f)]): C.main()
            self.assertEqual(json.loads(f.read_text())["slate"][0], g)


if __name__ == "__main__":
    unittest.main()
