import copy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest

from data.types import Game, TeamSide
from models.base import GameContext, Projection
from models.pipeline import run_game_pipeline
from forecast_pilot import (FACTORS, VERSION, empty_state, errors, injury_coverage,
                            raw_candidate, load_policy, update)

NOW = datetime(2026,12,28,18,tzinfo=timezone.utc)
POLICY={k:v["weight"] for k,v in FACTORS.items()}

def game(sport):
    return Game(sport=sport,event_id="test",start_utc=NOW+timedelta(hours=1),
                home=TeamSide(team_id="1",abbr="H",name="Home"),away=TeamSide(team_id="2",abbr="A",name="Away"))

def ctx():
    return GameContext(captured_utc=NOW.isoformat())

def nba():
    return Projection("nba","test","test",4,224,.6,114,110,
                      adjustments={"nba_research":{"injury_split":{"live_eligible":True,"total_delta":-3.,
                                                                     "home":{"rated_pts":5.}}}})
def card(j, now, factor="nba_injury_split"):
    b={"margin_home":4., "total":220., "home_win_prob":.6}
    p={**b,"total":224.}
    g={"sport":"nba","event_id":str(j),"start_utc":(now+timedelta(hours=1)).isoformat(),
       "snapshot_captured_at":now.isoformat(),"status":"STATUS_SCHEDULED",
       "home":{"abbr":"H"},"away":{"abbr":"A"},"proj":p,
       "live_pilot":{"factor":factor,"version":VERSION,"weight":POLICY[factor],"checked_at":now.isoformat(),"baseline":b,"forecast":p}}
    return g

