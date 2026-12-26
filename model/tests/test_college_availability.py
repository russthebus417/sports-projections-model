"""Offline deterministic checks of college availability assumptions."""
from datetime import datetime,timezone,timedelta
import unittest
from models import college_availability as A
NOW=datetime(2026,12,26,15,30,tzinfo=timezone.utc)
G={"home":{"id":"1","abbr":"ILL"},"away":{"id":"2","abbr":"UNC"}}
def row(name="Starter",pos="QB",team="ILL",status="Out",starter=True):
    return dict(team=team,player=name,position=pos,status=status,starting_qb=starter,date=NOW.isoformat())
def box(starter=True,backup=True):
    return {"coverage":{"passing","receiving","defensive"},"players":{
        **({"starter":{"name":"Starter","att":30,"pass_y":250,"td":2,"ints":1}} if starter else {}),
        **({"backup":{"name":"Backup","att":5,"pass_y":25,"td":0,"ints":0}} if backup else {}),
        "wide":{"name":"Wide","receiving":80},"corner":{"name":"Corner","tackles":6}}}
class Tests(unittest.TestCase):
    def test_qb_prior_both_sides(self):
        for team,sign in (("ILL",-1),("UNC",1)):
            pm,pt,a=A.apply("ncaaf",G,2.,50.,[row(team=team)],{},NOW)
            self.assertEqual(pm,2+sign*3); self.assertEqual(pt,47)
            self.assertFalse(a["validated"]);self.assertEqual(a["players"][0]["status"],"estimated")
            self.assertTrue(a["limitations"])
    def test_actual_usage_replacement_and_dedup(self):
        rows=[row(),row(),row("Backup",starter=False),row("Wide","WR",starter=False),row("Corner","CB",starter=False)]
        pm,pt,a=A.apply("ncaaf",G,2,50,rows,{"1":[box()]*5},NOW)
        self.assertLess(pm,2); self.assertEqual(len(a["players"]),4)
        self.assertEqual(a["players"][1]["offense_loss"],0.)
        self.assertGreater(a["players"][2]["offense_loss"],0.)
        self.assertGreater(a["players"][3]["defense_loss"],0.)
        self.assertLessEqual(2-pm,11)
    def test_baked_in_and_unknown(self):
        pm,pt,a=A.apply("ncaaf",G,2,50,[row()],{"1":[box(False)]*5},NOW)
        self.assertEqual((pm,pt),(2,50)); self.assertEqual(a["players"][0]["status"],"no_extra_adjustment")
        self.assertEqual(A.apply("ncaaf",G,2,50,[row("OL","OL",starter=False)],{},NOW)[0],2)
    def test_status_freshness(self):
        m,t,a=A.apply("ncaaf",G,2,50,[row(status="Questionable")],{},NOW); self.assertEqual(m,.5)
        for d in (NOW+timedelta(days=1),NOW-timedelta(days=20)):
            self.assertEqual(A.apply("ncaaf",G,2,50,[{**row(),"date":d.isoformat()}],{},NOW)[0],2)
        self.assertEqual(A.apply("ncaaf",G,2,50,[row(status="In portal")],{},NOW)[0],2)
    def test_basketball_rotation(self):
        b={"coverage":{"basketball"},"players":{"guard":{"name":"Guard","mins":33,"pts":19,"ast":5,"reb":4}}}
        m,t,a=A.apply("ncaab",G,5,150,[row("Guard","G",starter=False)],{"1":[b]*5},NOW)
        self.assertLess(m,5);self.assertLess(t,150);self.assertGreater(a["players"][0]["offense_loss"],0)
        self.assertEqual(A.apply("ncaab",G,5,150,[row("Guard","G",starter=False)],{},NOW)[0],5)
    def test_box_labels_and_wrong_team(self):
        def group(name,labels,stats):
            return {"name":name,"labels":labels,"athletes":[{"athlete":{"displayName":"Starter"},"stats":stats}]}
        data={"boxscore":{"players":[{"team":{"id":"1"},"statistics":[group("passing",["YDS","C/ATT","INT","TD"],["200","20/30","1","2"])]}]}}
        self.assertEqual(A.parse_box("ncaaf",data,"1")["players"]["starter"]["att"],30)
        self.assertIsNone(A.parse_box("ncaaf",data,"2"))
        data={"boxscore":{"players":[{"team":{"id":"1"},"statistics":[group("",["PTS","MIN","AST","REB"],["15","31:30","3","5"])]}]}}
        self.assertEqual(A.parse_box("ncaab",data,"1")["players"]["starter"]["mins"],31.5)
    def test_prospective_grade_once(self):
        _,_,audit=A.apply("ncaaf",G,2,50,[row()],{},NOW)
        audit["baseline"]["home_win_prob"]=.55; audit["version"]=A.VERSIONS["ncaaf"]      # football forecasts are now made by college_outs.py
        c={"sport":"ncaaf","event_id":"1","availability_adjustment":audit,"snapshot_captured_at":NOW.isoformat(),
           "start_utc":(NOW+timedelta(hours=1)).isoformat(),"proj":{"margin_home":-1,"total":47,"home_win_prob":.48},
           "result":{"home_score":23,"away_score":24}}
        ledger=A.grade({},[c]); self.assertEqual(A.validation(ledger)["ncaaf"]["games"],1)
        self.assertEqual(A.validation(ledger)["ncaaf"]["adjusted_margin_error"],0.)
        self.assertEqual(A.grade(ledger,[{**c,"result":{"home_score":100,"away_score":0}}]),ledger)
        self.assertFalse(A.grade({},[{**c,"snapshot_captured_at":c["start_utc"]}])["games"])
    def test_missing_data_widens_uncertainty(self):
        _,_,a=A.apply("ncaab",G,2,50,None,{},NOW); self.assertGreater(a["sd_extra"],0)
if __name__=="__main__": unittest.main()
