import unittest
import numpy as np
import pandas as pd
from research import college_tournament as T

class TournamentTests(unittest.TestCase):
    def test_no_same_day_or_future_leak(self):
        g=pd.DataFrame([
            dict(gid="1",season=2025,day="2025-01-01",h="a",a="b",hs=30,as_=20,neutral=False),
            dict(gid="2",season=2025,day="2025-01-01",h="a",a="c",hs=35,as_=10,neutral=False),
            dict(gid="3",season=2025,day="2025-01-08",h="a",a="b",hs=25,as_=15,neutral=False)])
        def box(y):
            return dict(total_yards=y,completion_attempts="10/20",net_passing_yards=100,rushing_attempts=20,rushing_yards=y-100,turnovers=1)
        b={("1","a"):box(300),("1","b"):box(200),("2","a"):box(300),("2","c"):box(100),("3","a"):box(200),("3","b"):box(100)}
        f,n=T.build_features("ncaaf",g,b)
        self.assertEqual(n,3)
        b[("1","a")]=box(900); changed,_=T.build_features("ncaaf",g,b)
        pd.testing.assert_frame_equal(f.iloc[:2],changed.iloc[:2])
        self.assertFalse(f.iloc[2].equals(changed.iloc[2]))
        b[("3","a")]=box(9999); changed2,_=T.build_features("ncaaf",g,b)
        pd.testing.assert_frame_equal(changed,changed2)
    def test_validation_only_selection(self):
        rng=np.random.default_rng(4); n=300
        x=rng.normal(size=n)
        d=pd.DataFrame(dict(season=np.repeat([2024,2025,2026],100),day=pd.date_range("2024-01-01",periods=n),pm=0.,
                            margin=4*x,efficiency_x=x,om=1.,cm=2.))
        a=T.league_tournament(d,"margin","pm",["om"])
        self.assertEqual(a["validation_winner"],"efficiency")
        d.loc[d.season==2026,"margin"]*= -1
        b=T.league_tournament(d,"margin","pm",["om"])
        self.assertEqual(a["validation_winner"],b["validation_winner"])
        self.assertEqual(a["candidates"]["efficiency"]["settings"],b["candidates"]["efficiency"]["settings"])
        self.assertEqual(a["reference_comparisons"]["om"]["model_weight"],b["reference_comparisons"]["om"]["model_weight"])
        self.assertGreater(b["candidates"]["efficiency"]["holdout"]["rmse"],a["candidates"]["efficiency"]["holdout"]["rmse"])
    def test_basketball_possessions(self):
        r=dict(field_goals_attempted=60,field_goals_made=28,three_point_field_goals_made=8,free_throws_attempted=20,offensive_rebounds=10,total_turnovers=12)
        f=T.box_features("ncaab",r,dict(defensive_rebounds=30),80)
        self.assertAlmostEqual(f["pace"],70.8)
        self.assertAlmostEqual(f["efg"],32/60)
        self.assertEqual(f["orb"],.25)

if __name__=="__main__": unittest.main()
