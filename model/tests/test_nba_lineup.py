"""Offline tests for the NBA lineup model."""
import unittest
import sqlite3
from datetime import datetime, timedelta, timezone
from unittest import mock

import pandas as pd

from data.types import Game, TeamSide
from models import nba, nba_lineup as L
from models.base import GameContext, Projection
from models.pipeline import canonical_ensemble_blend

STAR, ROLE = 1, list(range(2, 11))


def logs(games=10, star_until=99, neutral=False):
    """LAL (star + role players) beats BOS by 6 at home, every other day."""
    t, p = [], []
    for g in range(games):
        d = (datetime(2026, 11, 1) + timedelta(days=2 * g)).strftime("%Y-%m-%d")
        for team, pts, base in (("LAL", 116, 0), ("BOS", 110, 100)):
            t.append(dict(game_id=g, game_date=d, season_type="regular-season", team_abbreviation=team, pts=pts, fga=88, oreb=10, tov=13, fta=20,
                          matchup="LAL vs. BOS" if team == "LAL" and not neutral else f"{team} @ X"))
            here = [STAR] * (g < star_until) + ROLE
            for q in here:
                p.append(dict(game_id=g, game_date=d, team_abbreviation=team, player_id=base + q, player_name=f"Player{base + q} Name Jr.", min=36 if q == STAR else (240 - 36 * (g < star_until)) / 9))
    return pd.DataFrame(t), pd.DataFrame(p)


RATING = {STAR: 7.0, 101: 7.0, **{r: 0.0 for r in ROLE}, **{100 + r: 0.0 for r in ROLE}}


