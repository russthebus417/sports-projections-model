from copy import deepcopy
import unittest
import pandas as pd
from research import standalone_team as S


def fixtures():
    rows=[]
    for i in range(25):
        day=pd.Timestamp("2023-09-01")+pd.Timedelta(days=i)
        for j,(h,a) in enumerate((("A","B"),("C","D"))):
            rows.append(dict(game_id=f"{i}-{j}",season=2023,date=day,home=h,away=a,
                             hs=25+i%4,neutral=False,**{"as":20+j, "spread":99}))
    return pd.DataFrame(rows)


class TestOpponentScores(unittest.TestCase):
    def test_effects_learn_offense_and_defense_and_neutral(self):
        m=S.OpponentScores("nfl")
        m.advance("2023-09-01")
        for i in range(20):
            m.update("A","B",35,10)
            m.update("C","B",20,10)
            m.update("A","D",35,20)
        a=m.predict("A","C", True)
        self.assertGreater(a["margin"], 0)
        self.assertAlmostEqual(a["margin"], -m.predict("C","A", True)["margin"], places=10)
        self.assertAlmostEqual(a["total"], m.predict("C","A", True)["total"], places=10)

    def test_future_and_same_day_results_do_not_enter_inference(self):
        g=fixtures()
        changed=g.copy()
        changed.loc[changed.date >= pd.Timestamp("2023-09-17"),"hs"]=999
        changed["spread"]=-9999
        a=S.replay(g,"nfl",2023,2023)
        b=S.replay(changed,"nfl",2023,2023)
        for x,y in zip(a,b):
            if int(x["game"].split("-")[0])<=16:
                self.assertEqual(x["opponent"],y["opponent"])
                self.assertEqual(x["elo"],y["elo"])
        self.assertNotIn("spread",S.clean(g))

    def test_decay_and_date_order(self):
        m=S.OpponentScores("nba");m.advance("2023-09-01");m.update("A","B",130,85)
        early=m.predict("A","B", True)["margin"]
        m.advance("2024-09-01")
        self.assertLess(m.predict("A","B", True)["margin"],early)
        with self.assertRaises(ValueError):m.advance("2023-09-01")

    def test_live_total_ignores_target_and_same_day_results(self):
        from tests.test_standalone import card,dash,NOW
        from datetime import timedelta
        pre=[]
        for i in range(150):
            pre.append({"game_id":f"historic{i}", "season":2026, "gameday":(pd.Timestamp("2026-12-30")-pd.Timedelta(days=i)).strftime("%Y-%m-%d"),
                        "home_team":"H","away_team":"A","home_score":25,"away_score":20,
                        "location":"Home","espn":1000+i})
        pre.append({"game_id":"current", "season":2026, "gameday":"2026-12-31","home_team":"H","away_team":"A",
                    "home_score":None,"away_score":None,"location":"Home","espn":1})
        raw=pd.DataFrame(pre);g=card("nfl")
        a=S.live_nfl_totals(raw,dash([g]),{"1":{}},NOW)
        self.assertIn("1",a)
        raw.loc[raw.espn==1,["home_score","away_score"]]=999
        self.assertEqual(a,S.live_nfl_totals(raw,dash([g]),{"1":{}},NOW))
        self.assertFalse(S.live_nfl_totals(raw,dash([g]),{},NOW))

    def test_pregame_total_candidate_is_frozen(self):
        from tests.test_standalone import card,dash,NOW,START
        from datetime import timedelta
        import standalone
        g=card("nfl")
        g["proj"]["total"]=45
        c={"version":S.VERSION,"elo":46.,"opponent":44.,"blend":45.}
        state=standalone.update(dash([g]),{},NOW,nfl_totals={"1":c})
        standalone.update(dash([g]),state,NOW+timedelta(minutes=5),nfl_totals={"1":{**c,"opponent":200}})
        self.assertEqual(state["games"]["nfl:1"]["outcome_only_nfl_totals"]["opponent"],44)
        g["status"]="STATUS_FINAL";g["result"]={"home_score":24,"away_score":20}
        standalone.update(dash(recent=[g]),state,START+timedelta(hours=4))
        result=standalone.summarize(state)["nfl_outcome_only_total_challengers"][S.VERSION]
        self.assertEqual(result["n"],1)
        self.assertEqual(result["opponent"]["mae"],0)
        self.assertEqual(result["incumbent"]["mae"],1)

    def test_live_score_history_and_frozen_team_comparison(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from tests.test_standalone import card,dash,NOW,START
        from datetime import timedelta
        import run, standalone
        frame=pd.DataFrame([dict(game_id=str(i),season_end=2027,game_date=f"2026-12-{i+11:02d}",
                    abbr_home="H",abbr_away="A",pts_home=110,pts_away=100,neutral=False) for i in range(20)])
        frame.loc[len(frame)]={"game_id":"future","season_end":2027,"game_date":"2026-12-31",
                    "abbr_home":"H","abbr_away":"A","pts_home":999,"pts_away":999,"neutral":False}
        run._LIVE_ELO_CACHE.clear()
        g=SimpleNamespace(home=SimpleNamespace(abbr="H"),away=SimpleNamespace(abbr="A"),neutral_site=False)
        try:
            with patch("backtest.historical_data.load_nba_historical",return_value=frame) as load, patch("config.standalone_predictions",return_value=True):
                prediction,*_=run._live_elo_pred("nba",g,NOW.date())
                self.assertEqual(load.call_count,1)
            cand=prediction["opponent_research"]
            self.assertEqual(cand["last_history_date"],"2026-12-30")
            self.assertEqual(cand["games"],[20,20])
            self.assertLess(cand["opponent"]["total"],250)
            c=card();c["opponent_score_research"]=cand
            state=standalone.update(dash([c]),{},NOW)
            changed={**cand,"opponent":{**cand["opponent"],"total":999}}
            c["opponent_score_research"]=changed
            standalone.update(dash([c]),state,NOW+timedelta(minutes=5))
            self.assertNotEqual(state["games"]["nba:1"]["opponent_score_research"]["opponent"]["total"],999)
            c["status"]="STATUS_FINAL";c["result"]={"home_score":110,"away_score":100}
            standalone.update(dash(recent=[c]),state,START+timedelta(hours=4))
            paired=standalone.summarize(state)["opponent_score_challengers"]["nba"][cand["version"]]
            self.assertEqual(paired["games"],1)
            self.assertEqual(paired["incumbent"]["total_mae"],10)
        finally:
            run._LIVE_ELO_CACHE.clear()

    def test_expiring_score_cache_and_fetch_failure(self):
        import tempfile,os,time
        from unittest.mock import patch,Mock
        from pathlib import Path
        from backtest.historical_data import _download_cached
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"score.csv";p.write_text("old")
            with patch("backtest.historical_data.requests.get") as get:
                _download_cached("https://example.invalid",p,max_age_seconds=3600)
                get.assert_not_called()
                os.utime(p,(time.time()-8000,)*2)
                get.return_value=Mock(content=b"new")
                _download_cached("https://example.invalid",p,max_age_seconds=3600)
                self.assertEqual(p.read_text(),"new")
                os.utime(p,(time.time()-8000,)*2)
                get.side_effect=RuntimeError("test outage")
                with patch("backtest.historical_data.time.sleep"):
                    _download_cached("https://example.invalid",p,max_age_seconds=3600)
                self.assertEqual(p.read_text(),"new")

    def test_ambiguous_duplicate_and_incomplete_games_removed(self):
        g=fixtures();g.loc[0,"hs"]=None
        g=pd.concat([g,g.iloc[[1]]])
        self.assertEqual(len(S.clean(g)),48)
        self.assertEqual(S.summarize([]),{"games":0})
        rows=S.replay(g,"nfl",2023,2023)
        self.assertEqual(S.summarize(rows)["games"],48)


if __name__=="__main__": unittest.main()
