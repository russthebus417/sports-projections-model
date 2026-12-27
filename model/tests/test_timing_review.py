import copy
import unittest
from datetime import datetime, timezone, timedelta
from timing_review import observe, update, summarize, window


class TimingTest(unittest.TestCase):
    start = datetime(2026,12,27,20,tzinfo=timezone.utc)

    def game(self, mins=180, sport="nba"):
        quotes = [{"book": name, "a": {"price":-110}, "b":{"price":-110}, "stale":False}
                  for name in ("A","B")]
        def market(name, **cons):
            return {"market":name,"consensus":{"books":["A","B"],"n_books":2,**cons},
                    "books":copy.deepcopy(quotes)}
        return {"sport":sport,"event_id":"1","away":{"abbr":"AW"},"home":{"abbr":"HM"},
                "start_utc":self.start.isoformat(),"snapshot_captured_at":(self.start-timedelta(minutes=mins)).isoformat(),
                "model_version":"v1","data_quality_badge":"good","status":"STATUS_SCHEDULED",
                "proj":{"margin_home":8,"total":220,"home_win_prob":.7},
                "markets":[market("moneyline",fair_prob_b=.55),market("spread",line=-3),market("total",line=210)]}

    def at(self, mins):
        return self.start-timedelta(minutes=mins)

    def test_boundaries(self):
        for m,b in [(2160,None),(720,"12-36h"),(360,"6-12h"),(120,"2-6h"),(30,"30m-2h"),(0,"near_close")]:
            self.assertEqual(window(m),b)

    def test_pairs_and_result(self):
        g=self.game()
        l=update({"slate":[g]}, {},self.at(180))
        later=self.game(150);later["proj"]["total"]=222
        update({"slate":[later]},l,self.at(150))
        close=self.game(10);close["markets"][2]["consensus"]["line"]=215
        update({"slate":[close]},l,self.at(10))
        final=copy.deepcopy(close);final["status"]="STATUS_FINAL";final["result"]={"home_score":115,"away_score":107}
        update({"recent":[final]},l,self.at(-120))
        row=next(r for r in l["summary"]["rows"] if r["metric"]=="total" and r["window"]=="2-6h")
        self.assertEqual(row["actual"]["n"],1)
        self.assertEqual(row["actual"]["errors"]["model"],0)
        self.assertEqual(row["near_close"]["errors"]["market"],5)
        self.assertEqual(row["direction"]["toward_model"],1)
        self.assertEqual(row["actual"]["sample_status"],"insufficient")
        self.assertAlmostEqual(row["actual"]["blend_gain"],1.8)
        r=l["games"]["nba:1"]["windows"]
        self.assertEqual(r["2-6h"]["total"]["model"],222)
        self.assertEqual(r["near_close"]["total"]["market"],215)

    def test_no_repaint_or_hindsight(self):
        g=self.game()
        l=update({"slate":[g]}, {},self.at(180))
        g["proj"]["total"]=999
        update({"slate":[g]},l,self.at(179))
        self.assertEqual(l["games"]["nba:1"]["windows"]["2-6h"]["total"]["model"],220)
        self.assertIsNone(observe(g,self.at(0)))
        self.assertIsNone(observe(g,self.at(201)))
        self.assertIsNone(observe(g,self.at(159)))
        self.assertIsNone(observe(self.game(31),self.at(29)))  # crossed boundary
        g["carried_snapshot"]=True
        self.assertIsNone(observe(g,self.at(180)))

    def test_bad_consensus_no_spurious_close(self):
        g=self.game()
        for m in g["markets"]: m["books"][0]["stale"]=True
        self.assertIsNone(observe(g,self.at(180)))
        g=self.game()
        l=update({"slate":[g]}, {},self.at(180))
        self.assertTrue(all(x["near_close"] is None for x in l["summary"]["rows"]))
        close=self.game(20); close["home"]["abbr"]="OTHER"
        update({"slate":[close]},l,self.at(20))
        self.assertNotIn("near_close",l["games"]["nba:1"]["windows"])

    def test_soccer_draw_and_puckline(self):
        g=self.game(sport="soccer")
        m=g["markets"][0];m["three_way"]=True
        for q in m["books"]: q["d"]={"price":+250}
        l=update({"slate":[g]}, {},self.at(180))
        self.assertNotIn("margin",l["games"]["soccer:1"]["windows"]["2-6h"])
        g["result"]={"home_score":1,"away_score":1};g["status"]="Final"
        update({"recent":[g]},l,self.at(-120))
        r=next(x for x in l["summary"]["rows"] if x["metric"]=="win")
        self.assertEqual(r["actual"]["errors"]["model"],.49)
        self.assertNotIn("margin",observe(self.game(sport="nhl"),self.at(180))[1])

    def test_version_separation_and_changed_start(self):
        g=self.game(); l=update({"slate":[g]}, {},self.at(180))
        close=self.game(10);close["model_version"]="v2"
        update({"slate":[close]},l,self.at(10))
        self.assertEqual({r["model_version"] for r in l["summary"]["rows"]},{"v1","v2"})
        close["start_utc"]=(self.start+timedelta(hours=2)).isoformat()
        close["snapshot_captured_at"]=self.at(5).isoformat()
        update({"slate":[close]},l,self.at(5))
        self.assertEqual(l["games"]["nba:1"]["windows"]["near_close"]["total"]["captured_at"],self.at(10).isoformat())

if __name__=="__main__":
    unittest.main()
