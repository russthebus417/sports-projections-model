import unittest
from datetime import datetime,timezone,timedelta
import numpy as np
import pandas as pd
from models.mlb_context import posted_order
from models.player_factor_context import hockey_skater_losses
from ice_diamond_challenger import candidates
from run import _mlb_match_schedule
from research.mlb_lineup_study import prepare,replay,rating,get_year,BASE,STATS
import soccer_availability as av

class RosterExpansion(unittest.TestCase):
    def test_match_schedule(self):
        t=datetime(2026,6,12,17,tzinfo=timezone.utc)
        a={"mlb_game_pk":1,"mlb_start_utc":t.isoformat()}
        b={"mlb_game_pk":2,"mlb_start_utc":(t+timedelta(hours=5)).isoformat()}
        self.assertEqual(_mlb_match_schedule([a,b],t)["mlb_game_pk"],1)
        self.assertEqual(_mlb_match_schedule([a,b],t+timedelta(hours=5))["mlb_game_pk"],2)
        self.assertIsNone(_mlb_match_schedule([a,{**a,"mlb_game_pk":3}],t))
        self.assertIsNone(_mlb_match_schedule([a,b],t+timedelta(hours=2)))
    def test_posted_order(self):
        order=list(range(1,10))
        team={"team":{"id":10},"battingOrder":order,"players":{"ID"+str(i):{"person":{"id":i,"fullName":f"Hitter {i}"},"battingOrder":str(i*100)} for i in order}}
        box={"teams":{"away":team}}
        result=posted_order(box,"away",10,{i:.8 for i in order},.72,4.5)
        self.assertEqual(result["status"],"posted");self.assertEqual(result["rated"],9)
        self.assertGreater(result["delta"],0)
        self.assertEqual(posted_order(box,"away",11,{},None,4.5)["status"],"team_mismatch")
        missing=posted_order(box,"away",10,{1:.7},.72,4.5)
        self.assertEqual(missing["status"],"posted");self.assertNotIn("delta",missing)
        team["players"]["ID1"]["battingOrder"]="201"
        self.assertEqual(posted_order(box,"away",10,{},None,4.5)["status"],"order_conflict")
    def test_nhl_coverage(self):
        c={}
        self.assertIsNone(hockey_skater_losses({},[{"player":"Unknown","position":"D","status":"Out"}],20.,lambda _:1.,c))
        self.assertEqual((c["reported"],c["rated"],c["unrated"]),(1,0,1))
        self.assertEqual(c["players"][0]["coverage"],"unmatched_or_ambiguous")
    def test_lineup_source_fixture_and_continuity(self):
        def side(names):return {"confirmed":True,"starters":[{"player_id":f"p_{j}","name":f"Player {j}"} for j in names]}
        payload={"data":{"match_id":"m_1","home_team":{"id":"t_h"},"away_team":{"id":"t_a"},"home":side(range(11)),"away":side(range(11,22))}}
        result=av.pitch_lineup(payload,"m_1","t_h","t_a")
        self.assertEqual(result["status"],"confirmed")
        self.assertEqual(av.pitch_lineup(payload,"m_2","t_h","t_a")["status"],"unavailable")
        payload["data"]["home"]=side(range(1,12))
        other=av.pitch_lineup(payload,"m_1","t_h","t_a")
        self.assertEqual(av.lineup_continuity(other["home"],result,"home","2026-12-25")["retained"],10)
        payload["data"]["home"]["lineup_type"]="lastStarting11"
        self.assertNotEqual(av.pitch_lineup(payload,"m_1","t_h","t_a")["status"],"confirmed")
    def test_confirmed_xi_attack_requires_complete_prior_starts(self):
        from tests.test_soccer_challenger import G, START, NOW, fixtures
        boot={"teams":[{"id":11,"name":"Hull City"},{"id":13,"name":"Leeds"}],"elements":[]}
        lineup={"status":"confirmed"}
        for side,team in (("home",11),("away",13)):
            players=[]
            for j in range(12):
                pid=team*100+j;name=f"Player {pid}"
                p={"id":pid,"team":team,"element_type":1 if j==0 else 4,"first_name":"Player","second_name":str(pid),"minutes":900}
                boot["elements"].append(p)
                if j!=1:players.append(name)
            lineup[side]={"confirmed":True,"players":players}
        def hist(p,*args):
            j=p["id"]%100
            # The historical XI started players 1-10; today's XI replaces 1 with 11.
            n=5 if 1<=j<=9 else 4 if j==10 else 1 if j==11 else 0
            return {"recent_starts":n,"start_minutes":80.,"minutes":900,"attack":9. if j==11 else 1.}
        x=av.confirmed_xi_attack(G,lineup,boot,fixtures(),hist,NOW)
        self.assertIsNotNone(x);self.assertEqual(x["home"]["recent_starts_covered"],50)
        self.assertGreater(x["home"]["delta"],0)
        self.assertIsNone(av.confirmed_xi_attack(G,lineup,boot,fixtures(),lambda p,*a:None if p["id"]==1101 else hist(p,*a),NOW))
        self.assertIsNone(av.confirmed_xi_attack(G,{**lineup,"status":"partial_or_unconfirmed"},boot,fixtures(),hist,NOW))
    def test_blend_not_double_counted(self):
        g={"sport":"mlb","proj":{"margin_home":1.,"total":8.},"ice_diamond_inputs":{"batting_orders":{},"home_lineup":{"delta":.2},"away_lineup":{"delta":0.},"confirmed_order_test":{"margin_delta":.4,"total_delta":.2}},
           "ensemble_inputs":{"ensemble":{"ml":{"weights":[.3,.7]},"total":{"weights":[.5,.5]}}}}
        v=candidates(g)
        self.assertAlmostEqual(v["mlb_confirmed_order"]["margin"]["delta"],.12)
        self.assertAlmostEqual(v["mlb_confirmed_order"]["total"]["delta"],.1)
        self.assertNotIn("mlb_lineups",v)
    def test_season_archive_prefixed_batting_filename(self):
        import tempfile, zipfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            with zipfile.ZipFile(Path(d)/"2025csvs.zip","w") as z:
                z.writestr("2025/2025_batting.csv",",".join(BASE+STATS)+"\n")
                z.writestr("2025/2025_pitching.csv","gid\n")
            self.assertEqual(list(get_year(2025,d).columns),BASE+STATS)
    def test_historical_complete_orders_and_day_batched(self):
        rows=[]
        for day in range(1,26):
            for team,opp,side in (("AAA","BBB","h"),("BBB","AAA","v")):
                for i in range(1,10):
                    row=dict(gid=f"g{day}",id=f"{team}{i}",team=team,b_lp=i,b_seq=1,date=f"2025-04-{day:02d}",vishome=side,opp=opp,gametype="regular",stattype="value")
                    row.update(dict(zip(STATS,[4,4,1,0,0,0,0,0,0,int(i<=4)])));rows.append(row)
        games=prepare(pd.DataFrame(rows));self.assertEqual(len(games),25)
        r,c=replay({2025:games});self.assertEqual(c[2025]["eligible_pairs"],5)
        self.assertTrue(all(x["day"]>="2025-04-21" for x in r))
        # An extreme result on the first forecast day must not change that forecast.
        frame=pd.DataFrame(rows);frame.loc[frame.gid=="g21","b_r"]=1
        revised,_=replay({2025:prepare(frame)})
        self.assertEqual(r[0]["base"],revised[0]["base"])
        self.assertEqual(r[0]["adjust"],revised[0]["adjust"])
if __name__=="__main__":unittest.main()
