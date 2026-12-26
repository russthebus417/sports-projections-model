"""Offline acceptance tests for guarded chronological calibration."""
import sqlite3
import unittest
from datetime import datetime, timedelta, timezone
import auto_calibration as C

NOW=datetime(2026,12,28,12,tzinfo=timezone.utc)


def records(n=400,biased=True):
    out=[]
    for i in range(n):
        start=NOW-timedelta(days=100-i//8,hours=6)
        out.append({"event":str(i),"p":.9 if biased else .5,"y":i%2,
                   "start":start,"capture":start-timedelta(hours=2),"graded":start+timedelta(hours=4)})
    return out


def fixture():
    c=sqlite3.connect(":memory:")
    c.executescript("""
    CREATE TABLE prediction_snapshots(snapshot_id,sport,event_id,model_version,captured_at);
    CREATE TABLE graded_predictions(snapshot_id,sport,event_id,model_version,market,side,line,p_model,outcome,result,graded_at);
    CREATE TABLE evaluated_markets(snapshot_id,sport,event_id,market,side,model_version,parameter_revision,reference_line,market_independent_prob,data_quality_status,captured_at);
    CREATE TABLE game_results(sport,event_id,start_utc,home_score,away_score,result_state);
    """)
    return c


def add(c,r,*,rev="rev1",sport="nba",market="moneyline",quality="clean",bad=False):
    event=r["event"]; sid="s"+event; cap=r["capture"].isoformat();st=r["start"].isoformat()
    c.execute("INSERT INTO prediction_snapshots VALUES(?,?,?,?,?)",(sid,sport,event,"v1",cap))
    c.execute("INSERT INTO evaluated_markets VALUES(?,?,?,?,?,?,?,?,?,?,?)",(sid,sport,event,market,"ATL","v1",rev,None,r["p"]+(0.01 if bad else 0),quality,cap))
    c.execute("INSERT INTO game_results VALUES(?,?,?,?,?,?)",(sport,event,st,100 if r["y"] else 99,99 if r["y"] else 100,"final"))
    c.execute("INSERT INTO graded_predictions VALUES(?,?,?,?,?,?,?,?,?,?,?)",(sid,sport,event,"v1",market,"ATL",None,r["p"],r["y"],"win" if r["y"] else "loss",r["graded"].isoformat()))


class TestCalibration(unittest.TestCase):
    def test_candidate_improves_both_scores_and_passes_only_later_holdout(self):
        r=C.assess(records())
        self.assertEqual(r["status"],"validated")
        self.assertGreater(r["holdout_raw"]["brier"],r["holdout_candidate"]["brier"])
        self.assertGreater(r["holdout_raw"]["log_loss"],r["holdout_candidate"]["log_loss"])
        self.assertGreater(r["brier_gain_lower95"],0)
        self.assertTrue(100<=r["train_n"]<400 and 60<=r["test_n"]<400)
        self.assertEqual(C.assess(records(80))["status"],"collecting")
        self.assertEqual(C.assess(records(biased=False))["status"],"unchanged")

    def test_no_lookahead_grades(self):
        rows=records()
        for r in rows[:240]:
            r["graded"]=NOW
        self.assertEqual(C.assess(rows)["status"],"collecting")

    def test_sql_checks_revision_quality_exact_probability_and_times(self):
        c=fixture()
        for r in records(10): add(c,r)
        for i,kwargs in enumerate([{"rev":"rev2"},{"quality":"degraded"},{"bad":True},{"sport":"ncaaf"}]):
            r=records(1)[0]|{"event":"extra"+str(i)};add(c,r,**kwargs)
        r=records(1)[0]|{"event":"late"};r["capture"]=r["start"];add(c,r)
        r=records(1)[0]|{"event":"future","graded":NOW};add(c,r)
        groups=C.eligible_rows(c,NOW)
        self.assertEqual(len(groups[("nba","v1","rev1","moneyline")]),10)
        self.assertEqual(len(groups[("nba","v1","rev2","moneyline")]),1)
        self.assertEqual(len(groups),2)

    def test_export_and_immutable_forward_record(self):
        c=fixture()
        for r in records(): add(c,r)
        cap=NOW-timedelta(hours=1); start=NOW+timedelta(hours=4)
        c.execute("INSERT INTO evaluated_markets VALUES(?,?,?,?,?,?,?,?,?,?,?)",("new","nba","new","moneyline","ATL","v1","rev1",None,.9,"clean",cap.isoformat()))
        card={"sport":"nba","event_id":"new","snapshot_id":"new","snapshot_captured_at":cap.isoformat(),"start_utc":start.isoformat(),"proj":{"home_win_prob":.9},"markets":[]}
        dash={"slate":[card]}
        report=C.attach_report(c,dash,NOW)
        self.assertEqual(report["published_forecasts"],1)
        self.assertEqual(card["proj"]["home_win_prob"],.9)
        self.assertLess(card["calibrated_forecasts"][0]["adjusted_probability"],.9)
        first=c.execute("SELECT * FROM calibration_forecasts").fetchall()
        C.attach_report(c,dash,NOW+timedelta(minutes=5))
        self.assertEqual(first,c.execute("SELECT * FROM calibration_forecasts").fetchall())
        c.execute("INSERT INTO game_results VALUES(?,?,?,?,?,?)",("nba","new",start.isoformat(),100,99,"final"))
        c.execute("INSERT INTO graded_predictions VALUES(?,?,?,?,?,?,?,?,?,?,?)",("new","nba","new","v1","moneyline","ATL",None,.9,1,"win",(start+timedelta(hours=4)).isoformat()))
        self.assertEqual(C.forward_scores(c,start+timedelta(hours=5))[0]["n"],1)
        card["carried_snapshot"]=True
        C.attach_report(c,dash,NOW)
        self.assertNotIn("calibrated_forecasts",card)

    def test_empty_database_is_safe(self):
        d={"slate":[]}
        self.assertEqual(C.attach_report(sqlite3.connect(":memory:"),d,NOW)["published_forecasts"],0)
        self.assertEqual(d["model_calibration"]["groups"],[])


if __name__=="__main__":
    unittest.main()
