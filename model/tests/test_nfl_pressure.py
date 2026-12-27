import unittest
import pandas as pd
from models.nfl_pressure import weekly_pressure,ratings,effects,ol_penalty
from football_challenger import candidates

class PressureTest(unittest.TestCase):
    def data(self):
        rows=[]
        for w in range(1,7):
            for h,a in (("A","B"),("B","A"),("C","D"),("D","C"),("A","D"),("C","B")):
                for n in range(50):
                    hit=int(n<(20 if h=="A" or a=="B" else 5))
                    rows.append(dict(season=2025,week=w,posteam=h,defteam=a,qb_dropback=1,qb_hit=hit,sack=hit,play_type="pass"))
        return pd.DataFrame(rows)
    def test_no_double_count_and_no_future(self):
        d=self.data(); agg=weekly_pressure(d)
        self.assertEqual(int(agg.hits.sum()),int(d.qb_hit.sum()))
        one=ratings(agg,2025,5)
        d.loc[d.week>=5,["qb_hit","sack"]]=1
        self.assertEqual(one,ratings(weekly_pressure(d),2025,5))
        self.assertGreater(one["A"]["vulnerability"],one["C"]["vulnerability"])
        self.assertGreater(one["B"]["disruption"],one["D"]["disruption"])
        self.assertIsNone(effects(one,"A","UNKNOWN"))
    def test_injury_interaction_and_isolation(self):
        r=ratings(weekly_pressure(self.data()),2025,6)
        no=effects(r,"A","B")
        yes=effects(r,"A","B",1.,0.)
        self.assertLess(yes["ol_margin"],0);self.assertEqual(no["pressure_margin"],yes["pressure_margin"])
        self.assertLessEqual(abs(yes["pressure_margin"]),1.5)
        self.assertEqual(ol_penalty([{"position":"OT","applied_pts":.7},{"position":"QB","applied_pts":5.}]),.7)
        g={"sport":"nfl","proj":{"margin_home":3.,"total":45.},"football_inputs":{"pressure":yes}}
        c=candidates(g,{"status":"venue_unavailable"})
        self.assertIn("pressure_with_ol_v1",c)
        self.assertEqual(g["proj"]["margin_home"],3.)
        self.assertNotIn("pressure_matchup_v1",candidates({**g,"sport":"ncaaf"},{"status":"venue_unavailable"}))
    def test_missing_flags_fail_closed(self):
        d=self.data().head(4);d["qb_hit"]=None
        self.assertTrue(weekly_pressure(d).empty)
        self.assertTrue(weekly_pressure(d.drop(columns="sack")).empty)
if __name__=="__main__":unittest.main()
