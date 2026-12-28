import unittest
from datetime import date,timedelta,datetime,timezone
from unittest import mock
from types import SimpleNamespace
import pandas as pd
from models.player_factor_context import nba_split_ratings,nba_rotation_split,nba_injury_split,hockey_skater_rows,hockey_skater_losses
from models.nhl_form import recent_form,recent_score_deltas
from nba_challenger import candidates as nba_candidates
from ice_diamond_challenger import candidates as nhl_candidates

class Factors(unittest.TestCase):
    def test_split_snapshot_strict(self):
        f=pd.DataFrame([{"player_id":1,"as_of":"2026-12-25","o_current_impact":3,"d_current_impact":1,"current_impact":4},
                        {"player_id":1,"as_of":"2026-12-27","o_current_impact":9,"d_current_impact":1,"current_impact":10},
                        {"player_id":2,"as_of":"2026-12-25","o_current_impact":3,"d_current_impact":1,"current_impact":9}])
        self.assertEqual(nba_split_ratings(f,"2026-12-27"),{1:(3.,1.)})
        self.assertEqual(nba_split_ratings(f,"2026-12-25"),{})
        self.assertEqual(nba_split_ratings(f,"2027-02-20"),{})
    def test_rotation_offense_vs_defense(self):
        usual={i:24. for i in range(10)}
        h=SimpleNamespace(minutes=[usual]*10)
        ratings={i:(0.,0.) for i in usual}
        ratings[0]=(6.,0.);ratings[1]=(0.,6.)
        o={**usual,0:0.,2:48.}
        d={**usual,1:0.,2:48.}
        x=nba_rotation_split(h,o,ratings);y=nba_rotation_split(h,d,ratings)
        self.assertLess(x["off_delta"],0);self.assertAlmostEqual(x["def_delta"],0)
        self.assertLess(y["def_delta"],0);self.assertAlmostEqual(y["off_delta"],0)
        self.assertIsNone(nba_rotation_split(h,o,{0:(6.,0.)}))
    def test_injury_replacement_only(self):
        self.assertAlmostEqual(nba_injury_split([{"applied_pts":4.,"off_share":1.}],4.)["delta"],-2.4)
        self.assertAlmostEqual(nba_injury_split([{"applied_pts":4.,"off_share":0.}],4.)["delta"],4.)
        self.assertIsNone(nba_injury_split([{"applied_pts":4.}],4.))
        self.assertAlmostEqual(nba_injury_split([{"applied_pts":4.,"off_share":1.}],2.)["delta"],-1.2)
    def test_skater_on_off_and_coverage(self):
        row={"name":"Test Skater","team":"PHI","position":"C","situation":"5on5","games_played":20,"icetime":18000,"timeOnBench":36000,
             "OnIce_F_xGoals":20,"OnIce_A_xGoals":10,"OffIce_F_xGoals":20,"OffIce_A_xGoals":30}
        roster=hockey_skater_rows(pd.DataFrame([row]))["PHI"];inj=[{"player":"Test Skater","status":"Out"}];mp=lambda s:1. if s=="Out" else 0.
        a=hockey_skater_losses(roster,inj,20.,mp);b=hockey_skater_losses(roster,inj,40.,mp)
        self.assertGreater(a["offense_lost"],0);self.assertGreater(a["defense_lost"],0)
        self.assertGreater(a["offense_lost"],b["offense_lost"])
        self.assertIsNone(hockey_skater_losses(roster,[{"player":"Unknown","status":"Out"}],20.,mp))
        self.assertIsNone(hockey_skater_losses(hockey_skater_rows(pd.DataFrame([row,row]))["PHI"],inj,20.,mp))
    def test_same_name_different_positions(self):
        row={"name":"Same Name","team":"VAN","position":"C","playerId":123,"situation":"5on5","games_played":20,"icetime":18000,"timeOnBench":36000,
             "OnIce_F_xGoals":20,"OnIce_A_xGoals":10,"OffIce_F_xGoals":20,"OffIce_A_xGoals":30}
        defender={**row,"position":"D","playerId":456}
        roster=hockey_skater_rows(pd.DataFrame([row,defender]))["VAN"]
        unavailable=lambda s:1.
        injury={"player":"Same Name","status":"Out","position":"C"}
        adjusted=hockey_skater_losses(roster,[injury,injury],20.,unavailable)
        self.assertEqual([p["position"] for p in adjusted["players"]],["C"])
        self.assertIsNone(hockey_skater_losses(roster,[{**injury,"position":None}],20.,unavailable))
        self.assertIsNone(hockey_skater_losses(roster,[{**injury,"position":"G"}],20.,unavailable))
        self.assertIsNone(hockey_skater_losses(hockey_skater_rows(pd.DataFrame([defender]))["VAN"],[injury],20.,unavailable))
        self.assertIsNone(hockey_skater_losses(hockey_skater_rows(pd.DataFrame([row,{**row,"position":"LW","playerId":789}]))["VAN"],[injury],20.,unavailable))
        both=hockey_skater_losses(roster,[injury,{**injury,"position":"D"}],20.,unavailable)
        self.assertEqual({p["position"] for p in both["players"]},{"C","D"})

    def test_recent_form_no_same_day(self):
        end=date(2026,12,27)
        rows=[]
        for i in range(20):
            rows.append({"team":"PHI","situation":"5on5","gameDate":int((end-timedelta(days=20-i)).strftime("%Y%m%d")),"gameId":i,"opposingTeam":"BOS","iceTime":3000,
                         "flurryScoreVenueAdjustedxGoalsFor":1.8 if i<12 else 3.0,"flurryScoreVenueAdjustedxGoalsAgainst":2.2})
        rows.append({**rows[-1],"gameId":99,"gameDate":20261227,"flurryScoreVenueAdjustedxGoalsFor":100})
        tr={"PHI":{"games":20,"xgf60":2.5,"xga60":2.5},"BOS":{"games":20,"xgf60":2.5,"xga60":2.5}}
        f=recent_form(pd.DataFrame(rows),"PHI",tr,2.5,"2026-12-27")
        self.assertEqual(f["recent_games"],8);self.assertEqual(f["season_games"],20)
        self.assertGreater(f["off_delta60"],0);self.assertAlmostEqual(f["def_delta60"],0)
        self.assertIsNone(recent_form(pd.DataFrame(rows[:5]),"PHI",tr,2.5,"2026-12-27"))
        self.assertGreater(recent_score_deltas(f,f)[0],0)
    def test_nba_engine_production_unchanged(self):
        from models import nba
        from data.types import Game,TeamSide
        from models.base import GameContext
        from tests.test_nba_lineup import logs,RATING
        def project(splits):
            e=nba.NBAEngine(season="2026-27")
            e._recent_games={}
            e._ratings={"teams":{t:dict(ortg=114,drtg=112,net=2,pace=99,games=20) for t in ("LAL","BOS")},"lg_ortg":114.,"lg_pace":99.}
            e._player_index={"loaded":True,"sdv_loaded":True,"by_team_name":{},"by_name":{}}
            rows=[dict(player_id=p,as_of="2026-11-20",current_impact=v,**({"o_current_impact":v,"d_current_impact":0.} if splits else {})) for p,v in RATING.items()]
            g=Game(sport="nba",event_id="1",home=TeamSide("LAL","LAL","L"),away=TeamSide("BOS","BOS","B"),start_utc=datetime(2026,11,25,1,tzinfo=timezone.utc))
            with mock.patch.object(nba.advanced,"nba_season_logs",return_value=logs()),mock.patch.object(nba.advanced,"nba_current_impact",return_value=pd.DataFrame(rows)):
                return e.project_raw(g,GameContext(injuries={"LAL":[{"player":"Player1 Name","status":"Out"}]}))
        plain,split=project(False),project(True)
        self.assertIsNotNone(split.adjustments["nba_research"]["player_split"])
        self.assertEqual((plain.proj_margin_home,plain.proj_total,plain.home_win_prob),(split.proj_margin_home,split.proj_total,split.home_win_prob))

    def test_nhl_engine_production_unchanged(self):
        from models import nhl
        from data.types import Game,TeamSide
        from models.base import GameContext
        def project(form):
            e=nhl.NHLEngine(season=2026)
            team={"games":20.,"xgf60":2.5,"xga60":2.5,"pp_xgf60":7.5,"pk_xga60":7.5,"finishing":0.,"pp_minutes":6.6,"pk_minutes":6.6}
            e._team_ratings={"teams":{"PHI":team,"BOS":team},"lg_xgf60":2.5,"lg_pp":7.5,"lg_pk":7.5}
            e._goalies={}
            g=Game(sport="nhl",event_id="2",home=TeamSide("PHI","PHI","P"),away=TeamSide("BOS","BOS","B"),start_utc=datetime.now(timezone.utc)+timedelta(hours=2))
            with mock.patch.object(e,"_is_b2b",return_value=False),mock.patch.object(e,"_get_dailyfaceoff",return_value={}),mock.patch.object(e,"_research_skater_rows",return_value={}),mock.patch.object(e,"_research_form",return_value=form):
                return e.project_raw(g,GameContext())
        plain=project(None);trial=project({"off_delta60":.2,"def_delta60":0.})
        self.assertIsNotNone(trial.adjustments["nhl_research"].get("recent_form"))
        self.assertEqual((plain.proj_margin_home,plain.proj_total,plain.home_win_prob),(trial.proj_margin_home,trial.proj_total,trial.home_win_prob))

    def test_challenger_weights_and_no_double_count(self):
        ens={"ensemble":{"ml":{"weights":[.3,.7]},"total":{"weights":[.5,.5]}}}
        g={"sport":"nhl","proj":{"margin_home":1.,"total":6.},"ensemble_inputs":ens,"ice_diamond_inputs":{"skaters":{"margin_delta":-.4,"total_delta":.2},"recent_form":{"margin_delta":.1,"total_delta":-.2}}}
        v=nhl_candidates(g)
        self.assertAlmostEqual(v["nhl_skaters"]["margin"]["delta"],-.12)
        self.assertAlmostEqual(v["nhl_recent_form"]["total"]["delta"],-.1)
        self.assertEqual(len(v),2)
        s={"off_delta":-3.,"def_delta":0.,"games":10,"rated_minutes_pct":100.}
        h={"sport":"nba","proj":{"margin_home":2.,"total":225.},"ensemble_inputs":ens,
           "nba_inputs":{"baseline_pace":100.,"baseline_injury_total":-2.,"player_split":{"home":s,"away":s},"injury_split":{"total_delta":-2.}}}
        v=nba_candidates(h)
        self.assertAlmostEqual(v["player_split_lineup"]["total"]["delta"],-1.)
        self.assertAlmostEqual(v["player_split_injuries"]["total"]["delta"],-1.)
        self.assertNotIn("margin",v["player_split_lineup"])
        self.assertNotIn("combined",v)
if __name__=="__main__":unittest.main()
