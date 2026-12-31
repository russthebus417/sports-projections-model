import copy
import unittest
from datetime import datetime, timezone
import pandas as pd

import standalone_nba_players as P

NOW=datetime(2026,12,20,17,tzinfo=timezone.utc)
START="2026-12-21T01:00:00+00:00"
MID="2026-12-20T16:00:00+00:00"
KEY="nba:espn-123"


def inputs():
    regular={1:36,2:16,3:20,4:32,5:32,6:32,7:32,8:24,9:16}
    absent={**regular,2:40,3:32}
    absent.pop(1)
    t,p=[],[]
    for i,d in enumerate([f"2026-12-{x:02d}" for x in range(10,21)]):
        for team,other,offset in (("LAL","BOS",0),("BOS","LAL",100)):
            # Today's actual LAL star DNP, unknown prior to tip.
            g=absent if team=="LAL" and i in (2,4,6,10) else regular
            t.append(dict(game_id=i,game_date=d,season_type="regular-season",team_abbreviation=team,
                          pts=sum(m//2 for m in g.values())+2*(team=="BOS"),matchup=f"{team} {'vs.' if team=='LAL' else '@'} {other}"))
            for pid,m in g.items():
                p.append(dict(game_id=i,game_date=d,team_abbreviation=team,player_id=pid+offset,
                              player_name=f"Player {pid+offset}",min=m,pts=m//2+2*(team=="BOS" and pid==1),reb=m//4,ast=m//8))
    return pd.DataFrame(t),pd.DataFrame(p)


def dashboard(out=False):
    injuries=[{"team":"LAL","player":"Player 1","status":"Out"}] if out else []
    return {"meta":{"automation":{"mode":"standalone"}},"slate":[
        {"sport":"nba","event_id":"espn-123","home":{"abbr":"LAL"},"away":{"abbr":"BOS"},
         "start_utc":START,"snapshot_captured_at":MID,"status":"STATUS_SCHEDULED",
         "injury_report":injuries,"nba_official_availability":{"LAL":"submitted","BOS":"unavailable"},
         "markets":[]}]}


def game_ledger(final=False):
    r={"teams":["BOS","LAL"],"start_utc":START}
    if final:r["result"]={"home":120,"away":122}
    return {"games":{KEY:r}}


class PlayerTests(unittest.TestCase):
    def setUp(self):
        self.t,self.p=inputs()
        self.book=P.BoxScores(self.t,self.p)
        self.books={2027:self.book}

    def test_predictions_and_no_future_box_leakage(self):
        s=P.update(dashboard(True),{},game_ledger(),self.books,NOW)
        rec=s["games"][KEY]["first"]
        self.assertEqual(rec["version"],P.VERSION)
        lal=rec["teams"]["LAL"]
        self.assertGreater(lal["analogs"]["weight"],0)
        self.assertGreater(lal["players"]["2"]["replacement"]["minutes"],lal["players"]["2"]["incumbent"]["minutes"])
        self.assertNotIn("1",lal["players"])
        self.assertEqual(lal["last_box_date"],"2026-12-19")
        self.assertEqual(rec["teams"]["BOS"]["report_status"],"unverified")
        # Remove same-day actuals entirely; identical forecasts.
        book=P.BoxScores(self.t[self.t.game_date<"2026-12-20"],self.p[self.p.game_date<"2026-12-20"])
        same=P.update(dashboard(True),{},game_ledger(),{2027:book},NOW)
        self.assertEqual(s["games"],same["games"])

    def test_first_frozen_latest_and_grade(self):
        s=P.update(dashboard(),{},game_ledger(),self.books,NOW)
        first=copy.deepcopy(s["games"][KEY]["first"])
        d=dashboard(True)
        d["slate"][0]["snapshot_captured_at"]="2026-12-20T18:00:00+00:00"
        s=P.update(d,s,game_ledger(),self.books,datetime(2026,12,20,19,tzinfo=timezone.utc))
        self.assertEqual(s["games"][KEY]["first"],first)
        self.assertIn("latest",s["games"][KEY])
        s=P.update({"meta":{"automation":{"mode":"standalone"}}},s,game_ledger(True),
                   self.books,datetime(2026,12,21,8,tzinfo=timezone.utc))
        r=s["games"][KEY]
        self.assertEqual(r["final"]["league_game_id"],10)
        self.assertEqual(r["final"]["players"]["LAL"]["1"]["points"],0)
        report=P.summarize(s)["versions"]
        self.assertEqual(report[P.VERSION+":first"]["graded_games"],1)
        self.assertGreater(report[P.VERSION+":latest"]["results"]["replacement_activated"]["player_games"],0)

    def test_fail_closed_on_incomplete_or_mismatched_final(self):
        s=P.update(dashboard(),{},game_ledger(),self.books,NOW)
        after=datetime(2026,12,21,8,tzinfo=timezone.utc)
        d={"meta":{"automation":{"mode":"standalone"}}}
        bad=game_ledger(True);bad["games"][KEY]["result"]["home"]=121
        self.assertNotIn("final",P.update(d,s,bad,self.books,after)["games"][KEY])
        bad=game_ledger(True);bad["games"][KEY]["start_utc"]="2026-12-21T02:00:00+00:00"
        self.assertNotIn("final",P.update(d,s,bad,self.books,after)["games"][KEY])
        incomplete=P.BoxScores(self.t,self.p[~((self.p.game_id==10)&(self.p.player_id==2))])
        self.assertNotIn("final",P.update(d,s,game_ledger(True),{2027:incomplete},after)["games"][KEY])

    def test_reject_odds_missing_report_stale_and_started(self):
        for edit in ({"markets":[{"books":[{"line":1}]}]},{"injury_report":None},
                     {"carried_snapshot":True},{"status":"STATUS_IN_PROGRESS"},
                     {"snapshot_captured_at":"2026-12-19T17:00:00+00:00"}):
            d=dashboard();d["slate"][0].update(edit)
            self.assertFalse(P.update(d,{},game_ledger(),self.books,NOW)["games"],edit)
        self.assertFalse(P.update(dashboard(),{},game_ledger(),self.books,
                                 datetime(2026,12,21,2,tzinfo=timezone.utc))["games"])
        with self.assertRaises(ValueError):
            P.update({"meta":{"automation":{"mode":"normal"}}},{},game_ledger(),self.books,NOW)

    def test_same_game_id_ambiguity_never_grades(self):
        s=P.update(dashboard(),{},game_ledger(),self.books,NOW)
        self.book.fixtures[("2026-12-20","BOS","LAL")]*=2
        result=P.update({"meta":{"automation":{"mode":"standalone"}}},s,game_ledger(True),self.books,
                        datetime(2026,12,21,8,tzinfo=timezone.utc))
        self.assertNotIn("final",result["games"][KEY])


if __name__=="__main__":
    unittest.main()
