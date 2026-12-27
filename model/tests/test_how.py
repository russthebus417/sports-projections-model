"""The pieces must add up to the published number."""
import unittest
from datetime import datetime, timezone

import how
from models import nba_lineup as L
from models.base import Projection
from models.elo import EloRatingEngine
from models.pipeline import canonical_ensemble_blend

W = {k: {"weights": [.3, .7], "mode": "logit", "temperature": 1.0, "s_ref": .06} for k in ("ml", "spread", "total")}


class HowTest(unittest.TestCase):
    def test_blend_adds_up_in_every_sport(self):
        for sport, m, tot in (("nfl", 6.0, 44.0), ("nba", 6.0, 225.0), ("nhl", .4, 6.1)):
            for neutral in (False, True):
                e = EloRatingEngine(sport); e.update("AAA", "BBB", 30, 10); qb = 4.0 if sport == "nfl" else 0.0
                adj = {"how": {"pieces": [("team", m - 1), ("home", 1.0)], "notes": {"x": 1}}, **({"internal_weight_research": {"qb_elo_margin": qb}} if qb else {})}
                p = Projection(sport=sport, event_id="1", model_name="m", proj_margin_home=m, proj_total=tot, home_win_prob=.6, proj_home_score=3, proj_away_score=2, adjustments=adj)
                got = canonical_ensemble_blend(sport, p, e.predict("AAA", "BBB", neutral=neutral, player_margin_delta=qb), W); x = got.adjustments["how_final"]; parts = dict(x["pieces"])
                self.assertAlmostEqual(sum(parts.values()), got.proj_margin_home, 2); self.assertEqual(x["notes"], {"x": 1})
                self.assertLess(abs(parts.get("other", 0)), .06 if sport == "nhl" else .02, sport)
                if qb: self.assertAlmostEqual(parts["qb"], 2.0)
                if neutral: self.assertAlmostEqual(parts["home"], (.5 if qb else .3) * 1.0)

    def test_nba_pieces_match_the_model(self):
        v = lambda a, b, c, d: {"season": a, "recent": b, "usual": c, "lineup": d}; rest = lambda b, t, r: {"b2b": b, "three_in_4": t, "rest_days": r}
        h, a, hr, ar = v(5, 4, 8, 6), v(-2, 1, 3, 3.5), rest(True, False, 0), rest(False, True, 2)
        for neutral in (False, True):
            p = dict(L.pieces(h, a, hr, ar, neutral, "DEN", (9.0, 3.5)))
            self.assertAlmostEqual(sum(p.values()), L.margin(h, a, hr, ar, neutral, "DEN")); self.assertAlmostEqual(p["missing"], L.COEF[7] * -3.0)

    def test_the_simulation_can_shift_the_margin(self):
        x = how.settle(how.finish([("shots", -.2), ("home", .11)], -.32), -.38)
        self.assertEqual(x["margin_home"], -.38); self.assertAlmostEqual(sum(v for _, v in x["pieces"]), -.38)

    def test_no_player_ids(self):
        from models.nfl import how_names
        self.assertEqual((how_names("Carson Beck"), how_names(None), how_names(float("nan"))), (["Carson Beck"], [], []))

    def test_names(self):
        d = [{"player": "A", "applied_pts": 2, "miss_prob": 1}, {"player": "B", "applied_pts": 3, "miss_prob": .5}, {"player": "C", "applied_pts": .1, "miss_prob": 1}, {"player": "Q", "position": "QB", "applied_pts": 9}]
        self.assertEqual(how.names(d), ["B (may play)", "A"])


if __name__ == "__main__":
    unittest.main()
