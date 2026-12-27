import unittest
from datetime import datetime, timezone, timedelta
from models.ice_diamond_context import confirmed_goalie, special_teams, lineup_delta, relief_pitches, bullpen_delta
from ice_diamond_challenger import update,candidates

class Research(unittest.TestCase):
    def test_goalie(self):
        roster=[{"name":"José Test","gsax60":.5,"shots":400}]
        base={"name":"Other","gsax60":.1}
        self.assertIsNone(confirmed_goalie({"name":"Jose Test","status":"expected"},roster,base))
        self.assertAlmostEqual(confirmed_goalie({"name":"Jose Test","status":"confirmed"},roster,base)["delta"],-.34)
        self.assertIsNone(confirmed_goalie({"name":"Unknown","status":"confirmed"},roster,base))
    def test_pp(self):
        h={"games":20,"pp_minutes":8,"pk_minutes":4,"xgf60":2.5,"xga60":2.5,"pp_xgf60":7.5,"pk_xga60":7.5}
        a={**h,"pp_minutes":4,"pk_minutes":8}
        x=special_teams(h,a,2.5,7.5,7.5)
        self.assertGreater(x["home"],0)
        self.assertLess(x["away"],0)
        self.assertIsNone(special_teams({**h,"pk_minutes":None},a,2.5,7.5,7.5))
    def test_lineups(self):
        self.assertIsNone(lineup_delta(list(range(8)),{},.72,4.5))
        self.assertIsNone(lineup_delta(list(range(9)),{i:.8 for i in range(6)},.72,4.5))
        self.assertGreater(lineup_delta(list(range(9)),{i:.8 for i in range(9)},.72,4.5)["delta"],0)
    def test_bullpen(self):
        self.assertIsNone(relief_pitches({"pitchers":[1,2],"players":{}}))
        self.assertEqual(relief_pitches({"pitchers":[1,2],"players":{"ID2":{"stats":{"pitching":{"numberOfPitches":30}}}}}),{2:30})
        self.assertIsNone(bullpen_delta([{2:30},{},{}],{},0,1))
        self.assertGreater(bullpen_delta([{2:30},{},{}],{2:{"fip":3}},0,1)["delta"],0)
        self.assertLess(bullpen_delta([{}, {}, {}],{},.2,1)["delta"],0)
    def test_paired_ledger(self):
        n=datetime(2026,12,27,tzinfo=timezone.utc)
        g={"sport":"nhl","event_id":"1","home":{"abbr":"H"},"away":{"abbr":"A"},"start_utc":(n+timedelta(hours=1)).isoformat(),"snapshot_captured_at":n.isoformat(),"proj":{"margin_home":.4,"total":6},"markets":[{"market":"spread","consensus":{"line":-1.5}},{"market":"total","consensus":{"line":6.5}}],"ice_diamond_inputs":{"home_goalie":{"delta":-.2},"away_goalie":{"delta":0}}}
        self.assertAlmostEqual(candidates(g)["nhl_goalies"]["margin"]["challenger"],.6)
        d,l=update({"slate":[g]}, {}, n)
        self.assertEqual(len(l["records"]),2)
        g["ice_diamond_inputs"]["home_goalie"]["delta"]=-.5
        update({"slate":[g]},l,n)
        self.assertEqual(list(l["records"].values())[0]["delta"],.2)
        g["result"]={"home_score":4,"away_score":2};g["status"]="STATUS_FINAL"
        d,l=update({"recent":[g]},l,n+timedelta(hours=4))
        self.assertEqual(d["ice_diamond_challenger_results"]["variants"]["nhl_goalies"]["margin"]["graded"],1)
        self.assertEqual(update({"slate":[g]}, {},n+timedelta(hours=4))[1]["records"],{})
if __name__=="__main__":
    unittest.main()
