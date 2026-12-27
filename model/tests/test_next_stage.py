from datetime import date,datetime,timezone,timedelta
import unittest
import pandas as pd
from research.next_stage import ufc_odds_match,lag_replay,qb_features
from research.extended_sports_audit import Fighter
from research.extended_shadow import update,unique_names
from soccer import LEAGUES

class NextStageTests(unittest.TestCase):
    def test_odds_orientation_and_ambiguity(self):
        rows=[{"day":"2024-01-02","fighters":["José","B"],"actual":0}]
        odds=pd.DataFrame([{"date":"2024-01-02","R_fighter":"B","B_fighter":"Jose","R_odds":150,"B_odds":-150}])
        matched=ufc_odds_match(rows,odds)
        self.assertEqual(len(matched),1);self.assertAlmostEqual(matched[0]["closing"][0],.6)
        self.assertEqual(ufc_odds_match(rows,pd.concat([odds,odds])),[])
        self.assertEqual(ufc_odds_match(rows,odds.assign(date="2024-01-03")),[])

    def test_xg_delay(self):
        days=[date(2024,1,1)+timedelta(days=i*8) for i in range(15)]
        d=pd.DataFrame([{"day":day,"season_year":2024,"home_team":"A","away_team":"B",
                         "home_score":2,"away_score":1,"xg_home":1.9,"xg_away":.9} for day in days])
        original=lag_replay(d,LEAGUES[0],days[-1])
        changed=d.copy();changed.loc[9,"xg_home"]=8
        revised=lag_replay(changed,LEAGUES[0],days[-1])
        before=[r for r in original if r["day"]<=str(days[12])]
        self.assertEqual(before,[r for r in revised if r["day"]<=str(days[12])])
        self.assertNotEqual(original[-1]["delayed_xg"],revised[-1]["delayed_xg"])

    def test_infer_qb_without_current_result(self):
        games=pd.DataFrame([{"gid":str(i),"h":"1","a":"2","day":day,"season":2024} for i,day in
                            [(1,"2024-09-01"),(2,"2024-09-01"),(3,"2024-09-08"),(4,"2024-09-15")]])
        boxes=pd.DataFrame([{"gid":str(i),"team":t,"opp":o,"qb":q,"epa":e,"n":40}
                            for i in range(1,4) for t,o,q,e in [("1","2","11" if i<3 else "13",.4),("2","1","22",-.2)]])
        f=qb_features(games,boxes)
        self.assertFalse(f.iloc[0].qb_ready);self.assertFalse(f.iloc[1].qb_ready)
        self.assertTrue(f.iloc[2].qb_ready)
        self.assertEqual(f.iloc[2].qb_h,"11")
        self.assertEqual(f.iloc[3].qb_h,"13")

    def test_forward_ledger_frozen_and_no_late_capture(self):
        now=datetime(2026,12,27,12,tzinfo=timezone.utc)
        h=Fighter(wins=5,losses=2,minutes=40,last=date(2026,11,1))
        a=Fighter(wins=2,losses=2,minutes=30,last=date(2026,10,1))
        states=unique_names({"A":a,"H":h})
        card={"sport":"ufc","event_id":"event","home":{"name":"H","athlete_id":"1"},"away":{"name":"A","athlete_id":"2"},
              "start_utc":(now+timedelta(hours=4)).isoformat(),"snapshot_captured_at":now.isoformat(),
              "proj":{"home_win_prob":.6},"markets":[{"market":"moneyline","consensus":{"fair_prob_b":.55},
                                                     "books":[{"stale":False,"quote_age_min":2}]}]}
        ledger=update({"slate":[card]}, {},now,states,{}, {})
        row=ledger["games"]["ufc:event"]; orig=row["paired"].copy()
        card["proj"]["home_win_prob"]=.8
        update({"slate":[card]},ledger,now+timedelta(minutes=10),states,{}, {})
        self.assertEqual(row["paired"],orig)
        card["result"]={"home_score":1,"away_score":0}
        update({"recent":[card]},ledger,now+timedelta(hours=5),states,{}, {})
        self.assertEqual(ledger["summary"]["ufc"]["paired_market"]["n"],1)
        self.assertEqual(update({"slate":[card]}, {},now+timedelta(hours=5),states,{}, {})["games"],{})

if __name__=="__main__":unittest.main()