class PilotTest(unittest.TestCase):
    def test_policy_and_fail_closed(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"state.json"
            self.assertEqual(load_policy(path),{})
            state=empty_state();state["disabled"]["nba_injury_split"]={"reason":"test"}
            path.write_text(json.dumps(state))
            self.assertNotIn("nba_injury_split",load_policy(path))
            self.assertIn("mlb_batting_order",load_policy(path))
            path.write_text("broken")
            self.assertEqual(load_policy(path),{})

    def test_nba_and_real_simulation(self):
        g,p,c=game("nba"),nba(),ctx()
        cand,info=raw_candidate(g,c,p,POLICY,NOW)
        self.assertAlmostEqual(cand.proj_total,223.25)
        self.assertEqual(p.proj_total,224)
        self.assertEqual(cand.proj_margin_home,p.proj_margin_home)
        original=run_game_pipeline(g,c,copy.deepcopy(p),now_utc=NOW,n_sims=2000,apply_ensemble=False).proj
        treatment=run_game_pipeline(g,c,copy.deepcopy(p),now_utc=NOW,n_sims=2000,apply_ensemble=False,pilot_policy=POLICY).proj
        audit=treatment.adjustments["live_pilot"]
        self.assertEqual(audit["baseline"]["total"],original.proj_total)
        self.assertEqual(audit["forecast"]["total"],treatment.proj_total)
        self.assertLess(treatment.proj_total,original.proj_total)
        self.assertAlmostEqual(treatment.proj_home_score+treatment.proj_away_score,treatment.proj_total,places=1)
        self.assertTrue(treatment.simulation)
        self.assertIsNone(raw_candidate(g,c,p,{},NOW))
        self.assertIsNone(raw_candidate(g,c,p,POLICY,NOW+timedelta(hours=2)))
        g.status="STATUS_IN_PROGRESS"
        self.assertIsNone(raw_candidate(g,c,p,POLICY,NOW))

    def test_nba_coverage(self):
        row={"applied_pts":2.,"off_share":.4,"source":"pbpstats_player","miss_prob":1}
        self.assertTrue(injury_coverage([row]))
        self.assertFalse(injury_coverage([{**row,"off_share":None}]))
        self.assertFalse(injury_coverage([{**row,"miss_prob":.5}]))
        self.assertFalse(injury_coverage([{**row,"source":"fallback_flat"}]))

    def test_nhl_incomplete(self):
        g,c=game("nhl"),ctx()
        p=Projection("nhl","test","test",.4,6,.6,3.2,2.8)
        cov={"reported":1,"rated":1,"unrated":0,"players":[{"name":"Player","coverage":"rated","miss_prob":1}]}
        p.adjustments={"nhl_research":{"skater_coverage":{"home":cov,"away":{"reported":0,"rated":0,"unrated":0}},
                                        "skaters":{"home":{"offense_lost":.2,"defense_lost":.1}}}}
        cand,_=raw_candidate(g,c,p,POLICY,NOW)
        self.assertLess(cand.proj_home_score,p.proj_home_score)
        self.assertGreater(cand.proj_away_score,p.proj_away_score)
        cov["unrated"]=1
        self.assertIsNone(raw_candidate(g,c,p,POLICY,NOW))
        cov["unrated"]=0;cov["players"][0]["miss_prob"]=.5
        self.assertIsNone(raw_candidate(g,c,p,POLICY,NOW))

    def test_mlb_exact_batting_order(self):
        g,c=game("mlb"),ctx()
        p=Projection("mlb","test","test",.4,8,.6,4.2,3.8)
        order={"status":"posted","rated":9,"game_pk":12,"checked_at":NOW.isoformat(),"delta":.3,
               "players":[{"player_id":j} for j in range(1,10)]}
        p.adjustments={"mlb_research":{"batting_orders":{"home":order,"away":{**order,"delta":-.1,"players":[{"player_id":j} for j in range(11,20)]}}}}
        cand,_=raw_candidate(g,c,p,POLICY,NOW)
        self.assertAlmostEqual(cand.proj_home_score,4.35)
        self.assertAlmostEqual(cand.proj_away_score,3.75)
        order["rated"]=8
        self.assertIsNone(raw_candidate(g,c,p,POLICY,NOW))
        order["rated"]=9;order["game_pk"]=13
        self.assertIsNone(raw_candidate(g,c,p,POLICY,NOW))

    def test_soccer_distribution(self):
        import soccer
        from soccer_challenger import apply_xi_pilot, projection
        base={"home":1.6,"away":1.1}
        p=projection(1.6,1.1);p.update(margin_home=.5,total=2.7)
        g={"proj":p,"home":{"abbr":"H"},"away":{"abbr":"A"},"markets":[
            {"market":"moneyline","consensus":{"fair_prob_b":.5},"model":{}},
            {"market":"total","consensus":{"line":2.5},"model":{}},
            {"market":"spread","consensus":{"line":-.5},"model":{}}]}
        xi={"home":{"delta":.3,"recent_starts_covered":50},"away":{"delta":-.15,"recent_starts_covered":50}}
        apply_xi_pilot(g,base,xi,POLICY,NOW.timestamp())
        p=g["proj"];m=g["markets"]
        self.assertIn("live_pilot",g)
        self.assertAlmostEqual(sum(p[k] for k in ("home_win_prob","draw_prob","away_win_prob")),1)
        self.assertEqual(m[0]["model"]["prob_b"],p["home_win_prob"])
        self.assertEqual(m[0]["consensus"]["fair_prob_b"],.5)
        self.assertEqual(m[1]["model"]["prob_a"],soccer.total_over_prob(soccer.score_matrix(1.675,1.0625),2.5))

    def test_freeze_identity_and_rollback(self):
        state=empty_state(); finals=[]
        for j in range(60):
            now=NOW+timedelta(days=j//4)
            g=card(j,now)
            update({"slate":[g]},state,now)
            # Subsequent forecasts may not overwrite the first paired observation.
            changed=copy.deepcopy(g);changed["proj"]["total"]=230
            update({"slate":[changed]},state,now)
            if j==0:
                wrong=copy.deepcopy(g);wrong["home"]["abbr"]="X"
                wrong.update(status="STATUS_FINAL",result={"home_score":112,"away_score":108})
                update({"recent":[wrong]},state,now+timedelta(hours=2))
                self.assertNotIn("errors",next(iter(state["records"].values())))
            final=copy.deepcopy(g);final.update(status="STATUS_FINAL",result={"home_score":112,"away_score":108})
            finals.append(final)
        report=update({"recent":finals},state,NOW+timedelta(days=16))
        f=report["forecast_pilot_results"]["factors"]["nba_injury_split"]
        self.assertEqual(f["graded"],60)
        self.assertEqual(f["metrics"]["total"],{"baseline":0.,"pilot":4.})
        self.assertEqual(f["status"],"rolled_back")
        self.assertNotIn("nhl_skaters",state["disabled"])
        update({"recent":[]},state,NOW+timedelta(days=17))
        self.assertIn("nba_injury_split",state["disabled"])

    def test_no_carried_or_late_pairs(self):
        state=empty_state()
        g=card(1,NOW);g["carried_snapshot"]=True
        update({"slate":[g]},state,NOW)
        g.pop("carried_snapshot")
        update({"slate":[g]},state,NOW+timedelta(hours=2))
        self.assertFalse(state["records"])

if __name__=="__main__":
    unittest.main()
