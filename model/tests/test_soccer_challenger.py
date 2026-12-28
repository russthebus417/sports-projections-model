import copy
import unittest
from datetime import date, datetime, timezone
import soccer_availability as a
import soccer_challenger as c
import soccer_xg

NOW=datetime(2026,12,28,10,tzinfo=timezone.utc).timestamp()
START="2026-12-29T19:30:00Z"
CHECK="2026-12-28T10:00:00Z"
G={"sport":"soccer","event_id":"1","game_state":"pre","home":{"name":"Hull City","team_id":"306"},
   "away":{"name":"Leeds United","team_id":"357"},"soccer":{"league_code":"EPL"},"start_utc":START,
   "snapshot_captured_at":CHECK,"model_version":soccer_xg.VERSION}

def player(id,team,status="a",chance=None,position=4):
    return {"id":id,"team":team,"status":status,"chance_of_playing_next_round":chance,"element_type":position,
            "first_name":"Test","second_name":str(id),"minutes":900}

def fixtures():
    return [{"id":i,"event":i,"team_h":11,"team_a":13,"kickoff_time":f"2026-12-{i+1:02}T15:00:00Z","finished":True} for i in range(1,6)]+[
        {"id":176,"event":18,"team_h":11,"team_a":13,"kickoff_time":START,"started":False,"finished":False}]

def bootstrap():
    return {"events":[{"id":18,"is_next":True}],"teams":[{"id":11,"name":"Hull City"},{"id":13,"name":"Leeds"}],
            "elements":[player(1,11,"s",0),player(2,11),player(3,11),player(4,13),player(5,13)]}

class Tests(unittest.TestCase):
    def test_exact_fixture(self):
        boot,fx=bootstrap(),fixtures()
        self.assertEqual(a.match_fpl(G,boot,fx)["id"],176)
        wrong=copy.deepcopy(G);wrong["away"]["name"]="Chelsea"
        self.assertIsNone(a.match_fpl(wrong,boot,fx))
        fx.append(dict(fx[-1],id=177,team_a=9))
        self.assertIsNone(a.match_fpl(G,boot,fx))
    def test_verified_history(self):
        rows=[{"fixture":i,"element":1,"was_home":True,"opponent_team":13,"minutes":60,
               "expected_goals":"0.2","expected_assists":"0.2"} for i in range(1,6)]
        self.assertEqual(a.player_history({"history":rows},fixtures(),11,1,NOW)["recent_minutes"],60)
        self.assertIsNone(a.player_history({"history":rows[:-1]},fixtures(),11,1,NOW))
        rows[0]["opponent_team"]=99
        self.assertIsNone(a.player_history({"history":rows},fixtures(),11,1,NOW))
    def test_attack_and_missing(self):
        def h(p,*_): return {"recent_minutes":70,"minutes":900,"attack":8 if p["id"]==1 else 2}
        report=a.fpl_report(G,bootstrap(),fixtures(),h,NOW)
        self.assertEqual(report["status"],"checked")
        self.assertGreater(report["attack_loss"]["home"],0)
        self.assertEqual(report["attack_loss"]["away"],0)
        self.assertLessEqual(report["attack_loss"]["home"],.35)
        missing=a.fpl_report(G,bootstrap(),fixtures(),lambda *_:None,NOW)
        self.assertNotIn("attack_loss",missing)
        self.assertEqual(missing["players"][0]["status"],"Suspended")
        self.assertNotIn("attack_loss",a.fpl_report(G,None,None,h,NOW))
    def test_lineups_strict(self):
        players=[{"name":f"Player {i}"} for i in range(11)]
        payload={"data":{"home":{"starters":players,"confirmed":True},"away":{"starters":players,"confirmed":True,"lineup_type":"predicted"}}}
        self.assertEqual(a.pitch_lineup(payload)["status"],"partial_or_unconfirmed")
        payload["data"]["away"].pop("lineup_type")
        self.assertEqual(a.pitch_lineup(payload)["status"],"confirmed")
        payload["data"]["away"]["starters"]=[players[0]]*11
        self.assertNotIn("away",a.pitch_lineup(payload))
    def test_live_untouched_and_frozen(self):
        store=soccer_xg.load(None);r=soccer_xg.Ratings(store,date(2026,12,28))
        rated=r.expect("EPL",G["home"],G["away"],explain=False)
        self.assertIsNotNone(rated)
        g=copy.deepcopy(G);g["proj"]=c.projection(rated["home"],rated["away"]);g["markets"]=[]
        # Deliberately no public source; calibration can still run.
        d={"meta":{"date":"2026-12-28"},"slate":[g]};old=copy.deepcopy(g);state={}
        c.apply(d,store,state,NOW,get=lambda *_:None)
        self.assertEqual(g["proj"],old["proj"]);self.assertEqual(g["markets"],old["markets"])
        self.assertIn("ridge2",g["soccer_research"]["variants"])
        self.assertEqual(len(state["records"]),1)
        first=copy.deepcopy(state["records"])
        c.apply(d,store,state,NOW+60,get=lambda *_:None)
        self.assertEqual(first,state["records"])
        final=dict(g,result={"status":"FT","home_score":2,"away_score":1})
        wrong=copy.deepcopy(final);wrong["away"]["team_id"]="999"
        c.grade(state["records"],[wrong],NOW+3*86400)
        self.assertEqual(c.summarize(state["records"])["ridge2"]["graded"],0)
        c.grade(state["records"],[final],NOW+3*86400)
        self.assertEqual(c.summarize(state["records"])["ridge2"]["graded"],1)
        self.assertEqual(c.summarize(state["records"])["ridge2"]["market_paired"]["n"],0)
    def test_old_or_live_forecasts_excluded(self):
        self.assertTrue(c.eligible(G,NOW))
        self.assertFalse(c.eligible(G,NOW+5401))
        self.assertFalse(c.eligible(dict(G,game_state="in"),NOW))
        self.assertFalse(c.eligible(dict(G,carried_forward=True),NOW))

if __name__=="__main__": unittest.main()
