import unittest
import pandas as pd
from models import nhl_skaters as K
from models.adjustments import injury_miss_prob as chance

def row(name, pos="C", gp=36, mins=21, pts=45, team="EDM", sit="all"): return dict(name=name, team=team, position=pos, situation=sit, games_played=gp, icetime=gp * mins * 60, I_F_points=pts)


class Skaters(unittest.TestCase):
    def setUp(self): self.men = K.rows(pd.DataFrame([row("Star Center"), row("Star Center", sit="5on5", mins=15), row("Fourth Liner", mins=9, pts=4), row("Top Pair", "D", mins=25, pts=20), row("Hurt Early", gp=4, pts=6), row("Half Year", gp=18, pts=22), row("Two Men"), row("Two Men", "D")]))["EDM"]
    def one(self, name, status="Out", pos="C"): return K.price(self.men, 36, [{"player": name, "status": status, "position": pos}], chance)

    def test_size_and_order(self):
        star, four, d, half = (self.one(n)["margin"] for n in ("Star Center", "Fourth Liner", "Top Pair", "Half Year"))
        self.assertTrue(.15 < star < .25, star); self.assertLess(four, .01); self.assertTrue(.07 < d < .12, d); self.assertLess(half, .62 * star)
        self.assertAlmostEqual(self.one("Star Center", "Day-To-Day")["margin"], star / 2, places=3)

    def test_unknown_is_shown_but_not_priced(self):
        for n, why in (("Hurt Early", "Fewer than 5"), ("Nobody", "Not matched"), ("Two Men", "Not matched")): r = self.one(n); self.assertEqual(r["margin"], 0); self.assertIn(why, r["players"][0]["source"])
        self.assertEqual(self.one("Star Center", "Active")["players"], []); self.assertEqual(self.one("Star Center", pos="G")["players"], [])
        self.assertEqual(K.price(self.men, 8, [{"player": "Star Center", "status": "Out"}], chance)["margin"], 0)

    def test_totals_only_past_an_ordinary_list(self):
        self.assertGreater(self.one("Star Center")["total"], 0); self.assertEqual(self.one("Top Pair")["total"], 0)
        many = K.price({f"p{i}": self.men["starcenter"] for i in range(12)}, 36, [{"player": f"p{i}", "status": "Out"} for i in range(12)], chance); self.assertEqual((many["margin"], many["total"]), (1.0, .5))


if __name__ == "__main__":
    unittest.main()
