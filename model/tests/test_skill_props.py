"""Offline tests for the NFL and NHL player projections."""
import json
import unittest
from pathlib import Path

from models import skill_props as K

PARAMS = json.loads((Path(K.__file__).parent / "skill_props_params.json").read_text())


class SkillPropsTests(unittest.TestCase):
    def nfl(self):
        s, zero = K.NflState(), dict.fromkeys(("att", "car", "tgt", *K.NFL_STATS), 0.0)
        for w in range(8):
            for team, opp in (("KC", "BUF"), ("BUF", "KC")):
                s.add_week(2026, {team: (opp, {
                    team + "q": ("QB " + team, "QB", {**zero, "snp": 1, "att": 34, "pass_yds": 250, "pass_tds": 2}),
                    team + "a": ("Star " + team, "WR", {**zero, "snp": .9, "tgt": 9, "rec": 6, "rec_yds": 80}),
                    team + "b": ("Second " + team, "WR", {**zero, "snp": .7, "tgt": 5, "rec": 3, "rec_yds": 38})})})
        return s

    def value(self, sport, x, stat):
        return K.mean(PARAMS[sport][stat]["coef"], x[stat])

    def test_nfl(self):
        s = self.nfl()
        get = lambda pid, stat, miss={}, total=45, spread=0: self.value("nfl", s.project("KC", "BUF", [pid], miss, total, spread, True)[pid], stat)
        self.assertTrue(200 < get("KCq", "pass_yds") < 290)
        self.assertTrue(60 < get("KCa", "rec_yds") < 95)
        self.assertGreater(get("KCb", "rec_yds", {"KCa": 1.0}), get("KCb", "rec_yds") * 1.1)       # more work when the star sits
        self.assertGreater(get("KCq", "pass_tds", total=54), get("KCq", "pass_tds", total=38))
        self.assertNotIn("rush_yds", s.project("KC", "BUF", ["KCa"], {}, 45, 0, True)["KCa"])
        self.assertTrue(s.project("KC", "BUF", ["KCa"], {}, None, None, True))                    # no line yet

    def test_nhl(self):
        s = K.NhlState()
        for n in range(20):
            s.add_game(2027, f"2026-11-{n + 1:02d}", {t: {i: ("P Shooter", "F", {"toi": 20.0, "sog": 4.0, "hpts": 1.0, "hast": .5}), i + 1: ("Q Grinder", "F", {"toi": 11.0, "sog": 1.0, "hpts": .1, "hast": .1}),
                                                          i + 2: ("R Spare", "F", {"toi": 6.0, "sog": 0.0, "hpts": 0.0, "hast": 0.0})} for t, i in (("TBL", 10), ("FLA", 20))})
        f = s.project("TBL", "FLA", [10, 11, 12, 99], True, False)
        self.assertEqual(set(f), {10, 11})
        self.assertTrue(2.8 < self.value("nhl", f[10], "sog") < 4.2)
        self.assertLess(self.value("nhl", f[11], "sog"), 1.6)

    def test_rates_by_position(self):
        f = lambda pos: self.catcher(pos)
        self.assertGreater(f("WR")["rec_yds"][3], f("RB")["rec_yds"][3]); self.assertLess(f("WR")["rec"][3], f("RB")["rec"][3])

    def catcher(self, pos):
        s = K.NflState()
        for w in range(4):
            s.add_week(2026, {"KC": ("BUF", {"x": ("X Man", pos, {"att": 0., "car": 0., "tgt": 6., "pass_yds": 0., "pass_tds": 0., "rush_yds": 0., "rec": 4., "rec_yds": 45., "snp": .8})})})
        return s.project("KC", "BUF", ["x"], {}, 45, 0, True)["x"]

    def test_past_prop_lines(self):
        men = {}
        self.assertEqual(K.past_factor(men, "a b", "rec_yds"), 1.0)
        for _ in range(3): K.past_add(men, "a b", "rec_yds", K.past_gap("rec_yds", 59.5, .5, 39.5))      # priced 50% higher than we had him
        self.assertTrue(1.1 < K.past_factor(men, "a b", "rec_yds") < 1.225)
        K.past_add(men, "a b", "pass_tds", .5); self.assertEqual(K.past_factor(men, "a b", "pass_tds"), 1.0)
        self.assertEqual(K.past_gap("rec_yds", 500.5, .5, 1), .7); self.assertGreater(K.past_gap("rec", 3.5, .6, 3.5), K.past_gap("rec", 3.5, .4, 3.5))

    def test_yardage_table(self):
        t = PARAMS["nfl"]["rec_yds"]["table"]
        p = [K.over_from_table(t, 50, x) for x in (10, 30, 50, 80, 120)]
        self.assertEqual(p, sorted(p, reverse=True))
        self.assertLess(K.middle(t, 50), 50)
        self.assertAlmostEqual(K.over_from_table(t, 50, K.middle(t, 50)), 0.5, 2)


if __name__ == "__main__":
    unittest.main()
