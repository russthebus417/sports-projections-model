"""Offline unit tests for UFC data parsing, fighter projections, grading, and QC."""
from __future__ import annotations

from datetime import datetime, timezone
import unittest

import forecast_tracker
import publication_qc
import ufc


SAMPLE_SCOREBOARD = {
    "events": [
        {
            "id": "600062421",
            "name": "UFC Fight Night: Rodriguez vs. Garcia",
            "date": "2027-01-16T22:00Z",
            "competitions": [
                {
                    "id": "401936039",
                    "date": "2027-01-16T22:00Z",
                    "description": "3 Rnd (5-5-5)",
                    "type": {"abbreviation": "Bantamweight"},
                    "venue": {"fullName": "American Airlines Center", "address": {"city": "Dallas", "state": "TX"}},
                    "broadcasts": [{"names": ["Paramount+"]}],
                    "status": {"period": 0, "displayClock": "-", "type": {"name": "STATUS_SCHEDULED", "completed": False}},
                    "competitors": [
                        {
                            "id": "5068617", "order": 1, "winner": False,
                            "athlete": {"fullName": "Toshiomi Kazama", "shortName": "T. Kazama", "flag": {"href": "https://a.espncdn.com/i/teamlogos/countries/500/jpn.png", "alt": "Japan"}},
                            "records": [{"summary": "11-5-0"}],
                        },
                        {
                            "id": "5369414", "order": 2, "winner": False,
                            "athlete": {"fullName": "John Garza", "shortName": "J. Garza", "flag": {"href": "https://a.espncdn.com/i/teamlogos/countries/500/usa.png", "alt": "USA"}},
                            "records": [{"summary": "6-2-0"}],
                        },
                    ],
                },
                {
                    "id": "401932014",
                    "date": "2027-01-17T02:00Z",
                    "description": "5 Rnd (5-5-5-5-5)",
                    "type": {"abbreviation": "Featherweight"},
                    "venue": {"fullName": "American Airlines Center", "address": {"city": "Dallas", "state": "TX"}},
                    "broadcasts": [{"names": ["Paramount+"]}],
                    "status": {"period": 0, "displayClock": "-", "type": {"name": "STATUS_SCHEDULED", "completed": False}},
                    "competitors": [
                        {
                            "id": "3023804", "order": 1, "winner": False,
                            "athlete": {"fullName": "Steve Garcia", "shortName": "S. Garcia"},
                            "records": [{"summary": "19-5-0"}],
                        },
                        {
                            "id": "3155420", "order": 2, "winner": False,
                            "athlete": {"fullName": "Yair Rodriguez", "shortName": "Y. Rodriguez"},
                            "records": [{"summary": "20-5-0"}],
                        },
                    ],
                },
            ],
        }
    ]
}

SAMPLE_ESPN_ODDS = {
    "items": [
        {
            "provider": {"name": "DraftKings"},
            "overUnder": 2.5,
            "overOdds": -115,
            "underOdds": -105,
            "awayAthleteOdds": {"moneyLine": -135},
            "homeAthleteOdds": {"moneyLine": 115},
        }
    ]
}


