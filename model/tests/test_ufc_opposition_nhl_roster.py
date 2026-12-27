import unittest
from datetime import date,datetime,timezone,timedelta
import numpy as np
import pandas as pd
from research.ufc_opposition import State, feature, predict, replay, FEATURES
from research.extended_shadow import update,unique_names
from research.nhl_roster_study import History,roster_delta,player_values

class Research(unittest.TestCase):
    def test_swap_and_future_history(self):
        a=State(elo=1600,wins=5,losses=2,minutes=40,last=date(2025,1,1))
        b=State(elo=1500,wins=3,losses=3,minutes=40,last=date(2025,1,1))
        day=date(2025,4,1)
        f=feature(a,b,day)
        a.history.append((day,[1,10.,1.,10.,10.,10.,10.,10.]))
        np.testing.assert_allclose(f,feature(a,b,day))
        np.testing.assert_allclose(f,-feature(b,a,day))
        c=np.ones(len(FEATURES));self.assertAlmostEqual(predict(f,c)[0],predict(-f,c)[1])
    def test_same_day_fights(self):
        days=["2024-01-01","2024-02-01","2024-03-01"]
        events=pd.DataFrame([{"EVENT":str(i),"DATE":day} for i,day in enumerate(days)])
        rs=[];stats=[]
        for i,day in enumerate(days):
            for j in range(2 if i==2 else 1):
                bout="A vs. B"
                # distinct URL, same date. Repeated bout is a synthetic stress test.
                rs.append({"URL":str(i)+str(j),"EVENT":str(i),"BOUT":bout,"OUTCOME":"W/L","ROUND":3,"TIME":"5:00"})
                for rnd in range(1,4):
                    for nm in ("A","B"):
                        stats.append({"EVENT":str(i),"BOUT":bout,"ROUND":f"Round {rnd}","FIGHTER":nm,"SIG.STR.":"10 of 20","TD":"1 of 2"})
        data=pd.DataFrame(rs);first,_=replay(events,data,pd.DataFrame(stats),date(2024,3,1))
        data.loc[2,"OUTCOME"]="L/W"
        changed,_=replay(events,data,pd.DataFrame(stats),date(2024,3,1))
        self.assertEqual(len(first),2);self.assertEqual(first[1]["features"],changed[1]["features"])
    def test_new_ledger_frozen_separate(self):
        now=datetime(2026,12,27,tzinfo=timezone.utc)
        h=State(elo=1600,wins=5,losses=2,minutes=40,last=date(2026,11,1))
        a=State(elo=1500,wins=3,losses=3,minutes=40,last=date(2026,10,1))
        s=unique_names({"H":h,"A":a})
        coef=np.ones(len(FEATURES))
        new={"fighters":s,"coefficients":{"opposition":coef,"elo_defense":coef},"latest":"2026-12-12"}
        card={"sport":"ufc","event_id":"event","home":{"name":"H","athlete_id":"1"},"away":{"name":"A","athlete_id":"2"},
              "start_utc":(now+timedelta(hours=4)).isoformat(),"snapshot_captured_at":now.isoformat(),
              "proj":{"home_win_prob":.6},"markets":[{"market":"moneyline","consensus":{"fair_prob_b":.55},"books":[{"stale":False,"quote_age_min":2}]}]}
        l=update({"slate":[card]},{},now,s,{}, {},opposition=new)
        r=l["games"]["ufc:event"];self.assertIn("opposition_paired",r);old=r["paired"].copy();op=r["opposition_paired"].copy()
        h.elo=1800
        update({"slate":[card]},l,now+timedelta(minutes=10),s,{}, {},opposition=new)
        self.assertEqual(r["paired"],old);self.assertEqual(r["opposition_paired"],op)
        card["result"]={"home_score":1,"away_score":0}
        update({"recent":[card]},l,now+timedelta(hours=5),s,{}, {},opposition=new)
        self.assertEqual(l["summary"]["ufc"]["opposition"]["paired_market"]["n"],1)
    def test_roster_participation(self):
        h=History(games=20)
        for i in range(20):
            h.players[i]=np.array([20.,18000.,36000.,20.,8.,25.,40.])
        self.assertGreater(len(player_values(h)),10)
        # Full attendance exactly matches team history, so no double charge.
        np.testing.assert_allclose(roster_delta(h,set(range(20))),[0,0])
        d=roster_delta(h,set(range(19)))
        self.assertLess(d[0],0);self.assertLess(d[1],0)
        self.assertIsNone(roster_delta(h,{1,2}))
if __name__=="__main__":unittest.main()
