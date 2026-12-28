import copy
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from football_challenger import (resolve_venue, weather_values, weather_effect, matchup_effect, candidates, update)

NOW = datetime(2026,12,27,16,tzinfo=timezone.utc)
START = "2026-12-27T18:00:00Z"
STAMP = "2026-12-27T15:59:00Z"
OUT = {"status":"outdoor","roof":"open","temperature_2m":40,"wind_speed_10m":25,"precipitation":0,"snowfall":0}
INDOOR = {"status":"indoor"}


def game(sport="nfl"):
    h = {"pass_share":.76,"off_pass":.18,"off_rush":-.05,"def_pass":.04,"def_rush":0,"pass_n":300,"rush_n":150}
    a = {"pass_share":.55,"off_pass":.05,"off_rush":.06,"def_pass":.13,"def_rush":-.03,"pass_n":250,"rush_n":200}
    return {"sport":sport,"event_id":"1","away":{"abbr":"AW"},"home":{"abbr":"HM"},"status":"STATUS_SCHEDULED",
            "start_utc":START,"snapshot_captured_at":STAMP,"proj":{"margin_home":4,"total":45},
            "football_inputs":{"home":h,"away":a,"home_plays":62,"away_plays":61,"home_games":10,"away_games":10,
                               "pre_weather_total":48,"baseline_weather_delta":-3},
            "markets":[{"market":"spread","consensus":{"line":-5}},{"market":"total","consensus":{"line":46}}]}


class FootballResearchTests(unittest.TestCase):
    def test_roof_and_neutral(self):
        stadium=SimpleNamespace(name="Big Roof",roof="retractable",lat=1.,lon=2.)
        v={"name":"Big Roof","neutral":True,"indoor":False}
        self.assertEqual(resolve_venue(v,[stadium],lambda *_:None)["status"],"roof_unknown")
        self.assertEqual(resolve_venue({**v,"roof_status":"closed"},[stadium],lambda *_:None)["status"],"indoor")
        out=resolve_venue({**v,"roof_status":"open"},[stadium],lambda *_:None)
        self.assertEqual((out["latitude"],out["longitude"]), (1.,2.))
        self.assertEqual(resolve_venue({"name":"Neutral bowl","indoor":False,"address":{"city":"A","state":"FL"}},[],lambda *_:(27.,-80.))["precision"],"city")
        self.assertEqual(resolve_venue({"name":"Unknown venue"},[],lambda *_:None)["status"],"roof_unknown")

    def test_military_bowl_uses_actual_stadium(self):
        v={"name":"Navy-Marine Corps Memorial Stadium","neutral":True,"indoor":False,"address":{"city":"Annapolis","state":"MD"}}
        r=resolve_venue(v,[],lambda *_:None)
        self.assertEqual(r["status"],"outdoor")
        self.assertEqual(r["precision"],"stadium")
        self.assertAlmostEqual(r["latitude"],38.984834)
        self.assertAlmostEqual(r["longitude"],-76.5069057)
        # Venue identity, not team names, controls the fallback.
        self.assertEqual(resolve_venue({**v,"name":"Different stadium"},[],lambda *_:None)["status"],"location_unavailable")

    def test_forecast_missing(self):
        v={"status":"outdoor","latitude":2.,"longitude":3.}
        self.assertEqual(weather_values(v,NOW,lambda *_:{"wind_speed_10m":20})["status"],"forecast_unavailable")
        self.assertIsNone(weather_effect({"status":"roof_unknown"}))

    def test_nfl_no_double_count_and_split(self):
        g=game()
        self.assertLess(weather_effect(OUT)["total"],0)
        w=candidates(g,OUT)["weather"]
        self.assertAlmostEqual(w["total"]["challenger"],48+weather_effect(OUT)["total"])
        self.assertLess(w["margin"]["delta"],0)
        self.assertEqual(candidates(g,INDOOR)["weather"]["total"]["challenger"],48)
        self.assertNotIn("weather",candidates(g,{"status":"roof_unknown"}))
        m=matchup_effect(g["football_inputs"])
        self.assertTrue(abs(m["margin"]) <= 3 and abs(m["total"]) <= 3)
        g["football_inputs"]["home"]["pass_n"]=10
        self.assertIsNone(matchup_effect(g["football_inputs"]))

    def test_college_weather_only(self):
        g=game("ncaaf")
        c=candidates(g,OUT)
        self.assertEqual(set(c),{"weather"})
        self.assertLess(c["weather"]["total"]["challenger"],45)
        self.assertNotIn("margin",c["weather"])

    def test_freeze_paired_and_grade(self):
        g=game(); before=copy.deepcopy(g["proj"])
        d,l=update({"slate":[g]}, {},NOW,{"nfl:1":OUT})
        self.assertEqual(g["proj"],before)
        rec=copy.deepcopy(l["records"])
        g["proj"]["total"]=100
        d,l=update({"slate":[g]},l,NOW,{"nfl:1":INDOOR})
        self.assertEqual(l["records"],rec)
        g["status"]="STATUS_FINAL";g["result"]={"home_score":24,"away_score":17}
        later=datetime(2026,12,27,23,tzinfo=timezone.utc)
        d,l=update({"recent":[g]},l,later,{})
        z=d["football_challenger_results"]["sports"]["nfl"]["weather"]["total"]
        self.assertEqual(z["graded"],1);self.assertEqual(z["baseline"],4);self.assertEqual(z["market"],5)
        self.assertAlmostEqual(z["challenger"],abs(rec["nfl:1|football_context_v1|weather|total"]["challenger"]-41),places=4)

    def test_no_started_or_future_or_no_market(self):
        g=game();g["status"]="STATUS_IN_PROGRESS"
        _,l=update({"slate":[g]}, {},NOW,{"nfl:1":OUT})
        self.assertFalse(l["records"])
        g=game();g["snapshot_captured_at"]="2026-12-27T17:00:00Z"
        _,l=update({"slate":[g]}, {},NOW,{"nfl:1":OUT})
        self.assertFalse(l["records"])
        g=game();g["markets"]=[]
        _,l=update({"slate":[g]}, {},NOW,{"nfl:1":OUT})
        self.assertFalse(l["records"])


if __name__=="__main__":
    unittest.main()
