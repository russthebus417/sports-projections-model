import unittest
import numpy as np
import pandas as pd
from research import college_tournament as C
from research import ensemble as E

class EnsembleTests(unittest.TestCase):
    def setUp(self):
        rng=np.random.default_rng(10); self.y=rng.normal(0,10,200)
        self.x=self.y+rng.normal(0,3,200)
        self.z=self.y+rng.normal(0,3,200)
        self.days=pd.date_range("2025-01-01",periods=200)
    def report(self,actual,duplicate=True):
        dev={"score_only":self.x,"alternative":self.z}
        if duplicate: dev["copy"]=self.x.copy()
        return E.combine(dev,dev,self.y,actual,self.days,C.paired_ci)
    def test_duplicate_has_no_extra_vote(self):
        a,rows,_=self.report(self.y)
        b,other,_=self.report(self.y,False)
        self.assertEqual(a["weights"]["copy"],0)
        self.assertEqual(len(a["clusters"]),2)
        np.testing.assert_allclose(rows.ensemble,other.ensemble)
        self.assertIn("copy",rows)
        self.assertAlmostEqual(sum(a["weights"].values()),1)
        self.assertLess(a["ensemble"]["holdout"]["rmse"],a["model_scores"]["score_only"]["holdout"]["rmse"])
    def test_holdout_cannot_change_weights_or_thresholds(self):
        a,_,_=self.report(self.y); b,_,_=self.report(-self.y)
        self.assertEqual(a["weights"],b["weights"])
        self.assertEqual(a["clusters"],b["clusters"])
        self.assertEqual(a["disagreement_cutoffs"],b["disagreement_cutoffs"])
        self.assertNotEqual(a["ensemble"]["holdout"],b["ensemble"]["holdout"])
    def test_cfb_hyphen_and_camel_case(self):
        raw=pd.DataFrame([dict(gameId=1,teamId=2,completionAttempts="15-30",rushingAttempts=20,
             totalYards=300,netPassingYards=180,rushingYards=120,turnovers=1)])
        box=C.box_lookup("ncaaf",raw)[("1","2")]
        f=C.box_features("ncaaf",box,{},24)
        self.assertEqual(f["eff"],6.)
        self.assertEqual(f["pace"],50.)
        self.assertEqual(f["pass_"],6.)
    def test_dates_separate_model_selection_and_ensemble(self):
        rng=np.random.default_rng(9); n=300; x=rng.normal(size=n)
        d=pd.DataFrame(dict(gid=np.arange(n).astype(str),season=np.repeat([2024,2025,2026],100),
                            day=pd.date_range("2024-01-01",periods=n),pm=x,margin=4*x,
                            efficiency_x=x,pace_missing=0.,om=2*x,cm=3*x))
        a,rows=C.ensemble_tournament(d,"margin","pm","om")
        d.loc[d.season==2026,"margin"]*= -1
        b,_=C.ensemble_tournament(d,"margin","pm","om")
        self.assertEqual(a["weights"],b["weights"])
        self.assertEqual(a["candidate_settings"],b["candidate_settings"])
        self.assertEqual(a["market_comparison"]["model_weight"],b["market_comparison"]["model_weight"])
        self.assertNotIn("pace",rows)
        self.assertIn("market_open",rows)
        self.assertIn("direct_box",rows)
        self.assertEqual(len(rows),100)
if __name__=="__main__": unittest.main()
