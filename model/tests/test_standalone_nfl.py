"""Guard against look-ahead, identity errors, and retroactive challenger claims."""
from datetime import datetime, timezone, timedelta
from copy import deepcopy
import unittest
import pandas as pd
from research import standalone_nfl as N
from tests.test_standalone import card, dash, NOW, START
import standalone


def fixture():
    rows=[]
    for season in (2023,2024,2025,2026):
        for week in range(1,19):
            d=datetime(season,9,1)+timedelta(days=7*(week-1))
            for i,(h,a,hq,aq) in enumerate((("PHI","DAL","H1","A1"),("KC","DEN","K1","D1"),("DAL","KC","A2" if week==4 else "A1","K1"))):
                rows.append(dict(game_id=f"{season}-{week}-{i}",season=season,week=week,gameday=d.strftime("%Y-%m-%d"),
                    gametime="13:00",espn=season*1000+week*10+i,home_team=h,away_team=a,home_score=26,away_score=20,
                    location="Home",home_qb_id=hq,away_qb_id=aq,home_qb_name=f"Name {hq}",away_qb_name=f"Name {aq}",
                    spread_line=1000,home_moneyline=-999))
    return pd.DataFrame(rows)


class OutcomeTests(unittest.TestCase):
    def test_discard_odds_and_future(self):
        original=fixture(); bad=original.copy()
        mask=(bad.season==2026)&(bad.week>=8)
        bad.loc[mask,"home_score"]=10000
        bad.loc[mask,"home_qb_id"]="future"
        bad.loc[:,"spread_line"]=-10000
        a,b=map(N.load_games,(original,bad))
        self.assertNotIn("spread_line",a)
        cutoff=datetime(2026,10,20).date()
        h1,h2=N.training(a,2026,8,cutoff),N.training(b,2026,8,cutoff)
        pd.testing.assert_frame_equal(h1,h2)
        pred=lambda h:N.predict(h,N.fit(h,2026,8),"PHI","DAL",False)
        self.assertEqual(pred(h1),pred(h2))

    def test_replace_out_but_not_unknown(self):
        names={"nameh1":{"H1"},"nameh2":{"H2"},"dupe":{"H1","H2"}}
        rows=[{"team":"PHI","position":"QB","player":"Name H1","status":"Out"},
              {"team":"DAL","position":"QB","player":"Name H2","status":"Out"},
              {"team":"PHI","position":"QB","player":"Dupe","status":"Out"},
              {"team":"PHI","position":"WR","player":"Name H2","status":"Out"}]
        miss,unknown=N.availability(names,"PHI",rows)
        self.assertEqual(miss,{"H1":1.})
        self.assertEqual(unknown,["Dupe"])
        self.assertEqual(N.qb_distribution(["H2","H1"],miss),{"H2":1.})
        self.assertEqual(N.qb_distribution(["H2","H1"],{"H1":.5}),{"H1":.5,"H2":.5})
        self.assertEqual(N.qb_distribution(["H1"],{"H1":1}),{None:1.})
        self.assertEqual(N.qb_distribution(["H1","H2"],{"H1":1,"H2":1}),{None:1.})

    def test_paired_week_bootstrap(self):
        rows=[{"block": str(w), "actual_margin":3., "qb_margin":4., "score_only_margin":5.,
               "qb_win":.6, "score_only_win":.6} for w in range(12)]
        out=N.metrics(rows)
        self.assertEqual(out["paired_mae_delta_95pct_week_bootstrap_vs_score_only"],[-1.,-1.])
        self.assertNotIn("paired_mae_delta_95pct_week_bootstrap_vs_score_only",N.metrics(rows[:2]))

    def test_current_exact_identity_and_not_target_starter(self):
        g=N.load_games(fixture()); target=g[(g.season==2026)&(g.week==8)].iloc[0]
        start=datetime.combine(target.gameday.date(),datetime.strptime(target.gametime,"%H:%M").time(),N.ET)
        now=start-timedelta(hours=2)
        c=card("nfl",str(target.espn))
        c.update(start_utc=start.isoformat(), snapshot_captured_at=now.isoformat(),
                 home={"abbr":target.home_team},away={"abbr":target.away_team})
        r=N.current_candidates(g,dash([c]),now)
        self.assertIn(str(target.espn),r)
        modified=g.copy()
        modified.loc[modified.game_id==target.game_id,"home_qb_id"]="FUTURE"
        self.assertEqual(r,N.current_candidates(modified,dash([c]),now))
        stale=deepcopy(c);stale["start_utc"]=(start+timedelta(hours=1)).isoformat()
        self.assertFalse(N.current_candidates(g,dash([stale]),now))
        wrong=deepcopy(c);wrong["away"]["abbr"]="NYJ"
        self.assertFalse(N.current_candidates(g,dash([wrong]),now))
        self.assertFalse(N.current_candidates(g,dash([c]),start))
        self.assertFalse(N.current_candidates(g,dash([c],mode="normal"),now))

    def test_forward_pair_frozen_and_scored(self):
        g=card("nfl")
        candidate={"version":N.VERSION,"qb_margin":4.,"score_only_margin":2.,"qb_win":.7,"score_only_win":.6}
        state=standalone.update(dash([g]),{},NOW,{"1":candidate})
        changed={**candidate,"qb_margin":20}
        standalone.update(dash([g]),state,NOW+timedelta(minutes=10),{"1":changed})
        self.assertEqual(state["games"]["nfl:1"]["outcome_only_nfl"]["qb_margin"],4)
        missed=standalone.update(dash([g]),{},NOW)
        standalone.update(dash([g]),missed,NOW+timedelta(minutes=10),{"1":candidate})
        self.assertNotIn("outcome_only_nfl",missed["games"]["nfl:1"])
        g["status"]="STATUS_FINAL";g["result"]={"home_score":24,"away_score":20}
        standalone.update(dash(recent=[g]),state,START+timedelta(hours=4))
        paired=standalone.summarize(state)["nfl_outcome_only_challengers"][N.VERSION]
        self.assertEqual(paired["n"],1)
        self.assertEqual(paired["qb"]["mae"],0)
        self.assertEqual(paired["scores_only"]["mae"],2)
        self.assertEqual(paired["incumbent"]["mae"],1)


if __name__=="__main__":unittest.main()
