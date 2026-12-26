"""A questionable player the model already priced must not be counted again at a generic value."""
from __future__ import annotations
import unittest
from types import SimpleNamespace as N
from models.simulator import extract_questionable_stars


def stars(details, injuries):
    game = N(sport="nba", home=N(abbr="MEM"), away=N(abbr="LAC"))
    return extract_questionable_stars(game, N(sport="nba", adjustments={"home_injury_details": details}), N(injuries={"MEM": injuries}))


class QuestionableTest(unittest.TestCase):
    listed = [{"player": "Deep Bench", "status": "Day-To-Day", "position": "C"}]

    def test_small_known_effect_is_not_replaced_by_a_default(self):
        self.assertEqual(stars([{"player": "Deep Bench", "status": "Day-To-Day", "miss_prob": .5, "base_impact": .3, "applied_pts": .15}], self.listed), [])

    def test_star_is_kept_once_and_unpriced_player_still_uses_the_default(self):
        s = stars([{"player": "Star", "status": "Day-To-Day", "miss_prob": .5, "base_impact": 4, "applied_pts": 2}], [{"player": "Star", "status": "Day-To-Day", "position": "C"}, *self.listed])
        self.assertEqual([(x["player"], x["impact_pts"], x["baked_in_base"]) for x in s], [("Star", 4, True), ("Deep Bench", 2.2, False)])


    def test_nfl_reports_every_listed_player(self):
        from datetime import datetime, timezone
        from models.nfl import NFLEngine
        eng = NFLEngine(season=2025, max_week=1, pbp_df=None, games_df=None); eng._build_player_values = lambda *a: {"qb_val": {}, "snap_mult": {}}
        det = []
        inj = [{"player": "Some Back", "position": "RB", "status": "Questionable"}, {"player": "Third Stringer", "position": "QB", "status": "Questionable"}]
        eng._injury_delta("CIN", "CIN", inj, {"starter"}, datetime.now(timezone.utc), det)
        self.assertEqual([(d["player"], d["base_impact"]) for d in det], [("Some Back", 0.4), ("Third Stringer", 0.0)])
        game = N(sport="nfl", home=N(abbr="CIN"), away=N(abbr="IND"))
        self.assertEqual(extract_questionable_stars(game, N(sport="nfl", adjustments={"home_injury_details": det}), N(injuries={"CIN": inj})), [])


if __name__ == "__main__":
    unittest.main()
