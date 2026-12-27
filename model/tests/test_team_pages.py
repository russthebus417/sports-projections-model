"""Offline tests for team pages."""
from __future__ import annotations
import unittest
from datetime import datetime, timezone
from unittest import mock
import pandas as pd
import team_pages as T


class TeamPagesTest(unittest.TestCase):
    def test_games_keep_saved_lines_and_flip_the_spread(self):
        rows = [("2026-12-01", "ATL", "BOS", 100, 110, None, None, None, None), ("2026-12-03", "ATL", "BOS", 99, 90, None, None, None, None)]
        saved = {"BOS": {"games": [["2026-12-01", "ATL", 1, 110, 100, -6.0, 220.5, -240]]}, "ATL": {"games": [["2026-12-01", "BOS", 0, 100, 110, 6.0, 220.5, 200]]}}
        asked = []
        def lines(sport, days): asked.extend(days); return {("2026-12-03", "ATL", "BOS"): (-4.5, 218.0, 160.0, -190.0)}
        g = T.games("nba", rows, saved, "2026-12-05", lines)
        self.assertEqual(asked, ["2026-12-03"])
        self.assertEqual(g["BOS"], [["2026-12-01", "ATL", 1, 110, 100, -6.0, 220.5, -240], ["2026-12-03", "ATL", 1, 90, 99, -4.5, 218.0, -190]])
        self.assertEqual(g["ATL"][1], ["2026-12-03", "BOS", 0, 99, 90, 4.5, 218.0, 160])

    def test_today_is_not_looked_up_and_doubleheaders_get_no_line(self):
        asked = []
        T.games("mlb", [("2026-06-05", "NYY", "BOS", 1, 2, None, None, None, None)], {}, "2026-06-05", lambda s, d: asked.extend(d) or {})
        self.assertEqual(asked, [])
        two = [("2026-06-01", "NYY", "BOS", 1, 2, None, None, None, None), ("2026-06-01", "NYY", "BOS", 4, 3, None, None, None, None)]
        g = T.games("mlb", two, {}, "2026-06-05", lambda s, d: {("2026-06-01", "NYY", "BOS"): (-1.5, 9.0, 120.0, -130.0)})
        self.assertEqual([x[5:] for x in g["BOS"]], [[None, None, None]] * 2)

    def test_neutral_site_and_same_score_doubleheader(self):
        log = lambda gid, team, m, pts: dict(game_id=gid, game_date="2026-11-07", season_type="regular-season", team_abbreviation=team, matchup=m, pts=pts)
        t = pd.DataFrame([log(1, "DEN", "DEN @ IND", 114), log(1, "IND", "IND @ DEN", 102), log(2, "BOS", "BOS vs. ATL", 100), log(2, "ATL", "ATL @ BOS", 90)])
        with mock.patch.object(T.advanced, "nba_season_logs", return_value=(t, None)): rows = T.results("nba", 2027)
        self.assertEqual(len(rows), 2)
        board = [("2026-11-07", "IND", "DEN", 102, 114, -4.0, 230.0, None, None)]
        rows = T.merge(board, rows); self.assertEqual(len(rows), 2)
        g = T.games("nba", rows, {}, "2026-11-09", lambda s, d: {("2026-11-07", "IND", "DEN"): (-4.5, 231.0, 160.0, -190.0)})
        self.assertEqual(g["DEN"], [["2026-11-07", "IND", 2, 114, 102, -4.5, 231.0, -190]])
        self.assertEqual(g["IND"], [["2026-11-07", "DEN", 2, 102, 114, 4.5, 231.0, 160]])
        again = T.games("nba", rows, {k: {"games": v} for k, v in g.items()}, "2026-11-10", lambda s, d: {})
        self.assertEqual((again["DEN"], again["IND"]), (g["DEN"], g["IND"]))
        two = [("2026-09-23", "TOR", "BAL", 2, 4, None, None, None, None)] * 2
        self.assertEqual(len(T.merge(two[:1], two)), 2)

    def test_players_move_with_trades_and_drop_when_gone(self):
        def row(pid, name, team, day, pts, mins=30): return dict(player_id=pid, name=name, team=team, when=f"2026-12-{day:02d}", pos="", min=mins, pts=pts, reb=1, ast=1, fg3m=0)
        t = pd.DataFrame([row(1, "Traded", "ATL", 1, 10), row(1, "Traded", "ATL", 3, 20), row(1, "Traded", "BOS", 20, 30), row(2, "Bench", "BOS", 18, 2, 5), row(2, "Bench", "BOS", 19, 2, 5), row(2, "Bench", "BOS", 20, 2, 5)])
        old = [dict(row(3, "Gone", "BOS", 1, 9), when=f"2026-10-0{i}") for i in range(1, 5)]
        p = T.players("nba", pd.concat([t, pd.DataFrame(old)]))
        self.assertEqual([x["name"] for x in p["BOS"]], ["Traded"]); self.assertNotIn("ATL", p)
        self.assertEqual(p["BOS"][0]["stats"]["pts"], [20.0, [10, 20, 30]])

    def test_board_fills_in_before_the_logs(self):
        dash = {"recent": [{"sport": "nba", "start_utc": "2026-12-26T01:00:00+00:00", "away": {"abbr": "OKC"}, "home": {"abbr": "MIN"}, "result": {"home_score": 107, "away_score": 114}, "markets": [{"market": "spread", "consensus": {"line": 3.5}}]}]}
        names = ["OKC", "MIN"]
        with mock.patch.object(T, "results", return_value=[("2026-12-25", "OKC", "MIN", 114, 107, None, None, None, None)]), mock.patch.object(T, "player_rows", side_effect=RuntimeError), mock.patch.object(T, "STATS", {}), mock.patch.object(T, "closing", return_value={}):
            with mock.patch.object(T.games, "__defaults__", (lambda s, d: {},)):
                page = T.build("nba", names, dash, {}, {}, datetime(2026, 12, 26, 12, tzinfo=timezone.utc))
        self.assertEqual(len(page["teams"]["MIN"]["games"]), 1)
        with mock.patch.object(T, "results", return_value=[]), mock.patch.object(T, "STATS", {}), mock.patch.object(T.games, "__defaults__", (lambda s, d: {},)):
            page = T.build("nba", names, dash, {}, {}, datetime(2026, 12, 26, 12, tzinfo=timezone.utc))
        self.assertEqual(page["teams"]["MIN"]["games"], [["2026-12-25", "OKC", 1, 107, 114, 3.5, None, None]])

    def test_nhl_full_names(self):
        n = T.nhl_names({"games": {"nhl:1": {"Matthew Tkachuk": {"team": "FLA"}, "Brady Tkachuk": {"team": "FLA"}, "Mark Tkachuk": {"team": "FLA"}}}})
        self.assertEqual(n, {("FLA", "B. Tkachuk"): "Brady Tkachuk"})


