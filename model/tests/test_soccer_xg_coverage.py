from datetime import date,timedelta
import unittest
import pandas as pd
from research.asa_mls import tidy,replay,aliases
from research.pitchapi_probe import probe_shots,pick_league

class SoccerXGTests(unittest.TestCase):
    def test_asa_game_id_date_identity_and_own_goals(self):
        g=[{"game_id":"1","home_team_id":"H","away_team_id":"A","date_time_utc":"2026-05-01 21:00:00 UTC",
            "home_score":2,"away_score":0,"status":"FullTime","season_name":"2026","knockout_game":False}]
        x=[{"game_id":"1","home_team_id":"H","away_team_id":"A","date_time_utc":g[0]["date_time_utc"],
            "home_goals":1,"away_goals":0,"home_team_xgoals":1.4,"away_team_xgoals":.3}]
        d,c=tidy(g,x,date(2026,5,2));self.assertTrue(d.iloc[0].xg_valid)
        self.assertEqual(c["2026"]["paired_xg"],1)
        x[0]["date_time_utc"]="2026-05-02 21:00:00 UTC"
        d,c=tidy(g,x,date(2026,5,2));self.assertFalse(d.iloc[0].xg_valid)

    def test_asa_same_day_future_not_used(self):
        days=[date(2026,4,1)+timedelta(days=i) for i in range(8)]
        rows=[{"day":d,"season_name":"2026","home_team_id":"H","away_team_id":"A","home_score":2,"away_score":1,
               "home_team_xgoals":1.8,"away_team_xgoals":.8,"xg_valid":True} for d in days]
        df=pd.DataFrame(rows)
        orig=replay(df,days[-1])
        df.loc[5,"home_team_xgoals"]=6
        changed=replay(df,days[-1])
        self.assertEqual(orig[0]["xg"],changed[0]["xg"])
        self.assertNotEqual(orig[1]["xg"],changed[1]["xg"])
        self.assertNotIn("city",aliases([{"team_name":"New York City","team_short_name":"City","team_id":"1"},{"team_name":"Other City","team_short_name":"City","team_id":"2"}]))

    def test_pitchapi_coverage_nulls_and_ids(self):
        m={"home_team":{"id":"h"},"away_team":{"id":"a"}}
        shots={"periods":[{"shots":[{"id":"1","team_id":"h","expected_goals":0.2,"x":90,"y":34},{"id":"2","team_id":"a","expected_goals":0,"x":55,"y":30}]}]}
        self.assertTrue(probe_shots(m,shots)["valid"])
        shots["periods"][0]["shots"][1]["expected_goals"]=None
        self.assertFalse(probe_shots(m,shots)["valid"])
        self.assertFalse(probe_shots(m,{"periods":[]})["valid"])
        cats=[{"name":"Premier League","country":"England","id":"1"},{"name":"Premier League","country":"Egypt","id":"2"}]
        self.assertEqual(pick_league(cats,"EPL")["id"],"1")
if __name__=="__main__":unittest.main()
