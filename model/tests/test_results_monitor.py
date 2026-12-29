import copy
import unittest
from datetime import datetime, timezone

import results_monitor as rm

NOW = datetime(2026,12,28,5,30,tzinfo=timezone.utc) # Dec 28 00:30 ET
START = "2026-12-28T01:00:00+00:00" # Dec 27 ET
PRE = "2026-12-27T23:00:00+00:00"
CLOSE = "2026-12-28T00:30:00+00:00"


def metric(m,b,**kw):
    return {"model":m,"market":b,"captured_at":PRE,"recorded_at":PRE,"model_version":"v1",**kw}


def forecast(sport="nba", key="1", result=None, start=START, **meta):
    return {"sport":sport,"start_utc":start,"result":result if result is not None else {"home":110,"away":100},
            "metrics":{"margin":metric(8,5),"total":metric(215,205),"win":metric(.6,.55)},**meta}


def price(game="nba:1",status="W",**kw):
    return {"game":game,"sport":"nba","start_utc":START,"flagged_at":PRE,"price":120,
            "market":"moneyline","line":None,"status":status,
            "close":{"line":None,"p":.5,"books":3,"captured_at":CLOSE},**kw}


class ResultsMonitorTests(unittest.TestCase):
    def test_et_date_ranges_and_paired_accuracy(self):
        f={"games":{"nba:1":forecast()}}
        before=copy.deepcopy(f)
        m=rm.build({},f,{}, {}, {},NOW)
        self.assertEqual(f,before)
        self.assertEqual(m["periods"]["today"]["sports"],{})
        s=m["periods"]["yesterday"]["sports"]["nba"]
        self.assertEqual(s["paired_games"],1)
        self.assertEqual(s["accuracy"]["margin"]["model"],2)
        self.assertEqual(s["accuracy"]["margin"]["books"],5)
        self.assertEqual(s["accuracy"]["margin"]["model_bias"],-2)
        self.assertEqual(s["accuracy"]["win"]["model_hits"],1)
        self.assertAlmostEqual(s["accuracy"]["win"]["model"],16)
        self.assertFalse(m["periods"]["all"]["evidence"][0]["review_ready"])
        self.assertEqual(m["periods"]["week"]["sports"]["nba"]["paired_games"],1)

    def test_no_hindsight_and_soccer_three_way(self):
        f=forecast("soccer",result={"home":1,"away":1})
        f["metrics"]={"win":metric(.3,.3,model3=[.3,.4,.3],market3=[.3,.25,.45])}
        old=copy.deepcopy(f)
        del old["metrics"]["win"]["model3"]
        late=copy.deepcopy(f)
        late["metrics"]["win"]["recorded_at"]=START
        m=rm.build({},{"games":{"soccer:1":f,"soccer:2":old,"soccer:3":late}}, {}, {}, {}, NOW)
        x=m["periods"]["yesterday"]["sports"]["soccer"]
        self.assertEqual(x["finished"],3)
        self.assertEqual(x["paired_games"],1)
        self.assertEqual(x["accuracy"]["win"]["model_hits"],1)
        self.assertEqual(x["accuracy"]["win"]["books_hits"],0)
        self.assertAlmostEqual(x["accuracy"]["win"]["model"],27.)
        self.assertAlmostEqual(x["accuracy"]["win"]["books"],42.75)

    def test_category_separation_and_concentration(self):
        held=price(status="L",held=True)
        bad=price(status="W"); bad["flagged_at"]=START
        one=price(status="W")
        two=price(status="L"); two["close"]={"line":None,"p":.9,"books":1,"captured_at":CLOSE}
        prop=price(status="P"); prop.update(market="prop:pts",line=5.5,side="over")
        prop["close"]={"line":6.5,"books":3,"captured_at":CLOSE,"p":.5}
        # A posted prop also exists in the active map, and must not be counted twice.
        t={"player":"A","stat":"pts","side":"over","line":5.5,"price":100,"entry":PRE,"status":"W",
           "close":{"line":5.5,"p":.55,"at":CLOSE}}
        props={"posted":{"nba:1":{"start":START,"plays":[t]}},"games":{"nba:1":{"start":START,"clv_picks":{"a":t}}}}
        watch={"bets":[one,two,held,bad],"prop_bets":[prop]}
        m=rm.build({}, {}, watch,props,{}, NOW)
        x=m["periods"]["yesterday"]["sports"]["nba"]["plays"]
        self.assertEqual(x["main_price"]["w"],1)
        self.assertEqual(x["main_price"]["l"],1)
        self.assertAlmostEqual(x["main_price"]["units"],.2)
        self.assertEqual(x["main_price"]["games"],1)
        self.assertEqual(x["main_price"]["max_per_game"],2)
        self.assertEqual(x["main_price"]["close_n"],1)
        self.assertEqual(x["main_price"]["close_positive"],1)
        self.assertEqual(x["tracked_main_price"]["l"],1)
        self.assertEqual(x["model_props"]["w"],1)
        self.assertEqual(x["prop_price"]["p"],1)
        self.assertEqual(x["prop_price"]["moved_positive"],1)

    def test_missing_sources_do_not_make_numbers_up(self):
        m=rm.build({}, {}, {}, {}, {}, NOW)
        self.assertIsNone(m["sources"]["forecasts"])
        self.assertEqual(m["periods"]["all"]["sports"],{})
        self.assertEqual(m["timing"],[])

    def test_separate_price_aware_and_factor_samples(self):
        f=forecast()
        f["diagnostic_result"]=f["result"]
        f["price_metrics"]={"margin":{"model":8,"market":6,"posted_line":5}}
        f["factor_metrics"]={"nba_probability":{"metric":"win","baseline":.6,"pre_sim":.7,"market":.55}}
        m=rm.build({},{"games":{"nba:1":f,"nba:2":forecast()}},{},{},{},NOW)
        s=m["periods"]["yesterday"]["sports"]["nba"]
        self.assertEqual(s["accuracy"]["margin"]["n"],2)
        self.assertEqual(s["price_accuracy"]["margin"],{"n":1,"model":2.,"market":4.,"posted_line":5.})
        self.assertEqual(s["factor_accuracy"]["nba_probability"]["n"],1)
        self.assertAlmostEqual(s["factor_accuracy"]["nba_probability"]["pre_sim"],9.)

    def test_pending_and_overdue(self):
        old=forecast(start="2026-12-27T13:00:00Z",result={})
        future=forecast(start="2026-12-28T20:00:00Z",result={})
        m=rm.build({},{"games":{"nba:old":old,"nba:future":future}}, {}, {}, {}, NOW)
        self.assertEqual(m["periods"]["yesterday"]["sports"]["nba"]["overdue"],1)
        self.assertEqual(m["periods"]["today"]["sports"]["nba"]["pending"],1)


if __name__=="__main__":
    unittest.main()
