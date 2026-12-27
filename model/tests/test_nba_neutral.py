"""Neutral-site NBA games list both teams with "@". The live ratings must still count them."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pandas as pd

from backtest import historical_data as H


class NeutralTest(unittest.TestCase):
    def test_neutral_games_are_counted_once(self):
        row = lambda gid, team, m, pts: dict(game_id=gid, game_date="2026-11-07", season_type="regular-season", team_abbreviation=team, matchup=m, pts=pts, fga=88, oreb=10, tov=13, fta=20)
        t = pd.DataFrame([row(1, "DEN", "DEN @ IND", 114), row(1, "IND", "IND @ DEN", 102), row(2, "BOS", "BOS vs. ATL", 100), row(2, "ATL", "ATL @ BOS", 90)])
        with tempfile.TemporaryDirectory() as d:
            t.to_csv(Path(d) / "nba_team_game_logs_2027.csv", index=False)
            with mock.patch.object(H, "HIST_CACHE_DIR", Path(d)), mock.patch.object(H, "_download_cached"):
                self.assertEqual(len(H.load_nba_historical((2027,))), 1)
                got = H.load_nba_historical((2027,), neutral=True)
        self.assertEqual([(r.abbr_home, r.pts_home, r.abbr_away, r.pts_away, bool(r.neutral)) for r in got.itertuples()], [("DEN", 114, "IND", 102, True), ("BOS", 100, "ATL", 90, False)])


if __name__ == "__main__":
    unittest.main()
