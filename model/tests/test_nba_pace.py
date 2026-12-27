import unittest
import pandas as pd
from models.nba_pace import snapshot,games_from_logs
from nba_challenger import candidates

class Pace(unittest.TestCase):
    def test_box_normalization_and_ambiguous_game(self):
        rows=[]
        for gid,match in ((1,("A vs. B","B @ A")),(2,("A @ B","B @ A"))):
            for t,m in zip(("A","B"),match):
                rows.append(dict(game_id=gid,game_date="2026-12-01",team_abbreviation=t,matchup=m,min=265,pts=120,fga=110,oreb=10,tov=10,fta=20,season_type="regular-season"))
        g=games_from_logs(pd.DataFrame(rows),2027)
        self.assertEqual(len(g),1)
        self.assertAlmostEqual(g.iloc[0].pace,118.8*240/265)
    def test_no_future_and_staleness(self):
        rows=[]
        for i in range(50):
            day=(pd.Timestamp("2026-10-01")+pd.Timedelta(days=i)).date().isoformat()
            for h,a,p in (("A","B",95),("C","D",103),("A","D",99)):
                rows.append(dict(home=h,away=a,pace=p,date=day))
        d=pd.DataFrame(rows);prior=snapshot(d,"2026-11-16","A","D");self.assertIsNotNone(prior)
        d.loc[d.date.ge("2026-11-16"),"pace"]=120
        self.assertEqual(prior,snapshot(d,"2026-11-16","A","D"))
        self.assertIsNone(snapshot(d,"2026-12-10","A","D"))
    def test_research_only_and_ensemble_weight(self):
        g={"proj":{"margin_home":3.,"total":225.},"nba_inputs":{"points_per_possession":2.3,"adjusted_pace":{"pace_delta":1.}},
           "ensemble_inputs":{"ensemble":{"total":{"weights":[.5,.5]}}}}
        self.assertAlmostEqual(candidates(g)["opponent_pace_v1"]["total"]["delta"],1.15)
        self.assertEqual(g["proj"]["total"],225.)
if __name__=="__main__":unittest.main()
