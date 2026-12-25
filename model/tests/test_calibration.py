"""Offline tests for the total calibration and last-season MLB ratings."""
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from data.types import Game, TeamSide
from models import mlb
from models.base import GameContext
from models.distributions import mlb_game_distribution, nhl_game_distribution, total_shift


def standings(rs, ra, gp):
    return {"records": [{"teamRecords": [{"team": {"id": 1, "name": "A"}, "runsScored": rs, "runsAllowed": ra, "gamesPlayed": gp}]}]}


class CalibrationTests(unittest.TestCase):
    def test_total_moves_to_the_fitted_line_and_margin_stays(self):
        for sport, dist, h, a, line in (("nhl", nhl_game_distribution, 3.0, 2.6, (4.824, .2315)), ("mlb", mlb_game_distribution, 5.2, 4.4, (2.1221, .7422))):
            d = dist(h, a); s = total_shift(sport, d["mean_total"]); e = dist(h + s, a + s)
            self.assertAlmostEqual(e["mean_total"], line[0] + line[1] * d["mean_total"], delta=0.06)
            self.assertAlmostEqual(e["mean_margin"], d["mean_margin"], delta=0.03)
        self.assertEqual(total_shift("nba", 220), 0)

    def engine(self, now, last):
        e = mlb.MLBEngine(season=2027)
        with mock.patch.object(mlb.mlb_api, "standings", side_effect=lambda y: last if y == 2026 else now), mock.patch.object(mlb.http, "get", return_value={"teams": []}):
            return e._load_team_stats()["1"]

    def test_last_season_counts_for_a_third(self):
        r = self.engine(standings(30, 60, 10), standings(972, 648, 162))
        # 10 games plus a third of 162 = 64 games: (30 + 324) / 64 runs, then pulled toward the league average
        self.assertGreater(r["rs_g"], 4.45); self.assertLess(r["ra_g"], 4.6); self.assertEqual(r["games"], 10)
        r = self.engine(standings(0, 0, 0), standings(972, 648, 162))
        self.assertGreater(r["rs_g"], r["ra_g"])

    def test_pitcher_blend_and_missing_last_season(self):
        now, last = {7: {"ip": 10.0, "raw_fip": 6.0, "name": "P"}}, {7: {"ip": 180.0, "raw_fip": 3.0, "name": "P"}, 8: {"ip": 100.0, "raw_fip": 5.0, "name": "Q"}}
        for prior, want in ((last, (60 + 270 + 246) / 160), ({}, (60 + 246) / 70)):
            e = mlb.MLBEngine(season=2027)
            with mock.patch.object(mlb.mlb_api, "pitcher_season_fip", side_effect=lambda y, **k: prior if y == 2026 else now):
                self.assertAlmostEqual(e._pitcher_fip(7)[0], want, places=2)

    def test_mlb_projection_runs(self):
        g = Game(sport="mlb", event_id="1", home=TeamSide("NYY", "NYY", "Y"), away=TeamSide("BOS", "BOS", "B"), start_utc=datetime.now(timezone.utc) + timedelta(hours=3))
        e = mlb.MLBEngine(season=2027); e._team_stats, e._team_splits = {}, {}
        p = e.project_raw(g, GameContext())
        self.assertTrue(7 < p.proj_total < 11); self.assertGreater(p.home_win_prob, .5)


if __name__ == "__main__":
    unittest.main()
