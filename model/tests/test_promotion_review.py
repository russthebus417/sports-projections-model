import unittest
from datetime import timedelta
from research.promotion_review import review, CONFIRM_FROM
from research.mlb_total_small import evaluate, FACTORS, fit_residual
import pandas as pd
import numpy as np

class Tests(unittest.TestCase):
    def test_version_and_time(self):
        def game(i,version="v1"):
            cap=CONFIRM_FROM+timedelta(days=i//8)
            start=cap+timedelta(hours=1)
            return {"sport":"nba","start_utc":start.isoformat(),"result":{"home":100,"away":90},
                    "metrics":{"margin":{"model":10,"market":0,"captured_at":cap.isoformat(),"recorded_at":cap.isoformat(),"model_version":version}}}
        games={str(i):game(i) for i in range(248)}
        games["late"]=game(1); games["late"]["metrics"]["margin"]["recorded_at"]=games["late"]["start_utc"]
        games["other"]=game(1,"v2")
        games["unknown"]=game(1,"unrecorded")
        r=review({"games":games})["sports"]["nba"]["margin"]
        self.assertEqual(r["all"]["n"],250)
        self.assertEqual(r["confirmation_by_version"]["v1"]["status"],"manual review candidate")
        self.assertEqual(r["confirmation_by_version"]["v2"]["status"],"insufficient sample")
        self.assertNotIn("unrecorded",r["confirmation_by_version"])
    def test_residual_fit_train_only(self):
        x=np.arange(100).reshape(-1,1).astype(float)
        delta=fit_residual(x,x[:,0]/100,np.array([[90.],[10.]]))
        self.assertGreater(delta[0],0); self.assertLess(delta[1],0)
        self.assertTrue(np.all(np.abs(delta)<=2))
    def test_replay(self):
        n=1000; x=np.sin(np.arange(n)); day=pd.date_range("2024-01-01",periods=n).strftime("%Y-%m-%d")
        d=pd.DataFrame({"day":day,"baseline":8.,"actual":8.+x,"market_total":8.5})
        for k in FACTORS:d[k]=x if k=="ref_total" else 0.
        result=evaluate(d,cut=day[700])
        self.assertEqual(result["test"],300)
        self.assertGreater(result["challenger"]["mse_gain"],0)
        self.assertLessEqual(result["mean_abs_adjustment"],.5)
if __name__=="__main__":unittest.main()
