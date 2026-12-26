import unittest
from research.opponent_challengers import opponent_scores, compare_market, mix

def g(gid, day, h="H", a="A", hs=3, az=2):
    return dict(game_id=gid, game_date=day, home_abbr=h, away_abbr=a,
                home_score=hs, away_score=az, season_end=2026, season=2026)

class TestOpponentChallengers(unittest.TestCase):
    def test_same_day_and_future_cannot_change_predictions(self):
        games = [g("1","2026-01-01"), g("2","2026-01-01",hs=20), g("3","2026-01-02")]
        for sport in ("nhl","mlb"):
            a = opponent_scores(sport, games)
            b = opponent_scores(sport,[g("1","2026-01-01",hs=0), g("2","2026-01-01",hs=0), g("3","2026-01-02",hs=100)])
            self.assertEqual(a["1"],b["1"])
            self.assertEqual(a["2"],b["2"])
            self.assertNotEqual(a["3"],b["3"])
            self.assertEqual(a,opponent_scores(sport,list(reversed(games))))
    def test_duplicate_rejected(self):
        with self.assertRaises(ValueError):
            opponent_scores("mlb",[g("1","2026-01-01"),g("1","2026-01-02")])
    def test_blend_bounds(self):
        self.assertAlmostEqual(mix(.3,.7,.5),.5)
        self.assertAlmostEqual(mix(.3,.7,1),.7)
    def test_selection_never_uses_holdout_or_market(self):
        from datetime import date,timedelta
        rows=[]
        for i in range(400):
            y=i%2
            day=str(date(2025,1,1)+timedelta(days=i))
            rows.append({"date":day,"y":{"ml":y},"pc":{"ml":.5},
                         "models":{"base":{"ml":.5},"alt":{"ml":.5},
                                   "opponent":{"ml":.8 if y else .2}}})
        a=compare_market(rows,"ml","base","alt","2025-09-01")
        for r in rows[243:]:
            r["y"]["ml"]=1-r["y"]["ml"]
            r["pc"]["ml"]=.8
        b=compare_market(rows,"ml","base","alt","2025-09-01")
        self.assertEqual(a["selection"],b["selection"])
        self.assertTrue(a["clear_gain_over_baseline"])
        self.assertFalse(b["clear_gain_over_baseline"])
        self.assertFalse(a["promotion"])
    def test_insufficient(self):
        self.assertEqual(compare_market([],"ml","base","alt","2025-01-01")["status"],"insufficient_data")

if __name__ == "__main__":
    unittest.main()
