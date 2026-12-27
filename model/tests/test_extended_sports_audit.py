from datetime import date
import unittest
import pandas as pd
from research.extended_sports_audit import (close_1x2, probability_metrics, soccer_replay, ufc_replay,
                                             cfb_box, cfb_features, pair, blend_prob, early_1x2)

class ExtendedSportsAuditTests(unittest.TestCase):
    def test_closing_not_opening_and_paired(self):
        self.assertIsNone(close_1x2({"AvgH":2,"AvgD":3,"AvgA":4}))
        p=close_1x2({"AvgCH":2,"AvgCD":4,"AvgCA":4})
        self.assertEqual(p,[.5,.25,.25])
        self.assertIsNone(early_1x2({"AvgCH":2,"AvgCD":4,"AvgCA":4}))
        self.assertAlmostEqual(blend_prob([.5,.25,.25],[.7,.2,.1],.15)[0],.53)
        out=probability_metrics([{"actual":0,"a":[.8,.2],"b":[.5,.5]},
                                 {"actual":1,"a":[.8,.2],"b":None}],["a","b"])
        self.assertEqual(out["n"],1)
        self.assertLess(out["a"]["brier"],out["b"]["brier"])

    def test_soccer_current_result_and_xg_not_predictors(self):
        from soccer import LEAGUES
        rows=[{"Date":f"0{i}/09/2024","HomeTeam":"A","AwayTeam":"B","FTHG":2,"FTAG":1,
               "xg1":2.3,"xg2":.8} for i in range(1,7)]
        frame=pd.DataFrame(rows)
        orig=soccer_replay({2024:frame},LEAGUES[0],date(2024,10,1),use_xg=True)
        self.assertEqual(len(orig),2)
        frame.loc[4,["FTHG","FTAG","xg1","xg2"]]=[0,7,.1,9.]
        changed=soccer_replay({2024:frame},LEAGUES[0],date(2024,10,1),use_xg=True)
        self.assertEqual(orig[0]["challenger"],changed[0]["challenger"])
        self.assertNotEqual(orig[1]["challenger"],changed[1]["challenger"])
        self.assertAlmostEqual(sum(orig[0]["challenger"]),1.)

    def test_ufc_round_history_and_result_not_predictor(self):
        events=pd.DataFrame([{"EVENT":f"E{i}","DATE":f"January {i+1}, 2024"} for i in range(4)])
        results=pd.DataFrame([{"EVENT":f"E{i}","BOUT":"Alpha vs. Beta","OUTCOME":"W/L",
                               "URL":f"fight{i}","ROUND":1,"TIME":"5:00"} for i in range(4)])
        stats=pd.DataFrame([{"EVENT":f"E{i}","BOUT":"Alpha vs. Beta","ROUND":"Round 1","FIGHTER":fighter,"SIG.STR.":ss,"TD":td}
                            for i in range(4) for fighter,ss,td in [("Alpha","30 of 50","2 of 3"),("Beta","10 of 35","0 of 3")]])
        self.assertIsNone(pair("5 of 3"))
        orig=ufc_replay(events,results,stats,date(2024,12,31))
        self.assertEqual(len(orig),2)
        self.assertTrue(orig[-1]["defense_ready"])
        results.loc[2,"OUTCOME"]="L/W"
        changed=ufc_replay(events,results,stats,date(2024,12,31))
        self.assertEqual(orig[0]["challenger"],changed[0]["challenger"])
        self.assertNotEqual(orig[1]["challenger"],changed[1]["challenger"])

    def test_cfb_filters_and_same_day(self):
        plays=pd.DataFrame([{"game_id":1,"game_play_number":i,"pos_team_id":10,"def_pos_team_id":20,
                             "rush":True,"pass":False,"EPA":1 if i<20 else 100,
                             "wp_before":.5 if i<20 else .99,"yds_rushed":12,
                             "yds_receiving":0,"kneel_down":False,"period":1,"cleaned_text":"run"}
                            for i in range(21)])
        box=cfb_box(plays)
        self.assertEqual(box.iloc[0].snaps,20)
        self.assertEqual(box.iloc[0].epa,1)
        self.assertEqual(box.iloc[0].pace,21)
        self.assertEqual(box.iloc[0].explosive,1)
        g=pd.DataFrame([{"gid":str(i),"h":"10","a":"20","day":day,"season":2024,"neutral":False}
                        for i,day in [(1,"2024-09-01"),(2,"2024-09-01"),(3,"2024-09-08")]])
        b=pd.DataFrame([{"gid":"1","team":t,"epa":epa,"explosive":.2,"pace":60}
                        for t,epa in [("10",1),("20",0)]])
        f=cfb_features(g,b)
        self.assertEqual(f.loc[0,"epa_history"],0)
        self.assertEqual(f.loc[1,"epa_history"],0)
        self.assertGreater(f.loc[2,"epa_history"],0)

if __name__=="__main__":
    unittest.main()
