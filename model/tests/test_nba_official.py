from datetime import datetime, timedelta
from types import SimpleNamespace
import unittest

from data import nba_official as feed


STAMP = datetime(2026, 12, 29, 4, 15, tzinfo=feed.ET)
URL = "https://ak-static.cms.nba.com/referee/injury/Injury-Report_2026-12-29_04_15AM.pdf"
REPORT = """                                         Injury Report: 12/29/26 04:15 AM

Game Date    Game Time    Matchup   Team                  Player Name        Current Status   Reason
12/29/2026   07:00 (ET)   CHI@ATL   Chicago Bulls         Test, One          Available        Injury/Illness - Ankle
                                                          Rookie, Two        Out              G League - Two-Way
                                    Atlanta Hawks         Player, Three      Questionable     Injury/Illness - Foot

Page 1 of 2
\f                         Injury Report: 12/29/26 04:15 AM
                                        Player, Four     Out     Injury/Illness - Knee
             08:00 (ET)   BOS@NYK   Boston Celtics       Veteran, Five      Probable
                                    New York Knicks                         NO INJURIES TO REPORT
12/30/2026   07:00 (ET)   CHI@ATL   Chicago Bulls                           NOT YET SUBMITTED
                                    Atlanta Hawks                           NOT YET SUBMITTED
Page 2 of 2
"""


class OfficialReportTests(unittest.TestCase):
    def test_exact_game_and_page_continuation(self):
        data = feed.parse_report(REPORT, STAMP, URL)
        day = STAMP.date()
        self.assertEqual(["Three Player", "Four Player"], [r["player"] for r in data[day,"CHI","ATL","ATL"]])
        self.assertIsNone(data[day + timedelta(days=1),"CHI","ATL","CHI"])
        self.assertEqual([], data[day,"BOS","NYK","NYK"])
        self.assertEqual(STAMP.isoformat(), data[day,"CHI","ATL","CHI"][0]["report_timestamp"])

    def test_official_overrides_stale_espn_but_keeps_other_rows(self):
        game = SimpleNamespace(start_utc=STAMP.replace(hour=19),
            away=SimpleNamespace(abbr="CHI"), home=SimpleNamespace(abbr="ATL"))
        injuries = {"CHI":[{"player":"One Test","status":"Out","player_id":"42","date":"2026-12-01"},
                          {"player":"Unlisted Player","status":"Out"}]}
        coverage = feed.merge_game(game, injuries, feed.parse_report(REPORT, STAMP, URL))
        self.assertEqual({"CHI":"submitted", "ATL":"submitted"}, coverage)
        self.assertEqual(["Available","Out"], [x["status"] for x in injuries["CHI"]])
        self.assertEqual("42", injuries["CHI"][0]["player_id"])
        self.assertNotIn("date", injuries["CHI"][0])
        self.assertEqual("nba_official", injuries["CHI"][0]["source"])
        self.assertEqual(2,len(injuries["ATL"]))

    def test_wrong_game_or_future_report_does_not_override(self):
        game = SimpleNamespace(start_utc=STAMP.replace(hour=3),
            away=SimpleNamespace(abbr="CHI"), home=SimpleNamespace(abbr="ATL"))
        injuries = {"CHI":[{"player":"One Test","status":"Out"}]}
        data = feed.parse_report(REPORT, STAMP, URL)
        self.assertEqual("unavailable",feed.merge_game(game,injuries,data)["CHI"])
        game.start_utc = STAMP.replace(hour=19) + timedelta(days=1)
        self.assertEqual("unavailable",feed.merge_game(game,injuries,data)["CHI"])
        self.assertEqual("Out",injuries["CHI"][0]["status"])

    def test_report_link_freshness_and_pdf_timestamp(self):
        future = URL.replace("04_15AM","05_00AM")
        stale = URL.replace("04_15AM","01_00AM")
        wrong = URL.replace("ak-static.cms.nba.com","example.com")
        self.assertEqual([(STAMP,URL)],feed.report_links(" ".join([URL,future,stale,wrong]),STAMP))
        with self.assertRaises(ValueError):
            feed.parse_report(REPORT,STAMP+timedelta(minutes=15),URL)


if __name__ == "__main__":
    unittest.main()
