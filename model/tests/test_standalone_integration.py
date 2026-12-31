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

    def test_college_without_a_book(self):
        with patch.object(college.multibook_free, "_get", side_effect=AssertionError("odds requested")):
            self.assertEqual(college.odds("ncaab", NOW.date()), [])
        scores, _ = season()
        r = college_rating.CollegeRating("ncaab", scores, NOW.date().isoformat())
        games = college.parse_scoreboard({"events":[event(1,"101","104",NOW+timedelta(hours=3))]})
        result = college.update("ncaab", {}, games, [], r, NOW.date(), NOW)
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
