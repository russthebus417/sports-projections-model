"""python -m tests.test_daily_email"""
import unittest
from datetime import datetime, timezone
import daily_email as E

NOW = datetime(2026, 12, 31, 16, 15, tzinfo=timezone.utc)
def top(**k): return {"team": "MIN", "player": "A <b>", "line": 6.5, "stat": "pts", "side": "under", "price": -110, "book": "X", "sport": "nba", "start": "2026-12-31T21:00:00+00:00", "away": "DEN", "home": "MIN", "rank": 1, **k}
def bet(**k): return {"sport": "nba", "matchup": "LAL @ NO", "start_utc": "2027-01-01T01:00:00+00:00", "market": "spread", "side": "NO", "line": 11.5, "price": 120, "book": "Y", "ev": .02, "status": "open", **k}
def game(i, p=.5, a="20-5", h="20-5", **k): return {"sport": "nba", "event_id": i, "away": {"abbr": "A", "name": "Away " + i, "record": a}, "home": {"abbr": "H", "name": "Home " + i, "record": h}, "start_utc": "2027-01-01T01:00:00+00:00", "proj": {"home_win_prob": p}, "result": None, **k}

class Test(unittest.TestCase):
    def test_only_todays_open_visible_picks(self):
        five = {"day": "2026-12-31", "today": [top(), top(start="2026-12-31T15:00:00+00:00")]}; led = {"bets": [bet(), bet(held=True), bet(flagged_at="2026-12-31T19:00:00+00:00"), bet(status="W"), bet(start_utc="2027-01-01T20:00:00+00:00"), bet(market="moneyline", line=None, ev=.05), bet(market="total", side="over", line=220, ev=.01)]}
        self.assertEqual([x["pick"] for x in E.picks(five, led, NOW)], ["A <b> under 6.5 points", "NO to win", "NO +11.5", "Over 220"]); self.assertEqual(len(E.picks({**five, "day": "2026-12-30"}, led, NOW)), 3); self.assertEqual(len(E.picks(five, {"bets": [bet()] * 20}, NOW)), E.PICKS)
    def test_best_games_are_good_and_close(self):
        g = [game("lopsided", .9), game("bad", .5, "5-20", "5-20"), game("best"), game("over", result={"home_score": 1}), game("tomorrow", start_utc="2027-01-02T01:00:00+00:00"), game("new", a="1-0"), game("cbb", sport="ncaab"), game("overtime", h="20-5-4")]
        self.assertEqual([x["home"] for x in E.best_games(g, NOW)], ["Home best", "Home overtime", "Home bad", "Home lopsided"])
    def test_losses_are_shown_and_units_add_up(self):
        y = "2026-12-31T01:00:00+00:00"; r = E.results({"recent": [top(status="L", start=y), top(status="W", start=y, price=-200)]}, {"bets": [bet(status="L", start_utc=y), bet(status="W", start_utc=y, held=True), bet(status="P", start_utc=y)]}, NOW)
        self.assertEqual([(x["name"], x["w"], x["l"], x["p"], x["units"]) for x in r], [("Top 5 props", 1, 1, 0, -.5), ("Better prices", 0, 1, 1, -1)])
    def test_both_versions_are_safe_and_complete(self):
        r = E.report({"day": "2026-12-31", "today": [top()]}, {}, [], [{"username": "<i>me", "wins": 8, "losses": 2, "pushes": 0, "net_units": "4.10"}], NOW); h, t = E.as_html(r), E.as_text(r)
        self.assertNotIn("<i>me", h); self.assertIn("&lt;i&gt;me", h)
        for x in ("{{unsubscribe}}", "{{address}}", "21+", "1-800-MY-RESET", "+4.10 units", "Nothing was graded yesterday."): self.assertIn(x, h); self.assertIn(x, t)
        self.assertEqual(E.subject(r), "Thursday, December 31: 1 pick"); self.assertIn("Nothing has met our rules", E.as_text(E.report({}, {}, [], None, NOW)))

if __name__ == "__main__": unittest.main()
