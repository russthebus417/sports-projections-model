"""Offline test for standings parsing."""
import unittest

import team_stats


class TeamStatsTests(unittest.TestCase):
    def test_parse(self):
        def team(abbr, overall, pf, pa, **k):
            stats = [{"name": "overall", "displayValue": overall}, {"name": "pointsFor", "displayValue": pf}, {"name": "pointsAgainst", "displayValue": pa}]
            return {"team": {"abbreviation": abbr, "displayName": abbr}, "stats": stats + [{"name": n, "displayValue": v} for n, v in k.items()]}
        entries = [team("AAA", "10-10", "2,000", "2,100", streak="L1"), team("CAR", "27-6-3, 57 PTS", "143", "77", **{"Last Ten Games": "7-3-0, 0 PTS", "Home": "13-2-2"}), team("NEW", "0-0", "0", "0")]
        rows = team_stats.parse({"children": [{"name": "East", "children": [{"name": "Metro", "standings": {"entries": entries}}]}]})
        self.assertEqual([r["abbr"] for r in rows], ["CAR", "AAA"])       # best first, unplayed teams left out
        self.assertEqual((rows[0]["record"], rows[0]["last10"], rows[0]["home"], rows[0]["scored"], rows[0]["win_pct"]), ("27-6-3", "7-3-0", "13-2-2", 3.97, 0.7917))
        self.assertEqual((rows[1]["scored"], rows[1]["allowed"], rows[1]["last10"]), (100, 105, None))


if __name__ == "__main__":
    unittest.main()