class LineupTests(unittest.TestCase):
    def view(self, miss=None, **k):
        return L.team_view(L.build_history(*logs(**k), "2027-03-01")[0]["LAL"], RATING, miss or {})

    def test_full_lineup_equals_usual(self):
        v = self.view()
        self.assertAlmostEqual(sum(v["minutes"].values()), 240, delta=1); self.assertAlmostEqual(v["lineup"], v["usual"], places=1)

    def test_star_out_hurts_and_questionable_is_between(self):
        full, half, out = (self.view({STAR: m}) for m in (0.0, 0.5, 1.0))
        self.assertGreater(full["lineup"], half["lineup"]); self.assertGreater(half["lineup"], out["lineup"])
        self.assertAlmostEqual(sum(out["minutes"].values()), 240, delta=1)      # teammates absorb the minutes
        self.assertAlmostEqual(out["effect"][STAR], full["effect"].get(STAR, out["effect"][STAR]), places=1)
        self.assertTrue(4 < out["effect"][STAR] < 6.5)

    def test_long_absence_is_already_in_the_results(self):
        v = self.view({STAR: 1.0}, games=40, star_until=2)
        self.assertLess(v["usual"] - v["lineup"], 0.6)
        back = self.view({STAR: 0.1}, games=40, star_until=30)     # listed as probable after missing ten games
        self.assertGreater(back["lineup"], back["usual"])
        gone = self.view({}, games=40, star_until=10)              # not listed and not playing: no longer with the team
        self.assertNotIn(True, [m > 0 for p, m in gone["minutes"].items() if p == STAR])

    def test_only_earlier_games_count_and_neutral_sites(self):
        self.assertEqual(len(L.build_history(*logs(), "2026-11-05")[0]["LAL"].net), 2)
        home, neutral = (L.build_history(*logs(neutral=n), "2027-01-01")[0]["LAL"].net[0] for n in (False, True))
        self.assertAlmostEqual(neutral - home, 2.0)

    def test_margin_signs(self):
        v, rest, tired = self.view(), dict(b2b=False, three_in_4=False, rest_days=2), dict(b2b=True, three_in_4=False, rest_days=0)
        self.assertAlmostEqual(L.margin(v, v, rest, rest), 2.08, places=2); self.assertEqual(L.margin(v, v, rest, rest, True), 0)
        self.assertLess(L.margin(v, v, tired, rest), L.margin(v, v, rest, rest))

    def test_altitude_version_preserves_old_registry(self):
        from storage import db
        con=sqlite3.connect(":memory:")
        con.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT, description TEXT)")
        db.migrate_schema_v3(con)
        con.execute("INSERT INTO model_registry (sport,model_version,role,registered_at) VALUES ('nba','nba_netrtg_v2+elo_v22','champion','2026-12-01')")
        db.migrate_schema_v3(con)
        roles=dict(con.execute("SELECT model_version,role FROM model_registry WHERE sport='nba'").fetchall())
        self.assertEqual(roles["nba_netrtg_v2+elo_v22"],"retired")
        self.assertEqual(roles["nba_netrtg_v2_altitude+elo_v22"],"champion")

    def test_altitude_applied_once(self):
        v = self.view()
        rest = dict(b2b=False, three_in_4=False, rest_days=2)
        b = L.margin(v, v, rest, rest)
        self.assertAlmostEqual(L.margin(v, v, rest, rest, home_abbr="DEN") - b, .8)
        self.assertAlmostEqual(L.margin(v, v, rest, rest, home_abbr="UTA") - b, .5)
        self.assertEqual(L.margin(v, v, rest, rest, True, home_abbr="DEN"), 0)
        self.assertEqual(L.margin(v, v, rest, rest, home_abbr="LAL"), b)

    def project(self, inj, data=None):
        e = nba.NBAEngine(season="2026-27"); e._recent_games = {}
        e._ratings = {"teams": {t: dict(ortg=114, drtg=112, net=2, pace=99, games=20) for t in ("LAL", "BOS")}, "lg_ortg": 114.0, "lg_pace": 99.0}
        e._player_index = {"loaded": True, "sdv_loaded": True, "by_team_name": {}, "by_name": {}}
        imp = pd.DataFrame([dict(player_id=p, as_of="2026-11-01", current_impact=v) for p, v in RATING.items()])
        g = Game(sport="nba", event_id="1", home=TeamSide("LAL", "LAL", "L"), away=TeamSide("BOS", "BOS", "B"), start_utc=datetime(2026, 11, 25, 1, tzinfo=timezone.utc))
        src = mock.Mock(side_effect=OSError("down")) if data is None else mock.Mock(return_value=data)
        with mock.patch.object(nba.advanced, "nba_season_logs", src), mock.patch.object(nba.advanced, "nba_current_impact", return_value=imp):
            return e.project_raw(g, GameContext(injuries={"LAL": inj}))

    def test_engine_uses_lineups_and_explains(self):
        ok, hurt = self.project([], logs()), self.project([{"player": "Player1 Name", "status": "Out"}], logs())
        self.assertEqual(ok.adjustments["method"], "lineup"); self.assertGreater(ok.proj_margin_home - hurt.proj_margin_home, 4)
        self.assertAlmostEqual(hurt.proj_home_score - hurt.proj_away_score, hurt.proj_margin_home, delta=.02)
        self.assertTrue(hurt.notes[0].startswith("OUT: LAL Player1 Name (-")); self.assertEqual(hurt.adjustments["home_injury_details"][0]["miss_prob"], 1.0)

    def test_engine_falls_back_and_flags_it(self):
        p = self.project([])
        self.assertNotEqual(p.adjustments["method"], "lineup"); self.assertIsNotNone(p.proj_margin_home)
        self.assertIn("nba_lineup_unavailable", str(p.data_quality)); self.assertTrue(p.data_quality["degraded"])

    def test_blend_gives_elo_a_small_say(self):
        for method, want in (("lineup", 9.0), ("x", 5.0)):
            p = Projection("nba", "1", "m", proj_margin_home=10.0, proj_total=220.0, home_win_prob=.75, proj_home_score=115, proj_away_score=105, adjustments={"method": method})
            from models.distributions import game_pmfs
            pm = game_pmfs("nba", 0, 220)
            w = {k: {"weights": [.5, .5], "mode": "logit", "temperature": 1.0} for k in ("ml", "spread", "total")}
            canonical_ensemble_blend("nba", p, dict(home_win_prob=.5, proj_margin=0.0, proj_total=220.0, margin_pmf=pm["margin_pmf"], total_pmf=pm["total_pmf"]), w)
            self.assertAlmostEqual(p.proj_margin_home, want)


if __name__ == "__main__":
    unittest.main()
