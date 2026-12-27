"""Offline unit tests for model/soccer.py, 3-way publication QC, and forecast tracking."""
from __future__ import annotations

from datetime import datetime, timezone
import unittest

import forecast_tracker
import publication_qc
import soccer


def _sample_standings() -> dict:
    return {
        "children": [
            {
                "name": "Premier League",
                "standings": {
                    "entries": [
                        {
                            "team": {
                                "id": "359",
                                "abbreviation": "ARS",
                                "displayName": "Arsenal",
                                "shortDisplayName": "Arsenal",
                                "logos": [{"href": "https://a.espncdn.com/i/teamlogos/soccer/500/359.png"}],
                            },
                            "stats": [
                                {"name": "gamesPlayed", "value": 18},
                                {"name": "wins", "value": 13},
                                {"name": "ties", "value": 3},
                                {"name": "losses", "value": 2},
                                {"name": "pointsFor", "value": 38},
                                {"name": "pointsAgainst", "value": 14},
                                {"name": "pointDifferential", "value": 24},
                                {"name": "points", "value": 42},
                                {"name": "rank", "value": 1},
                            ],
                        },
                        {
                            "team": {
                                "id": "360",
                                "abbreviation": "MUN",
                                "displayName": "Manchester United",
                                "shortDisplayName": "Man Utd",
                                "logos": [{"href": "https://a.espncdn.com/i/teamlogos/soccer/500/360.png"}],
                            },
                            "stats": [
                                {"name": "gamesPlayed", "value": 18},
                                {"name": "wins", "value": 8},
                                {"name": "ties", "value": 4},
                                {"name": "losses", "value": 6},
                                {"name": "pointsFor", "value": 24},
                                {"name": "pointsAgainst", "value": 22},
                                {"name": "pointDifferential", "value": 2},
                                {"name": "points", "value": 28},
                                {"name": "rank", "value": 7},
                            ],
                        },
                    ]
                },
            }
        ]
    }


def _sample_quotes(now: datetime) -> list[dict]:
    return [
        {
            "book": "draftkings",
            "captured_at": now.isoformat(timespec="seconds"),
            "moneyline": {"away": 320.0, "draw": 265.0, "home": -125.0},
            "total": {"line": 2.5, "over": -115.0, "under": -105.0},
            "spread": {"line": -0.5, "home": -120.0, "away": 100.0},
        },
        {
            "book": "fanduel",
            "captured_at": now.isoformat(timespec="seconds"),
            "moneyline": {"away": 330.0, "draw": 260.0, "home": -130.0},
            "total": {"line": 2.5, "over": -112.0, "under": -108.0},
            "spread": {"line": -0.5, "home": -122.0, "away": 102.0},
        },
    ]


