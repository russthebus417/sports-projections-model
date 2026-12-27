from datetime import datetime,timezone,timedelta
import unittest
from weight_research import evaluate,choose,mix
from weight_challenger import forecasts,update
from models.elo import EloRatingEngine
from models.park_research import historical_factor,park_forecast,add_game

class WeightResearchTests(unittest.TestCase):
    def game(self):
        now=datetime(2026,12,27,tzinfo=timezone.utc)
        return now,{"sport":"nfl","event_id":"x","home":{"abbr":"H"},"away":{"abbr":"A"},"start_utc":(now+timedelta(hours=2)).isoformat(),"snapshot_captured_at":now.isoformat(),"ensemble_inputs":{"model_A":{"margin":8,"total":48,"ml_home":.7},"model_B_elo":{"margin":2,"total":42,"ml_home":.55},"ensemble":{"ml":{"weights":[.3,.7],"temperature":1},"total":{"weights":[.5,.5]}}},"markets":[{"market":"spread","consensus":{"line":-3}},{"market":"total","consensus":{"line":45}},{"market":"moneyline","consensus":{"fair_prob_b":.6}}]}
    def test_mix(self):
        self.assertEqual(mix(8,2,.5,"margin"),5)
        self.assertAlmostEqual(mix(.7,.4,0,"win"),.4)
        self.assertAlmostEqual(mix(.7,.4,1,"win"),.7)
        self.assertIsNone(mix(.7,.4,2,"win"))
        rows=[{"a":5,"b":2,"actual":5,"market":4} for _ in range(100)]
        self.assertEqual(choose(rows,.3,"margin"),1)
        self.assertEqual(evaluate(rows,.3,"margin")["n"],100)
    def test_frozen_first_and_grade(self):
        now,g=self.game()
        self.assertAlmostEqual(forecasts(g)["margin"]["values"]["incumbent"],3.8)
        self.assertAlmostEqual(forecasts(g)["margin"]["values"]["a_65"],5.9)
        d,l=update({"slate":[g]}, {},now)
        self.assertEqual(len(l["records"]),3)
        g["ensemble_inputs"]["model_A"]["margin"]=20
        update({"slate":[g]},l,now)
        self.assertAlmostEqual(list(l["records"].values())[0]["values"]["a_65"],5.9)
        g["result"]={"home_score":27,"away_score":20};g["status"]="STATUS_FINAL"
        d,l=update({"recent":[g]},l,now+timedelta(hours=5))
        m=d["weight_challenger_results"]["sports"]["nfl"]["margin"]
        self.assertEqual(m["graded"],1);self.assertAlmostEqual(m["scores"]["a_65"],1.1)
        self.assertEqual(update({"slate":[g]}, {},now+timedelta(hours=5))[1]["records"],{})
    def test_missing_and_fallback(self):
        now,g=self.game()
        g["ensemble_inputs"]["ensemble"]["fallback_weights_used"]=True
        self.assertEqual(forecasts(g),{})
        g["ensemble_inputs"]["ensemble"]["fallback_weights_used"]=False
        g["carried_snapshot"]=True
        self.assertEqual(update({"slate":[g]}, {},now)[1]["records"],{})
    def test_park_only_score_model_changes(self):
        raw=EloRatingEngine("mlb");corrected=EloRatingEngine("mlb")
        cov={};row={"home_abbr":"COL","away_abbr":"SF","home_score":7,"away_score":6,"home_park_verified":True}
        self.assertEqual(historical_factor({**row,"home_park_verified":False}),(1.,False))
        for _ in range(12):
            raw.update("COL","SF",7,6)
            add_game(corrected,cov,row)
        self.assertEqual(raw.ratings,corrected.ratings)
        self.assertLess(corrected.lg_team_score,raw.lg_team_score)
        self.assertIsNotNone(park_forecast(corrected,cov,"COL","SF"))
        self.assertIsNone(park_forecast(corrected,{"COL":(12,8),"SF":(12,12)},"COL","SF"))
    def test_qb_residual_not_double_counted(self):
        now,g=self.game()
        g["ensemble_inputs"]["internal_weight_research"]={"qb_margin_delta":-2}
        _,l=update({"slate":[g]}, {},now)
        q=next(r for r in l["records"].values() if r["metric"]=="qb_margin")
        self.assertAlmostEqual(q["values"]["qb_passthrough"],2.4)
        g["result"]={"home_score":27,"away_score":20};g["status"]="STATUS_FINAL"
        d,l=update({"recent":[g]},l,now+timedelta(hours=5))
        self.assertAlmostEqual(d["weight_challenger_results"]["sports"]["nfl"]["qb_margin"]["scores"]["qb_passthrough"],4.6)
    def test_park_separate_pair(self):
        now,g=self.game();g["sport"]="mlb"
        g["ensemble_inputs"]["mlb_park_research"]={"total":40}
        _,l=update({"slate":[g]}, {},now)
        self.assertEqual(len(l["records"]),4)
        p=next(r for r in l["records"].values() if r["metric"]=="park_total")
        self.assertEqual(p["values"]["park_neutral_elo"],44)
if __name__=="__main__":unittest.main()
