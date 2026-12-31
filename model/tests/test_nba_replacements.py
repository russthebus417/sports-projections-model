import unittest
import pandas as pd
from research.nba_replacement_study import report_utc, snapshot, rating_before, replay, prior_stat_rates
import numpy as np
from models.nba_lineup import TeamHistory, expected_minutes
from models.nba_replacements import regulation_minutes, replacement_minutes


class ReplacementTests(unittest.TestCase):
    def history(self):
        regular = {1: 36, 2: 16, 3: 20, 4: 32, 5: 32, 6: 32, 7: 32, 8: 24, 9: 16}
        absent = {**regular, 1: 0, 2: 40, 3: 32}
        # In a real absence, 2 and 3 share the missing role.
        absent.pop(1)
        return TeamHistory(minutes=[regular, absent, regular, absent, regular, absent, regular, regular])

    def test_analog_learns_real_backup(self):
        h = self.history()
        base = expected_minutes(h, {1: 1.})
        mins, evidence = replacement_minutes(h, {1: 1.}, base)
        self.assertGreater(evidence["analog_games"], 1)
        self.assertGreater(mins[2], base[2])
        self.assertEqual(mins[1], 0.)
        self.assertAlmostEqual(sum(mins.values()), sum(base.values()))
        self.assertTrue(all(0 <= m <= 48 for m in mins.values()))

    def test_no_confirmed_absence_or_no_prior_analog(self):
        h = self.history()
        for miss in ({}, {1:.5}, {4:1.}, {1:1., 4:1.}):
            m, e = replacement_minutes(h, miss)
            self.assertEqual(m, expected_minutes(h, miss))
            self.assertEqual(e["weight"], 0.)

    def test_uncertain_player_unchanged(self):
        h = self.history()
        base = expected_minutes(h, {1:1., 9:.5})
        mins, _ = replacement_minutes(h, {1:1., 9:.5}, base)
        self.assertEqual(mins[9], base[9])

    def test_incomplete_and_overtime(self):
        self.assertEqual(regulation_minutes({1: 30}), {})
        ot = {p: 26.5 for p in range(10)}
        self.assertAlmostEqual(sum(regulation_minutes(ot).values()), 240)
        self.assertEqual(regulation_minutes({p: 0. for p in range(10)}), {})

    def test_pregame_cutoff_and_timestamp_convention(self):
        tip = pd.Timestamp("2026-01-02T01:00:00Z")
        rows = pd.DataFrame([
            {"team_id": 1, "person_id": 5, "current_status": "Questionable", "utc": report_utc("2026-01-01 17:00")},
            {"team_id": 1, "person_id": 5, "current_status": "Out", "utc": report_utc("2026-01-01 19:30")},
            {"team_id": 2, "person_id": 6, "current_status": "Available", "utc": report_utc("2026-01-01T22:00:00Z")},
        ])
        self.assertEqual(snapshot(rows, tip, [1,2], 60), {1:{5:.5},2:{6:0.}})
        self.assertIsNone(snapshot(rows,tip,[1,3],60))
        self.assertIsNone(snapshot(rows,tip,[1,2],360))

    def test_strictly_prior_rating(self):
        ratings={1:(np.array(["2026-01-01","2026-01-02"]),np.array([1.,10.]))}
        self.assertEqual(rating_before(ratings,{1,2},"2026-01-02"),{1:1.})

    def test_full_replay_aggregates_and_grades(self):
        h = self.history()
        games, mins, reports, box = [], {}, {}, {}
        for i, g in enumerate(h.minutes + [h.minutes[1]]):
            d = (pd.Timestamp("2026-01-01") + pd.Timedelta(days=i)).isoformat()[:10]
            games.append(dict(game_id=i, game_date=d, abbr_home="LAL", abbr_away="BOS",
                              team_id_home=1, team_id_away=2, pts_home=110, pts_away=105,
                              pace=100, start_time_verified=True, scheduled_start_utc=d+"T23:00:00Z"))
            mins[i,"LAL"] = g
            mins[i,"BOS"] = {p+100:m for p,m in h.minutes[0].items()}
            for t in ("LAL","BOS"):
                box[i,t] = {p:np.array([m*.5,m*.2,m*.1]) for p,m in mins[i,t].items() if m>0}
            reports[i] = pd.DataFrame([
                dict(team_id=1,person_id=1,current_status="Out",utc=pd.Timestamp(d+"T14:00:00Z")),
                dict(team_id=2,person_id=101,current_status="Available",utc=pd.Timestamp(d+"T14:00:00Z")),
            ])
        ratings={p:(np.array(["2025-12-01"]),np.array([1.])) for p in list(range(1,10))+list(range(101,110))}
        result = replay((2026,pd.DataFrame(games),mins,reports,ratings,box),60)
        self.assertEqual(result["counts"]["pregame_reports_both_teams"],5)
        self.assertGreater(result["team_changed"]["n"],0)
        self.assertIn("delta",result["team_changed"]["minute_reallocation_mae"])
        self.assertGreater(result["margin_changed"]["n"],0)
        self.assertGreater(result["player_stats_changed"]["n"],0)

    def test_player_rates_exclude_today_and_future(self):
        history=[(0,30,np.array([15,6,3.])),(1,30,np.array([15,6,3.])),
                 (2,30,np.array([15,6,3.])),(3,30,np.array([100,100,100.])),
                 (4,30,np.array([100,100,100.]))]
        np.testing.assert_allclose(prior_stat_rates(history,3),[.5,.2,.1])
        self.assertIsNone(prior_stat_rates(history,1))

    def test_inactive_player_not_revived(self):
        h = self.history()
        base = expected_minutes(h, {1:1.})
        base[99] = 0.
        mins, _ = replacement_minutes(h, {1:1.}, base)
        self.assertEqual(mins[99], 0.)


if __name__ == "__main__":
    unittest.main()