class TestSoccerModel(unittest.TestCase):
    def test_standings_and_projection_probabilities(self):
        lg = soccer.LEAGUE_BY_SLUG["eng.1"]
        clubs = soccer.parse_standings(_sample_standings(), lg)
        self.assertEqual(len(clubs), 2)
        ars = clubs["359"]
        mun = clubs["360"]
        self.assertEqual(ars["record"], "13-3-2")
        self.assertEqual(ars["points"], 42)

        proj = soccer.project_match(mun, ars, lg)
        self.assertAlmostEqual(
            proj["away_win_prob"] + proj["draw_prob"] + proj["home_win_prob"], 1.0, places=4
        )
        self.assertGreater(proj["home_win_prob"], proj["away_win_prob"])
        self.assertGreater(proj["draw_prob"], 0.10)
        self.assertAlmostEqual(proj["home_score"] + proj["away_score"], proj["total"], places=2)
        self.assertAlmostEqual(proj["home_score"] - proj["away_score"], proj["margin_home"], places=2)

    def test_card_passes_publication_qc_and_3way_devig(self):
        now = datetime(2026, 12, 26, 14, 0, tzinfo=timezone.utc)
        lg = soccer.LEAGUE_BY_SLUG["eng.1"]
        clubs = soccer.parse_standings(_sample_standings(), lg)
        match = {
            "event_id": "999001",
            "league": "eng.1",
            "league_code": "EPL",
            "league_name": "Premier League",
            "start": datetime(2026, 12, 26, 17, 30, tzinfo=timezone.utc),
            "state": "pre",
            "completed": False,
            "status": "12:30 PM ET",
            "away": clubs["360"],
            "home": clubs["359"],
            "result": None,
            "venue": "Emirates Stadium",
            "broadcast": "NBC",
            "espn_odds": [],
        }
        card = soccer.build_card(match, _sample_quotes(now), now)
        self.assertEqual(card["sport"], "soccer")
        self.assertEqual(card["soccer"]["league_code"], "EPL")
        ml = next(m for m in card["markets"] if m["market"] == "moneyline")
        self.assertTrue(ml["three_way"])
        self.assertAlmostEqual(
            ml["consensus"]["fair_prob_a"] + ml["consensus"]["fair_prob_draw"] + ml["consensus"]["fair_prob_b"],
            1.0,
            places=3,
        )
        dash = {"meta": {"date": "2026-12-26", "sports": ["soccer"]}, "slate": [card], "recent": [], "upcoming": []}
        validated = publication_qc.validate(dash)
        self.assertEqual(validated["meta"]["publication_qc"]["status"], "passed")

    def test_forecast_tracker_grades_soccer_draw_cleanly(self):
        pre = datetime(2026, 12, 26, 14, 0, tzinfo=timezone.utc)
        post = datetime(2026, 12, 26, 20, 0, tzinfo=timezone.utc)
        lg = soccer.LEAGUE_BY_SLUG["eng.1"]
        clubs = soccer.parse_standings(_sample_standings(), lg)
        match = {
            "event_id": "999002",
            "league": "eng.1",
            "league_code": "EPL",
            "league_name": "Premier League",
            "start": datetime(2026, 12, 26, 17, 30, tzinfo=timezone.utc),
            "state": "pre",
            "completed": False,
            "status": "12:30 PM ET",
            "away": clubs["360"],
            "home": clubs["359"],
            "result": None,
            "venue": "Emirates Stadium",
            "broadcast": "NBC",
            "espn_odds": [],
        }
        card = soccer.build_card(match, _sample_quotes(pre), pre)
        dash = {"meta": {"date": "2026-12-26"}, "slate": [card], "recent": []}
        ledger = {"version": 1, "games": {}}
        dash, ledger = forecast_tracker.update(dash, ledger, pre)
        self.assertIn("soccer:999002", ledger["games"])

        # Settle as 1-1 draw: home_win actual = 0.0, total = 2, margin = 0
        settled = dict(card)
        settled["status"] = "Final"
        settled["result"] = {"home_score": 1, "away_score": 1, "winner_side": "draw"}
        dash2 = {"meta": {"date": "2026-12-26"}, "slate": [], "recent": [settled]}
        dash2, ledger = forecast_tracker.update(dash2, ledger, post)
        sc_stats = dash2["forecast_tracker"]["sports"]["soccer"]
        self.assertEqual(sc_stats["win"]["n"], 1)
        self.assertEqual(sc_stats["total"]["n"], 1)
        self.assertEqual(sc_stats["margin"]["n"], 1)

    def test_club_pages_and_action_network_parsing(self):
        now = datetime(2026, 12, 26, 14, 0, tzinfo=timezone.utc)
        lg = soccer.LEAGUE_BY_SLUG["eng.1"]
        clubs = soccer.parse_standings(_sample_standings(), lg)
        summary, pages = soccer.build_club_pages([], {"eng.1": clubs}, now)
        self.assertEqual(len(summary), 2)
        self.assertIn("ARS", pages["teams"])
        self.assertEqual(pages["teams"]["ARS"]["league_code"], "EPL")

        an_game = {
            "id": 302544,
            "start_time": "2026-12-26T12:30:00Z",
            "home_team_id": 1,
            "away_team_id": 2,
            "teams": [
                {"id": 1, "full_name": "Arsenal", "display_name": "Arsenal"},
                {"id": 2, "full_name": "Manchester United", "display_name": "Man Utd"},
            ],
            "markets": {
                "68": {
                    "event": {
                        "moneyline": [
                            {"side": "home", "odds": -125, "is_live": False},
                            {"side": "draw", "odds": 265, "is_live": False},
                            {"side": "away", "odds": 320, "is_live": False},
                        ],
                        "total": [
                            {"side": "over", "value": 2.5, "odds": -115, "is_live": False, "is_alt_market": False},
                            {"side": "under", "value": 2.5, "odds": -105, "is_live": False, "is_alt_market": False},
                        ],
                        "spread": [
                            {"side": "home", "value": -0.5, "odds": -120, "is_live": False, "is_alt_market": False},
                            {"side": "away", "value": 0.5, "odds": 100, "is_live": False, "is_alt_market": False},
                        ],
                    }
                }
            },
        }
        qs = soccer.parse_action_game_odds(an_game, now)
        self.assertEqual(len(qs), 1)
        self.assertEqual(qs[0]["book"], "draftkings")
        self.assertEqual(qs[0]["moneyline"]["draw"], 265.0)
        self.assertEqual(qs[0]["total"]["line"], 2.5)
        self.assertEqual(qs[0]["spread"]["line"], -0.5)



    def test_quote_staleness_not_hardcoded(self):
        from datetime import datetime, timezone
        now = datetime(2026, 12, 27, 15, 0, tzinfo=timezone.utc)
        proj = soccer.project_match(
            {"name": "Away FC", "short_name": "Away", "abbr": "AWY", "gp": 10, "gf": 15, "ga": 12, "points": 16},
            {"name": "Home FC", "short_name": "Home", "abbr": "HOM", "gp": 10, "gf": 18, "ga": 10, "points": 20},
            soccer.LEAGUES[0],
        )
        quotes = [
            {"book": "draftkings", "captured_at": "2026-12-27T14:45:00+00:00", "total": {"line": 2.5, "over": -110, "under": -110}},
            {"book": "betrivers", "captured_at": "2026-12-27T10:00:00+00:00", "total": {"line": 2.5, "over": -105, "under": -115}},
        ]
        mkts = soccer.build_markets(quotes, "AWY", "HOM", proj, now=now)
        tot = [m for m in mkts if m["market"] == "total"][0]
        by_book = {q["book"]: q for q in tot["books"]}
        self.assertFalse(by_book["DraftKings"]["stale"])
        self.assertTrue(by_book["BetRivers"]["stale"])
        self.assertGreater(by_book["BetRivers"]["quote_age_min"], 90.0)


if __name__ == "__main__":
    unittest.main()
