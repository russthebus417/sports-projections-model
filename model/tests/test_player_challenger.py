import unittest
import numpy as np
import pandas as pd
from research import player_challenger as P
from research import college_tournament as C

class PlayerTests(unittest.TestCase):
    def test_rotation_uses_completed_prior_days_only(self):
        g=pd.DataFrame([dict(gid="1",season=2025,day="2025-01-01",h="a",a="b"),
                        dict(gid="2",season=2025,day="2025-01-01",h="a",a="c"),
                        dict(gid="3",season=2025,day="2025-01-08",h="a",a="b")])
        def rot(team,point):
            return [(team+str(i),40.,point,point) for i in range(5)]
        b={(g,t):rot(t,20.) for g,t in [("1","a"),("1","b"),("2","a"),("2","c"),("3","a"),("3","b")]}
        f,_=P.build_player_features("ncaab",g,b)
        b[("1","a")]=rot("a",150.); f2,_=P.build_player_features("ncaab",g,b)
        pd.testing.assert_frame_equal(f.iloc[:2],f2.iloc[:2])
        self.assertFalse(f.iloc[2].equals(f2.iloc[2]))
        b[("3","a")]=rot("a",900.); f3,_=P.build_player_features("ncaab",g,b)
        pd.testing.assert_frame_equal(f2,f3)
    def test_partial_team_box_does_not_erase_rotation(self):
        g=pd.DataFrame([dict(gid=str(i),season=2025,day=f"2025-01-0{i}",h="a",a="b") for i in (1,2,3)])
        b={("1",t):[(t+str(i),40.,20.,20.) for i in range(5)] for t in ("a","b")}
        b[("2","a")]=[("a0",40.,1.,1.)]
        f,c=P.build_player_features("ncaab",g,b)
        self.assertEqual(c["2025"]["usable_team_games"],2)
        self.assertEqual(f.iloc[2].player_history_min,1)
    def test_fpi_rejects_future_and_backfilled(self):
        g=pd.DataFrame([dict(gid="1",season=2025,day="2025-10-10",h="1",a="2",neutral=True)])
        rows=[]
        for stamp,computed,value,flag in [
            (20251001040000,"2025-10-01T04:00:00Z",5,True),
            (20251007040000,"2025-10-12T04:00:00Z",50,True),
            (20251008040000,"2025-10-08T04:00:00Z",100,False),
            (20251009040000,"2025-10-09T04:00:00Z",200,True)]:
            for team,v in [(1,value),(2,0)]:
                rows.append(dict(season=2025,team_id=team,fpi=v,last_updated=computed,run_date_time_key=stamp,
                    snapshot_is_contemporaneous=flag,snapshot_out_of_sequence=value==200))
        f,_=P.fpi_forecasts(g,pd.DataFrame(rows))
        self.assertEqual(f.iloc[0].fpi_margin,5.)
    def test_passing_parse(self):
        raw=pd.DataFrame([dict(game_id=1,team_id=2,athlete_id=3,category="passing",completions_passing_attempts="15-30",passing_yards=180,passing_touchdowns=2,interceptions=1)])
        b=P.player_rows("ncaaf",raw)
        self.assertEqual(b[("1","2")],[("3",30.,175.,180.)])
    def test_actual_espn_slash_column(self):
        raw=pd.DataFrame([{"game_id":1,"team_id":2,"athlete_id":3,"category":"passing",
                           "completions/passingAttempts":"15/30","passingYards":"180",
                           "passingTouchdowns":"2","interceptions":"1"}])
        self.assertEqual(P.player_rows("ncaaf",raw)[("1","2")],[("3",30.,175.,180.)])
        raw=raw.rename(columns={"completions/passingAttempts":"passingAttempts"})
        raw["passingAttempts"]=30
        self.assertEqual(P.player_rows("ncaaf",raw)[("1","2")],[("3",30.,175.,180.)])
    def test_player_ablation_and_fpi_weights_fixed(self):
        rng=np.random.default_rng(2);n=360; x=rng.normal(size=n)
        d=pd.DataFrame(dict(gid=np.arange(n).astype(str),season=np.repeat([2024,2025,2026],120),
                            day=pd.date_range("2024-01-01",periods=n),pm=x,margin=x*3,
                            player_value_diff=x,player_history_min=3,fpi_margin=x*2,fpi_as_of="past",om=x*2.5))
        a,r=C.ensemble_tournament(d,"margin","pm","om")
        d.loc[d.season==2026,"margin"]*= -1
        b,_=C.ensemble_tournament(d,"margin","pm","om")
        self.assertEqual(a["weights"],b["weights"])
        self.assertEqual(a["fpi_comparison"]["fpi_weight"],b["fpi_comparison"]["fpi_weight"])
        self.assertIn("player_ablation",a); self.assertIn("ensemble_with_fpi",r)
if __name__=="__main__": unittest.main()
