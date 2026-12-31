"""Regression tests: disable odds fetches, not just their display."""
from __future__ import annotations
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
import os
import unittest
import college
import past_lines
import soccer
import ufc
import run
from datetime import date
from data.types import Game, TeamSide, MarketLine
from models.base import Projection, GameContext
from models.pipeline import run_game_pipeline
from models.nfl import posted_starters
from models import college_rating
from tests.test_college import event, season

NOW = datetime(2026, 12, 26, 17, tzinfo=timezone.utc)


class StandaloneIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.mode = patch.dict(os.environ, {"RUSSDEX_STANDALONE": "1"})
        self.mode.start()
        self.addCleanup(self.mode.stop)

    def test_history_and_nfl_listing_disabled(self):
        with patch.object(past_lines, "load", side_effect=AssertionError("historical lines touched")):
            self.assertIsNone(past_lines.expect("nba", "2026-12-26", "H", "A"))
        with patch("models.nfl.Path", side_effect=AssertionError("prop file touched")):
            self.assertEqual(posted_starters("old-odds.json", NOW), {})

    def test_pro_collect_does_not_request_or_restore_odds(self):
        from unittest.mock import Mock
        game = Game("nfl", "1", datetime.now(timezone.utc)+timedelta(hours=3),
                    TeamSide("h","H","Home"),TeamSide("a","A","Away"),
                    lines=[MarketLine(book="fixture",total=99)])
        engine=Mock(); engine.project.return_value=Projection("nfl","1","test",10,40,.6,25,15)
        with patch.object(run.espn,"scoreboard",return_value=[game]), patch.object(run.odds_sources,"attach_multibook",side_effect=AssertionError("odds requested")), patch.object(run.espn,"league_injuries",return_value={"H":[],"A":[]}), patch.object(run,"get_engine",return_value=engine), patch.object(run,"_live_elo_pred",return_value=(None,0,0)), patch.object(run.weather,"game_weather",return_value=None), patch.object(run,"run_game_pipeline") as pipeline:
            pipeline.return_value=Mock(proj=engine.project.return_value,alerts=[])
            result=run.collect("nfl",date.today(),False,None,pregame_only=True)
        self.assertEqual(game.lines,[])
        self.assertEqual(result["odds"]["provider"],"disabled_standalone")
        self.assertFalse(pipeline.call_args.kwargs["use_market_anchor"])
        self.assertIsNone(pipeline.call_args.kwargs["past"])

    def test_pipeline_rejects_explicit_odds_and_market_adjustments(self):
        game=Game("nba","2",NOW+timedelta(hours=3),TeamSide("h","H","Home"),TeamSide("a","A","Away"),
                  lines=[MarketLine(book="fixture",total=280)])
        proj=Projection("nba","2","test",4,220,.6,112,108)
        # No market adjustment or alert, even if a caller hands in old prices.
        with patch("models.pipeline.attach_simulation"), patch("past_lines.nudge",side_effect=AssertionError("prop adjustment accepted")), patch("past_lines.apply",side_effect=AssertionError("old lines accepted")):
            r=run_game_pipeline(game,GameContext(),proj,past={"margin":99,"total":99},shift=50,live=True,apply_ensemble=False)
        self.assertEqual(r.game.lines,[])
        self.assertEqual(r.proj.proj_margin_home,4)
        self.assertEqual(r.proj.proj_total,220)
        self.assertFalse(r.alerts)

    def test_college_without_a_book(self):
        with patch.object(college.multibook_free, "_get", side_effect=AssertionError("odds requested")):
            self.assertEqual(college.odds("ncaab", NOW.date()), [])
        scores, _ = season()
        r = college_rating.CollegeRating("ncaab", scores, NOW.date().isoformat())
        games = college.parse_scoreboard({"events":[event(1,"101","104",NOW+timedelta(hours=3))]})
        with patch.object(college, "match", wraps=college.match) as match:
            result = college.update("ncaab", {}, games, [{"id":"market_fixture"}], r, NOW.date(), NOW)
            self.assertEqual(match.call_args.args[1], [])
        self.assertEqual(len(result["cards"]), 1)
        self.assertTrue(all(not m["books"] for m in result["cards"][0]["markets"]))

    def test_soccer_skips_action(self):
        with patch.object(soccer, "fetch_all_standings", return_value={}), patch.object(soccer, "fetch_league_matches", return_value=[]), patch.object(soccer, "fetch_action_soccer", side_effect=AssertionError("odds requested")):
            _, state = soccer.run_update({"slate":[], "recent":[], "meta":{"sports":[]}}, {}, NOW.date(), NOW)
        self.assertEqual(state["cards"], [])

    def test_ufc_skips_both_odds_sources(self):
        with patch.object(ufc, "fetch_action_ufc", side_effect=AssertionError("odds requested")), patch.object(ufc, "fetch_espn_comp_odds", side_effect=AssertionError("odds requested")), patch.object(ufc, "build_card", return_value={"ok":True}) as build:
            bout={"event_id":"a","start":NOW+timedelta(hours=2),"away":{"name":"A Fighter"},"home":{"name":"B Fighter"}}
            self.assertEqual(ufc.enrich_bouts([bout],NOW,fetch_profiles=False), [{"ok":True}])
            self.assertEqual(build.call_args.args[1], [])

if __name__ == "__main__":
    unittest.main()
