from datetime import date,timedelta
import unittest
import pandas as pd
from research.asa_mls import tidy,replay,aliases
from research import pitchapi_study as S, soccer_ratings as SR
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
        coded=[{"name":"Premier League","country_code":c,"id":c} for c in ("ENG","EGY","RUS")];self.assertEqual(pick_league(coded,"EPL")["id"],"ENG")
        self.assertEqual(pick_league([{"name":"Bundesliga","country_code":c,"id":c} for c in ("AUT","GER")],"Bundesliga")["id"],"GER")

class PitchStudyTests(unittest.TestCase):
    def shots(self,h,a,**extra):
        s=lambda i,t,v:{"id":f"{t}{i}","team_id":t,"expected_goals":v,"minute":10+i}
        return {"periods":[{"shots":[*(s(i,"h",h/4) for i in range(4)),s(5,"a",a),{**s(6,"a",0.),**extra}]}]}
    def test_team_xg(self):
        m={"home_team":{"id":"h"},"away_team":{"id":"a"}}
        self.assertEqual(S.team_xg(m,self.shots(.8,.3)),[.8,.3,False])
        self.assertEqual(S.team_xg(m,self.shots(.8,.3,is_own_goal=True,expected_goals=None)),[.8,.3,False])
        self.assertIsNone(S.team_xg(m,self.shots(.8,.3,expected_goals=None)));self.assertIsNone(S.team_xg(m,{"periods":[]}))
        self.assertTrue(S.team_xg(m,self.shots(.8,.3,minute=105))[2]);self.assertFalse(S.team_xg(m,self.shots(.8,.3,minute=90,minute_added=4))[2])
    def test_whole_study_with_a_stand_in_service(self):
        teams=[f"t{i}" for i in range(6)];sent=[]
        ms=[{"id":f"m{d}-{i}","status":"finished","time_utc":f"2026-{8+d//28:02d}-{1+d%28:02d}T15:00:00Z","home_team":{"id":teams[(i+d)%6]},"away_team":{"id":teams[(i+d+3)%6]},"score_home":(d+i)%3,"score_away":i%2} for d in range(40) for i in range(3)]
        class R:
            headers={}
            def __init__(s,c,d=None):s.status_code=c;s.d=d
            def json(s):return {"data":s.d}
        class Fake:
            headers={}
            def get(s,url,params=None,timeout=None):
                sent.append(url)
                if url.endswith("/leagues"):return R(200,[{"id":"L","name":"Premier League","country":"England","seasons":["2024/2025","2025/2026","2026/2027"]}])
                if url.endswith("/matches"):return R(200,ms) if params["season"]=="2026/2027" else R(403)
                m=next(x for x in ms if x["id"]==url.split("/")[-2])
                return R(200,{"periods":[{"shots":[*({"id":str(i),"team_id":m["home_team"]["id"],"expected_goals":.2,"minute":5} for i in range(3)),*({"id":"a"+str(i),"team_id":m["away_team"]["id"],"expected_goals":.2,"minute":9} for i in range(2))]}]})
        store={};r=S.study(S.Client("secret-value",Fake(),per_minute=1e9),date(2026,12,27),store)
        self.assertEqual(r["leagues"]["EPL"]["coverage"],{"2026/2027":{"finished":120,"with_xg":120}});self.assertEqual(r["leagues"]["MLS"]["status"],"league not found")
        out=SR.run(r["_frames"],SR.GRID[:2],odds=lambda code:None);self.assertGreater(out["tests"]["this_season"]["n"],20);self.assertIn("new",out["tests"]["this_season"])
        self.assertGreater(r["all"]["n"],50);self.assertIn("gain",r["xg_vs_live"]);self.assertNotIn("secret-value",str(r)+str(store));n=len(sent)
        S.study(S.Client("k",Fake(),per_minute=1e9),date(2026,12,27),store);self.assertLess(len(sent)-n,10)      # saved matches aren't fetched again
    def test_ratings_find_the_better_team(self):
        import numpy as np
        h=np.array([0,1,2,3,0,1,2,3,0,2]*6);w=np.array([1,2,3,0,2,3,0,1,3,1]*6);q=np.array([.4,.1,-.1,-.4]);yh=1.5*np.exp(q[h]-q[w]);ya=1.2*np.exp(q[w]-q[h])
        lh,la=SR.fit(h,w,yh,ya,np.ones(len(h)),4,1.,.0)(np.array([0,3]),np.array([3,0]));self.assertGreater(lh[0],2.2);self.assertLess(la[0],.8);self.assertGreater(la[1],lh[1])
if __name__=="__main__":unittest.main()
