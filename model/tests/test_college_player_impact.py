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

    def test_confirmed_replacement_changes_forecast_only_with_prior_data(self):
        from datetime import datetime, timedelta, timezone
        from college_player_context import apply_replacement
        from college_outs import apply
        now=datetime(2026,9,6,12,tzinfo=timezone.utc)
        b=pd.DataFrame([raw(i,y=180) for i in range(1,7)]+[raw(i,2,"Backup QB",y=5,att="1/6") for i in range(1,6)])
        p=profiles(b,schedule(),"2026-09-06")
        g={"id":"900","start":now+timedelta(hours=2),"home":{"id":"10","abbr":"H"},"away":{"id":"20","abbr":"A"}}
        starter={"name":"backup qb","team_id":"10","event_id":"900","source":"ESPN coach report","published_at":(now-timedelta(hours=1)).isoformat()}
        r=[{"team":"H","player":"Regular QB","position":"QB","status":"Out","replacement":starter}]
        def forecast(reports, prof=p):
            m,t,a=apply(g,4,50,reports,{"10":[("Regular QB",.8,0),("Backup QB",.2,0)]})
            return (m,t,a),apply_replacement(g,reports,prof,m,t,a,now)
        before,after=forecast(r)
        self.assertEqual(after[1],before[1]); self.assertEqual(after[1],before[1]); self.assertLessEqual(after[0],4.01)
        from college_player_context import backup_relief
        self.assertLess(backup_relief((5,20),(300,2400)),-.5); self.assertLess(backup_relief((50,315),(400,3800)),backup_relief((50,315),(400,2400)));      # a star costs more than an ordinary starter
        self.assertGreater(backup_relief((300,2400),(300,2400)),2.); self.assertLessEqual(backup_relief((900,9900),(300,1500)),3.61)
        self.assertTrue(after[2]["replacement_qbs"][0]["provisional"])
        self.assertAlmostEqual(after[2]["adjusted"]["home_score"]-after[2]["adjusted"]["away_score"],after[0],places=1)
        for candidate in ({"name":"Unknown QB"},{"team_id":"20"},{"event_id":"901"},{"published_at":(now+timedelta(minutes=1)).isoformat()}):
            before,after=forecast([{**r[0],"replacement":{**starter,**candidate}}])
            self.assertNotIn("replacement_qbs",after[2]); self.assertIn("usual backup",after[2]["players"][0]["reason"]); self.assertLess(abs(after[0]-before[0]),2.5)      # his own record still counts
            self.assertAlmostEqual(after[2]["adjusted"]["home_score"]-after[2]["adjusted"]["away_score"],after[0],places=1); self.assertAlmostEqual(after[2]["margin_delta"],after[0]-4,places=1)
        before,after=forecast(r,{})
        self.assertEqual(before[:2],after[:2])
        before,after=forecast(r+[{"team":"H","player":"Backup QB","position":"QB","status":"Questionable"}])
        self.assertNotIn("replacement_qbs",after[2])

    def test_likely_backup_requires_current_roster(self):
        from datetime import datetime, timedelta, timezone
        from college_player_context import apply_replacement
        from college_outs import apply
        now=datetime(2026,9,6,12,tzinfo=timezone.utc)
        b=pd.DataFrame([raw(i,y=220,att="18/25") for i in range(1,6)]+[raw(i,2,"Backup QB",y=5,att="1/8") for i in range(1,6)])
        p=profiles(b,schedule(),"2026-09-06")
        p["_starter_history"]={"10":{"current_roster_ids":["1","2"],"players":{"1":{"position":"QB"},"2":{"position":"QB"}}}}
        g={"id":"900","start":now+timedelta(hours=2),"home":{"id":"10","abbr":"H"},"away":{"id":"20","abbr":"A"}}
        r=[{"team":"H","player":"Regular QB","position":"QB","status":"Out"}]
        def run(prof, rows):
            m,t,a=apply(g,4,50,rows,{"10":[("Regular QB",.8,0),("Backup QB",.2,0)]})
            return (m,t),apply_replacement(g,rows,prof,m,t,a,now)
        before,after=run(p,[dict(x) for x in r])
        self.assertLess(after[0],before[0])      # a good starter and a poor backup: worse than an ordinary loss
        self.assertFalse(after[2]["replacement_qbs"][0]["confirmed"])
        self.assertIn("replacement_baseline",after[2])
        before,after=run({k:v for k,v in p.items() if k!="_starter_history"},[dict(x) for x in r])
        self.assertNotIn("replacement_qbs",after[2]); self.assertLess(after[0],before[0]); self.assertEqual(after[1],before[1])      # backup unknown: only his own record counts
        before,after=run(p,[dict(x) for x in r]+[{"team":"H","player":"Backup QB","position":"QB","status":"Questionable"}])
        self.assertNotIn("replacement_qbs",after[2])

    def test_props_name_a_freshman(self):
        from datetime import datetime, timedelta, timezone
        from college_player_context import apply_replacement
        from college_outs import apply
        now=datetime(2026,12,29,12,tzinfo=timezone.utc)
        p=profiles(pd.DataFrame([raw(i,y=220,att="18/25") for i in range(1,6)]),schedule(),"2026-09-06")
        p["_qb"]={"10":{"id":"99","name":"New Kid","from":"props"}}
        g={"id":"900","start":now+timedelta(hours=30),"home":{"id":"10","abbr":"H"},"away":{"id":"20","abbr":"A"}}
        def run(status,prof=p):
            r=[{"team":"H","player":"Regular QB","position":"QB","status":status}]; m,t,a=apply(g,4,50,r,{"10":[("Regular QB",.9,0),("Back",.1,0)]}); return m,apply_replacement(g,r,prof,m,t,a,now)
        m,(new,_,a)=run("Out"); self.assertIn("New Kid should start, and we have no college passes",a["players"][0]["reason"]); self.assertEqual(a["replacement_qbs"][0]["source"],"Sportsbook passing props")
        _,(unknown,_,_)=run("Out",{k:v for k,v in p.items() if k!="_qb"}); self.assertLess(new,unknown)      # no record at all is worse than a usual backup
        q,(portal,_,b)=run("In portal"); self.assertIn("New Kid",b["players"][0]["reason"]); self.assertGreater(portal,new)      # he may still play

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