class UfcTests(unittest.TestCase):
    def test_parse_scoreboard_and_segments(self):
        bouts = ufc.parse_espn_scoreboard(SAMPLE_SCOREBOARD)
        self.assertEqual(len(bouts), 2)
        self.assertEqual(bouts[0]["card_segment"], "Co-Main Event")
        self.assertEqual(bouts[0]["scheduled_rounds"], 3)
        self.assertEqual(bouts[1]["card_segment"], "Main Event")
        self.assertEqual(bouts[1]["scheduled_rounds"], 5)
        self.assertIn("3023804.png", bouts[1]["away"]["headshot"])

    def test_elapsed_rounds_grading(self):
        self.assertAlmostEqual(ufc.elapsed_rounds(1, "0:58", 5), 0.19, places=2)
        self.assertAlmostEqual(ufc.elapsed_rounds(3, "2:30", 3), 2.5, places=2)
        self.assertAlmostEqual(ufc.elapsed_rounds(3, "5:00", 3), 3.0, places=2)
        self.assertIsNone(ufc.elapsed_rounds(0, "-", 3))

    def test_projection_card_markets_and_publication_qc(self):
        now = datetime(2026, 12, 26, 18, 0, tzinfo=timezone.utc)
        bouts = ufc.parse_espn_scoreboard(SAMPLE_SCOREBOARD)
        main = bouts[1]
        main["away"]["abbr"] = "GARCIA"
        main["home"]["abbr"] = "RODRIGUEZ"
        main["away"]["stats"] = {"strikeLPM": 5.46, "strikeAccuracy": 55.15, "takedownAccuracy": 40.0}
        main["away"]["reach_in"] = 75
        main["home"]["stats"] = {"strikeLPM": 4.65, "strikeAccuracy": 47.0, "takedownAccuracy": 28.0}
        main["home"]["reach_in"] = 71

        lines = ufc.parse_espn_comp_odds(SAMPLE_ESPN_ODDS, main["event_id"], "GARCIA", "RODRIGUEZ", now)
        card = ufc.build_card(main, lines, now)

        # No spread market for UFC; moneyline + total present
        market_names = [m["market"] for m in card["markets"]]
        self.assertEqual(market_names, ["moneyline", "total"])
        self.assertIsNone(card["proj"]["margin_home"])
        self.assertIsNone(card["proj"]["home_score"])
        self.assertGreater(card["proj"]["home_win_prob"], 0.1)
        self.assertLess(card["proj"]["home_win_prob"], 0.9)
        self.assertEqual(card["total_probability_order"], "over_under")

        # Must pass publication_qc cleanly
        dash = {"meta": {"date": "2026-12-26", "sports": ["ufc"], "total_probability_order": "under_over"}, "slate": [card]}
        validated = publication_qc.validate(dash)
        self.assertEqual(validated["meta"]["publication_qc"]["status"], "passed")

    def test_forecast_tracker_grades_ufc_win_and_rounds_without_margin(self):
        pre_now = datetime(2027, 1, 16, 18, 0, tzinfo=timezone.utc)
        post_now = datetime(2027, 1, 17, 6, 0, tzinfo=timezone.utc)
        bouts = ufc.parse_espn_scoreboard(SAMPLE_SCOREBOARD)
        main = bouts[1]
        main["away"]["abbr"] = "GARCIA"
        main["home"]["abbr"] = "RODRIGUEZ"
        lines = ufc.parse_espn_comp_odds(SAMPLE_ESPN_ODDS, main["event_id"], "GARCIA", "RODRIGUEZ", pre_now)
        card = ufc.build_card(main, lines, pre_now)

        dash = {"meta": {"date": "2027-01-16", "sports": ["ufc"]}, "slate": [card], "recent": []}
        ledger = {"version": 1, "games": {}}
        dash, ledger = forecast_tracker.update(dash, ledger, pre_now)
        self.assertEqual(dash["forecast_tracker"]["recorded_games"], 1)
        self.assertIn("win", ledger["games"]["ufc:401932014"]["metrics"])
        self.assertIn("total", ledger["games"]["ufc:401932014"]["metrics"])
        self.assertNotIn("margin", ledger["games"]["ufc:401932014"]["metrics"])

        # Settle fight: Rodriguez wins in Round 2 at 3:00 (1.60 rounds -> Under 2.5)
        card["status"] = "STATUS_FINAL"
        card["result"] = {"home_score": 1, "away_score": 0, "winner_side": "home", "round": 2, "clock": "3:00", "total_rounds": 1.6, "method": "Final"}
        dash, ledger = forecast_tracker.update(dash, ledger, post_now)
        ufc_stats = dash["forecast_tracker"]["sports"]["ufc"]
        self.assertEqual(ufc_stats["win"]["n"], 1)
        self.assertEqual(ufc_stats["total"]["n"], 1)
        self.assertNotIn("margin", ufc_stats)

    def test_build_fighter_pages(self):
        now = datetime(2026, 12, 26, 18, 0, tzinfo=timezone.utc)
        bouts = ufc.parse_espn_scoreboard(SAMPLE_SCOREBOARD)
        bouts[1]["away"]["abbr"] = "GARCIA"
        bouts[1]["home"]["abbr"] = "RODRIGUEZ"
        card = ufc.build_card(bouts[1], [], now)
        summary, page = ufc.build_fighter_pages([card], now)
        self.assertEqual(len(summary), 2)
        self.assertIn("GARCIA", page["teams"])
        self.assertIn("RODRIGUEZ", page["teams"])
        self.assertEqual(page["teams"]["GARCIA"]["record"], "19-5-0")


if __name__ == "__main__":
    unittest.main()
