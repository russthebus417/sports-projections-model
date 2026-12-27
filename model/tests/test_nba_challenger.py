import copy
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from models.nba_context import rotation_context, travel_context
from nba_challenger import candidates, update

NOW=datetime(2026,12,27,16,tzinfo=timezone.utc)
START=NOW+timedelta(hours=3)

def game():
    r={"pace_delta":1.2,"off_delta":2.,"def_delta":-.5,"effective_games":9,"games":18,"closest_rotation":.9}
    return {"sport":"nba","event_id":"1","away":{"abbr":"A"},"home":{"abbr":"H"},"status":"STATUS_SCHEDULED",
            "start_utc":START.isoformat(),"snapshot_captured_at":NOW.isoformat(),"proj":{"margin_home":5,"total":224},
            "nba_inputs":{"rotation":{"home":r,"away":dict(r)},"travel":{"home":{"penalty":0.},"away":{"penalty":1.2}},
                          "baseline_pace":100,"points_per_possession":2.2,"baseline_injury_total":-2},
            "markets":[{"market":"spread","consensus":{"line":-4}},{"market":"total","consensus":{"line":225}}]}

class NBAResearchTest(unittest.TestCase):
    def test_rotation_effect_and_minimum_coverage(self):
        a={i:30. for i in range(8)}
        b={i:30. for i in range(4,12)}
        hist=SimpleNamespace(minutes=[a,b]*10,pace=[105.,95.]*10,ortg=[120.,105.]*10,drtg=[112.,110.]*10)
        r=rotation_context(hist,a)
        self.assertIsNotNone(r)
        self.assertGreater(r["pace_delta"],0)
        self.assertGreater(r["off_delta"],0)
        self.assertLessEqual(r["pace_delta"],2)
        self.assertIsNone(rotation_context(hist,{0:30}))
        self.assertIsNone(rotation_context(hist,{i:30 for i in range(20,28)}))

    def test_overtime_normalization(self):
        a={i:30. for i in range(8)}
        ot={i:265/8 for i in range(8)}
        hist=SimpleNamespace(minutes=[a,ot]*8,pace=[100,100*265/240]*8,ortg=[110.,110.]*8,drtg=[110.,110.]*8)
        r=rotation_context(hist,a)
        self.assertAlmostEqual(r["pace_delta"],0.)

    def test_travel_verified_sequence(self):
        last={"start_utc":(START-timedelta(hours=24)).isoformat(),"done":True,"neutral":False,"venue_team":"LAL"}
        r=travel_context([last],"BOS",START)
        self.assertGreater(r["miles"],2000)
        self.assertEqual(r["timezone_shift"],3)
        self.assertGreater(r["penalty"],0)
        self.assertEqual(travel_context([last],"LAL",START)["penalty"],0)
        self.assertIsNone(travel_context([last],"BOS",START,True))
        self.assertIsNone(travel_context([{**last,"neutral":True}],"BOS",START))
        more={**last,"start_utc":(START-timedelta(hours=14)).isoformat(),"done":False}
        self.assertIsNone(travel_context([last,more],"BOS",START))
        long={**last,"start_utc":(START-timedelta(hours=100)).isoformat()}
        self.assertEqual(travel_context([long],"BOS",START)["penalty"],0)

    def test_candidate_separation(self):
        g=game();base=copy.deepcopy(g["proj"]);c=candidates(g)
        self.assertEqual(set(c),{"pace","scoring","travel","combined"})
        self.assertEqual(c["travel"]["margin"]["challenger"],6.2)
        self.assertEqual(c["travel"]["total"]["challenger"],222.8)
        # Lineup scoring blends the new total impact and removal of half the old impact.
        self.assertEqual(c["scoring"]["total"]["delta"],2.5)
        self.assertEqual(g["proj"],base)
        g["nba_inputs"]["rotation"]=None
        self.assertEqual(set(candidates(g)),{"travel"})

    def test_frozen_pairs_and_grade(self):
        g=game();d,l=update({"slate":[g]}, {},NOW)
        frozen=copy.deepcopy(l["records"])
        self.assertEqual(len(frozen),5)
        g["proj"]["total"]=250
        _,l=update({"slate":[g]},l,NOW)
        self.assertEqual(l["records"],frozen)
        g["result"]={"home_score":111,"away_score":105};g["status"]="STATUS_FINAL"
        d,l=update({"recent":[g]},l,START+timedelta(hours=3))
        z=d["nba_challenger_results"]["variants"]["travel"]["total"]
        self.assertEqual(z["graded"],1);self.assertEqual(z["baseline"],8);self.assertEqual(z["market"],9)
        self.assertAlmostEqual(z["challenger"],6.8)

    def test_no_future_started_or_incomplete_market(self):
        g=game();g["snapshot_captured_at"]=(NOW+timedelta(minutes=1)).isoformat()
        self.assertFalse(update({"slate":[g]}, {},NOW)[1]["records"])
        g=game();g["status"]="STATUS_IN_PROGRESS"
        self.assertFalse(update({"slate":[g]}, {},NOW)[1]["records"])
        g=game();g["markets"]=[]
        self.assertFalse(update({"slate":[g]}, {},NOW)[1]["records"])

if __name__=="__main__":
    unittest.main()
