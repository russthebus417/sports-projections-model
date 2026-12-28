import unittest
import pandas as pd
from college_player_context import clean_box,profiles,describe
from research.college_player_impact import roster_groups,team_features,feature_rows,qb_feature,roster_diagnostics

def raw(g,player=1,name="Regular QB",team=10,cat="passing",y=100,att="10/20",**kw):
    return {"game_id":g,"team_id":team,"athlete_id":player,"athlete_name":name,"category":cat,
            "completions/passingAttempts":att,"passingYards":y,"passingTouchdowns":1,"interceptions":0,**kw}

def schedule():
    return pd.DataFrame([{"gid":str(i),"h":"10","a":"20","day":f"2026-09-{i:02}","start":pd.Timestamp(f"2026-09-{i:02}"),
          "season":2026} for i in range(1,7)])

class ContextTest(unittest.TestCase):
    def test_prior_only_and_unknown(self):
        b=pd.DataFrame([raw(i) for i in range(1,7)]+[raw(5,2,"Backup QB",y=25,att="2/5"),
           raw(4,3,"Linebacker",cat="defensive",totalTackles=8,sacks=1),raw(6,3,"Linebacker",cat="defensive",totalTackles=99)])
        p=profiles(b,schedule(),"2026-09-06")
        g={"home":{"id":"10","abbr":"H"},"away":{"id":"20","abbr":"A"}}
        rep=[{"team":"H","player":"Regular QB","position":"QB","status":"Out"},
             {"team":"H","player":"Linebacker","position":"LB","status":"Out"},
             {"team":"H","player":"Unknown","position":"S","status":"Out"}]
        d=describe(g,rep,p)
        self.assertEqual(d["players"][0]["season_pass_attempts"],100)
        self.assertEqual(d["players"][1]["recent"]["tackles"],8)
        self.assertEqual(d["players"][1]["recorded_last5"],1)
        self.assertEqual(d["players"][2]["coverage"],"no_matched_box_history")
        self.assertFalse(d["quarterbacks"][0]["confirmed_starter"])
        self.assertEqual(d["quarterbacks"][0]["candidates"][0]["name"],"Backup QB")
        self.assertTrue(d["research_only"])

    def test_interceptions_and_duplicate_rows(self):
        b=pd.DataFrame([raw(1),raw(1),
                       raw(1,cat="interceptions")|{"interceptions":2}])
        x=clean_box(b).iloc[0]
        self.assertEqual(x.att,20);self.assertEqual(x.def_int,2);self.assertEqual(x.pass_int,0)

    def test_roster_gate_never_infers_dnp(self):
        base=pd.DataFrame([{"game_id":1,"team_id":10,"athlete_id":i,"starter":i<=22,"did_not_play":i>=40} for i in range(1,51)])
        r=roster_groups(base)
        self.assertTrue(r[("1","10")]["40"])
        self.assertFalse(r[("1","10")]["1"])
        self.assertEqual(roster_groups(base.assign(did_not_play=False)),{})
        self.assertEqual(roster_groups(base.assign(starter=False)),{})
        self.assertEqual(roster_groups(base.assign(did_not_play=True)),{})

    def test_qb_study_without_roster_and_no_future_stats(self):
        h=[clean_box(pd.DataFrame([raw(i),raw(i,2,"Backup",y=25,att="2/5")])) for i in range(1,6)]
        c=clean_box(pd.DataFrame([raw(6,2,"Backup",y=200,att="20/30")]))
        f=qb_feature(h,c)
        self.assertTrue(f["changed"]);self.assertGreater(f["generic"],0)
        self.assertEqual(f,qb_feature(h,c.assign(pass_yds=99999,pass_td=99)))
        self.assertIsNone(qb_feature(h[:1],c))

    def test_actual_box_only_identifies_replacement_no_future_stats(self):
        rows=[]
        for gid in range(1,6):
            rows += [raw(gid),raw(gid,2,"Backup",att="2/5",y=25)]
            rows += [raw(gid,i,f"Defender {i}",cat="defensive",totalTackles=5,sacks=1) for i in range(10,24)]
            rows += [raw(gid,i,f"Receiver {i}",cat="receiving",receivingYards=40) for i in range(30,37)]
        b=clean_box(pd.DataFrame(rows));hist=[b[b.gid==str(i)] for i in range(1,6)]
        all_ids=set(b.player); old={i:False for i in all_ids}; roster={**old,"1":True,"10":True}
        current=clean_box(pd.DataFrame([raw(6,2,"Backup",y=200,att="20/30")]))
        f=team_features(hist,current,roster,[old]*5)
        self.assertIsNotNone(f);self.assertGreater(f["legacy_qb"],0);self.assertGreater(f["defense_delta"],0)
        x=team_features(hist,current.assign(pass_yds=9999,pass_td=99),roster,[old]*5)
        self.assertEqual(f,x)
        # Already missing in every prior roster: no new penalty.
        old_absent={**old,"10":True}
        self.assertAlmostEqual(team_features(hist,current,roster,[old_absent]*5)["defense_delta"],0)
        # Missing roster identification is not assumed out.
        self.assertIsNone(team_features(hist,current,{**roster,"2":True},[old]*5))

if __name__=="__main__":unittest.main()
