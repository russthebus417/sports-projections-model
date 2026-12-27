"""Ranks for the Matchup tab: 1 is always best, whichever way the stat runs."""
import json
import math
import unittest
from datetime import date

import college as C
import matchup as M
import soccer_xg as X
from models.nba import NBAEngine
from models.nfl import NFLEngine
from models.nhl import NHLEngine
from tests.test_college_hoops import season
from models import college_hoops as K

T = [f"t{i}" for i in range(12)]


class MatchupTest(unittest.TestCase):
    def test_ranks(self):
        self.assertEqual(M.ranks({"a": 3, "b": 1, "c": 3, "d": None, "e": math.nan}), {"a": 1, "c": 1, "b": 3}); self.assertEqual(M.ranks({"a": 3, "b": 1}, False), {"b": 1, "a": 2})
        good, up = {t: 12 - i for i, t in enumerate(T)}, {t: i for i, t in enumerate(T)}      # t0 is best on offense and allows least
        x = M.build("t0", "t11", [("Passing", good, up)], [("Yards", good, True, str), ("Style", good, None, str), ("Gone", {"t0": 1}, True, str)]); self.assertEqual((x["of"], x["away"], x["home"]), (12, [["Passing", 12, 1]], [["Passing", 1, 12]])); self.assertEqual(x["more"], [["Yards", "1", 12, "12", 1], ["Style", "1", None, "12", None]])
        self.assertIsNone(M.build("t0", "nobody", [("Passing", good, up)]))

    def test_each_pro_sport(self):
        nfl = {t: {"off_sr": .5 - i / 100, "def_sr": .4 + i / 100, "plays_off": 60., "style": {"off_pass": .2 - i / 50, "def_pass": i / 50, "off_rush": -i / 50, "def_rush": i / 50, "pass_share": .6}} for i, t in enumerate(T)}; m = NFLEngine._matchup(nfl, "t0", "t11"); self.assertEqual([r[1:] for r in m["home"]], [[1, 12]] * 3); json.dumps(m)
        nhl = {t: {"xgf60": 3 - i / 10, "xga60": 2 + i / 10, "danger_for": 9. - i, "danger_against": 1. + i, "pp_xgf60": 9. - i, "pk_xga60": 5. + i, "real_pp": True, "real_pk": True} for i, t in enumerate(T)}; m = NHLEngine._matchup(nhl, "t0", "t11", {"name": "H", "gsax60": .2}, {"name": "A", "gsax60": -.1}); self.assertEqual([r[1:] for r in m["away"]], [[12, 1]] * 3); self.assertEqual(m["more"][0][1:], ["A -0.10", None, "H +0.20", None])
        nba = type("N", (), {"_ratings": {"teams": {t: {"ortg": 120. - i, "drtg": 108. + i, "pace": 99.} for i, t in enumerate(T)}, "box": {t: {"three": .4 - i / 100, "tov": 12. + i} for i, t in enumerate(T)}}})(); m = NBAEngine._matchup(nba, "t0", "t11"); self.assertEqual(m["home"], [["Scoring", 1, 12]]); self.assertIn(["Turnovers a game", "23.0", 12, "12.0", 1], m["more"])
        self.assertIsNone(NFLEngine._matchup({}, "a", "b"))

    def test_college_and_soccer(self):
        g, box, good = season(60, 30); box = box.assign(fgm=26., drb=25.); r = K.HoopsRating(K.enrich(g, box), "2027-01-20"); r.stats = K.season_stats(g, box, "2027-01-20"); self.assertAlmostEqual(r.stats["1"]["tov"], 12 / 70.8)
        m = C.versus("ncaab", {"home": {"id": "1"}, "away": {"id": "60"}}, r); self.assertLess(m["home"][0][1], 15); self.assertGreater(m["away"][0][1], 45); self.assertEqual(len(m["home"]), 5); json.dumps(m)
        rr = X.Ratings(X.load(None), date(2026, 12, 27)); s = rr.versus("EPL", {"team_id": "360", "name": "Manchester United"}, {"team_id": "393", "name": "Nottingham Forest"}); self.assertEqual((s["of"], len(s["away"])), (20, 3)); self.assertRegex(s["more"][0][1], "^[WDL]{5}$"); self.assertIsNone(rr.versus("UCL", {}, {})); json.dumps(s); print(s)


if __name__ == "__main__":
    unittest.main()