if __name__ == "__main__":
    unittest.main()


    def test_player_games_include_dates_opponents_and_scores(self):
        t = pd.DataFrame([
            {"player_id": 1, "name": "Jalen Johnson", "team": "ATL", "when": "2026-12-08", "game_date_iso": "2026-12-08", "pos": "F", "min": 34, "pts": 18, "reb": 9, "ast": 6, "fg3m": 2, "opp": "BOS", "ha": 1, "pf": 112, "pa": 108, "gid": "g1"},
            {"player_id": 1, "name": "Jalen Johnson", "team": "ATL", "when": "2026-12-10", "game_date_iso": "2026-12-10", "pos": "F", "min": 36, "pts": 24, "reb": 10, "ast": 7, "fg3m": 3, "opp": "MIA", "ha": 0, "pf": 99, "pa": 105, "gid": "g2"},
            {"player_id": 1, "name": "Jalen Johnson", "team": "ATL", "when": "2026-12-12", "game_date_iso": "2026-12-12", "pos": "F", "min": 35, "pts": 22, "reb": 8, "ast": 5, "fg3m": 1, "opp": "POR", "ha": 0, "pf": 121, "pa": 114, "gid": "g3"},
        ])
        out = T.players("nba", t)
        pl = out["ATL"][0]
        self.assertEqual(len(pl["games"]), 3)
        self.assertEqual(pl["games"][0], ["2026-12-08", "BOS", 1, "ATL", 112, 108, "g1"])
        self.assertEqual(pl["games"][2], ["2026-12-12", "POR", 0, "ATL", 121, 114, "g3"])
