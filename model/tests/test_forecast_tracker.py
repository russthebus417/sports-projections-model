import unittest
from datetime import datetime,timezone
from forecast_tracker import update,comparison,blend
class TrackerTest(unittest.TestCase):
    def g(self):
        return {"sport":"ncaaf","event_id":"1","start_utc":"2026-12-26T20:00:00Z","snapshot_captured_at":"2026-12-26T16:00:00Z",
                "away":{"abbr":"UVA"},"home":{"abbr":"NU"},"proj":{"margin_home":3.6,"total":46.7,"home_win_prob":.59},
                "model_weight":{"spread":0,"total":0,"moneyline":0},"markets":[
                    {"market":"spread","consensus":{"line":-1.0}},{"market":"total","consensus":{"line":45.5}},
                    {"market":"moneyline","consensus":{"fair_prob_b":.5}}]}
    def time(self,h): return datetime(2026,12,26,h,tzinfo=timezone.utc)
    def test_zero_weight(self):
        c=comparison(self.g());self.assertEqual(c["win"]["model"],.59); self.assertEqual(c["win"]["calibrated"],.5)
        self.assertEqual(c["margin"]["market"],1.0);self.assertEqual(c["total"]["calibrated"],45.5)
    def test_freeze_and_grade(self):
        g=self.g();d,ledger=update({"slate":[g]}, {},self.time(17))
        g["proj"]["margin_home"]=12;g["model_weight"]["spread"]=1
        _,ledger=update({"slate":[g]},ledger,self.time(18))
        self.assertEqual(ledger["games"]["ncaaf:1"]["metrics"]["margin"]["model"],3.6)
        g["result"]={"home_score":24,"away_score":20}
        d,ledger=update({"recent":[g]},ledger,self.time(23))
        self.assertEqual(d["forecast_tracker"]["sports"]["ncaaf"]["margin"],{"n":1,"model":.4,"market":3.,"calibrated":3.})
        self.assertEqual(d["forecast_tracker"]["sports"]["ncaaf"]["win"]["market"],25.)
    def test_reject_future_or_missing_snapshot(self):
        g=self.g();_,l=update({"slate":[g]}, {},self.time(16).replace(hour=15));self.assertFalse(l["games"])
        _,l=update({"slate":[g]}, {},self.time(20));self.assertFalse(l["games"])
        del g["snapshot_captured_at"];_,l=update({"slate":[g]}, {},self.time(17));self.assertFalse(l["games"])
    def test_missing_and_blend(self):
        g=self.g();g["model_weight"].pop("moneyline")
        self.assertIsNone(comparison(g)["win"]["calibrated"])
        self.assertGreater(blend(.7,.5,.4,True),.5);self.assertLess(blend(.7,.5,.4,True),.7)
if __name__=="__main__":unittest.main()
