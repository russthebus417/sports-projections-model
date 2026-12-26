"""Offline tests for the NFL margin rating."""
from __future__ import annotations
import unittest
import pandas as pd
from models import nfl_rating as N


def season(week_max=8, qb="A1"):
    rows = []
    for w in range(1, week_max + 1):
        for h, a, d in (("AAA", "BBB", 10), ("CCC", "DDD", 0)) if w % 2 else (("BBB", "CCC", -7), ("DDD", "AAA", -10)):
            rows.append(dict(season=2026, week=w, home_team=h, away_team=a, home_score=20 + d, away_score=20, location="Home",
                             home_qb_id=qb if h == "AAA" else h[0] + "1", away_qb_id=qb if a == "AAA" else a[0] + "1"))
    return pd.DataFrame(rows)


PASSES = pd.DataFrame([dict(season=2026, week=w, team="AAA", qb=q, e=e, n=n) for w in range(1, 9) for q, e, n in (("A1", 12.0, 35.0), ("A2", -2.0, 3.0))])


class RatingTest(unittest.TestCase):
    def test_better_team_and_no_look_ahead(self):
        r = N.NFLRating(season(), PASSES, 2026, 9)
        self.assertGreater(r.margin("AAA", "BBB", 0, 0), r.margin("BBB", "AAA", 0, 0))
        self.assertIsNone(r.margin("AAA", "ZZZ", 0, 0))
        g = season(); late = g["week"] >= 5; g2 = g.copy(); g2.loc[late, "home_score"] = 99
        self.assertEqual(N.NFLRating(g, PASSES, 2026, 5).team, N.NFLRating(g2, PASSES, 2026, 5).team)

    def test_quarterback_out(self):
        r = N.NFLRating(season(), PASSES, 2026, 9)
        full, q = r.tonight("AAA", {}); self.assertEqual(q, "A1")
        half, _ = r.tonight("AAA", {"A1": .5}); out, _ = r.tonight("AAA", {"A1": 1.0})
        self.assertGreater(full, half); self.assertGreater(half, out); self.assertAlmostEqual(out, r.value("A2"))

    def test_usual_starter_returns_only_after_an_injury(self):
        g = season(); g.loc[(g["week"] == 8) & (g["away_team"] == "AAA"), "away_qb_id"] = "A2"
        r = N.NFLRating(g, PASSES, 2026, 9)
        self.assertEqual(r.tonight("AAA", {})[1], "A2")                    # benched: the new starter stays
        self.assertEqual(r.tonight("AAA", {}, {"A1"})[1], "A1")            # hurt last week, healthy now
        self.assertEqual(r.tonight("AAA", {"A1": 1.0}, {"A1"})[1], "A2")

    def test_state_file(self):
        s = N._state(); self.assertEqual(s["season"], 2025); self.assertGreater(len(s["qb"]), 60)


if __name__ == "__main__":
    unittest.main()
