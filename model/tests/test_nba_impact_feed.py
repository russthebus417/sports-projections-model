"""The primary NBA player-impact feed must actually be used when it is available."""
import unittest
from unittest import mock

import pandas as pd

from models import nba

IMPACT = pd.DataFrame([dict(player_id=7, as_of=d, o_current_impact=o, d_current_impact=1.0, current_impact=o + 1.0)
                       for d, o in (("2026-12-17", 0.0), ("2026-12-24", 4.0))])
TOTALS = pd.DataFrame([dict(Name="Test Player", TeamAbbreviation="LAL", GamesPlayed=10, Minutes=360, EntityId="7")])


class NbaImpactFeedTests(unittest.TestCase):
    def load(self, impact):
        with mock.patch.object(nba.advanced, "nba_current_impact", impact), \
             mock.patch.object(nba.advanced, "nba_player_totals", return_value=TOTALS):
            return nba.NBAEngine(season="2026-27")._load_player_index()

    def test_primary_feed_is_used_with_latest_rating(self):
        idx = self.load(mock.Mock(return_value=IMPACT))
        self.assertTrue(idx["sdv_loaded"])
        p = idx["by_team_name"][("LAL", "test player")]
        self.assertEqual(p["source"], "sdv_current_impact")
        self.assertAlmostEqual(p["impact_pts"], 5.62, places=2)   # (5.0 + 2.5) * 36/48

    def test_feed_failure_falls_back(self):
        idx = self.load(mock.Mock(side_effect=OSError("down")))
        self.assertTrue(idx["loaded"])
        self.assertFalse(idx["sdv_loaded"])


if __name__ == "__main__":
    unittest.main()
