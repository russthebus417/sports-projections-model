"""Offline tests for player props: parsing, fair lines, projections and failure handling."""
import contextlib
import io
import unittest
from datetime import datetime, timedelta, timezone

import pandas as pd

import props
from models import nba_props as P

NOW = datetime(2026, 12, 25, 18, tzinfo=timezone.utc)
START = NOW + timedelta(hours=3)
DASH = {"slate": [{"sport": "nba", "event_id": "9", "start_utc": START.isoformat(), "away": {"abbr": "GS"}, "home": {"abbr": "SA"}},
                  {"sport": "nba", "event_id": "8", "start_utc": (NOW - timedelta(hours=1)).isoformat(), "away": {"abbr": "NY"}, "home": {"abbr": "BOS"}}]}


def feed(stat="pts", quotes=((68, 25.5, -110, -110), (69, 25.5, 100, -125), (75, 26.5, -105, -115)), **k):
    t = "core_bet_type_" + props.TYPES["nba"][stat]
    side = lambda b, ln, s, o: {"event_id": 1, "player_id": 7, "side": s, "odds": o, "value": ln, "is_live": False, **k}
    return {"games": [{"id": 1, "start_time": START.isoformat(), "status": "scheduled", "away_team": {"id": 10, "abbr": "GSW"}, "home_team": {"id": 20, "abbr": "SAS"}}],
            "players": [{"id": 7, "full_name": "Star Player", "team_id": 10}],
            "markets": {str(b): {"event": {t: [side(b, ln, "over", o), side(b, ln, "under", u)]}} for b, ln, o, u in quotes}}


class Projector:
    def __init__(self, today): pass
    def game(self, away, home, start, names):
        return {"Star Player": {"minutes": 34.0, "sit": 0.5, **{s: {"proj": 24.4, "avg": 26.0} for s in P.STATS}}}


def quiet(*a, **k):
    with contextlib.redirect_stdout(io.StringIO()):
        return props.build(*a, **k)


class PropTests(unittest.TestCase):
    def test_board(self):
        out = quiet(DASH, NOW, lambda sp, s, p: feed(s), Projector)
        self.assertEqual(list(out["games"]), ["nba:9"])      # the started game is left out
        row = out["games"]["nba:9"]["Star Player"]
        m = row["stats"]["pts"]
        self.assertEqual((row["team"], m["line"], m["n"], len(m["books"]), m["proj"], row["sit"]), ("GSW", 25.5, 2, 3, 24.4, 0.5))
        self.assertAlmostEqual(m["p_over"], 0.487, 2)

    def test_live_alternate_and_one_sided_prices_are_ignored(self):
        for k in ({"is_live": True}, {"is_alt_market": True}, {"line_status": "suspended"}, {"side": "over"}):
            self.assertEqual(quiet(DASH, NOW, lambda sp, s, p: feed(s, **k), Projector)["games"], {})

    def test_one_leftover_price_is_hidden(self):
        q = lambda n: {"stats": {"pts": {"books": [0] * n}}}
        rows = {"A": q(5), "B": q(4), "Out": q(1)}
        props.drop_leftovers(rows); self.assertEqual(list(rows), ["A", "B"])
        rows = {"A": q(1), "B": q(1)}
        props.drop_leftovers(rows); self.assertEqual(len(rows), 2)       # early in the day, one book may be all there is

    def test_player_listed_out_keeps_prices_without_a_projection(self):
        class Out(Projector):
            def game(self, *a): return {"Star Player": {"sit": 1.0}}
        row = quiet(DASH, NOW, lambda sp, s, p: feed(s), Out)["games"]["nba:9"]["Star Player"]
        self.assertEqual(row["sit"], 1.0); self.assertNotIn("proj", row["stats"]["pts"])

    def test_failures_stay_contained(self):
        def get(sp, s, p):
            if s == "reb": raise RuntimeError("down")
            return feed(s)
        class Broken:
            def __init__(self, today): raise RuntimeError("no logs")
        out = quiet(DASH, NOW, get, Broken)
        row = out["games"]["nba:9"]["Star Player"]
        self.assertEqual(out["missing"], ["nba reb", "nba projections"])
        self.assertIn("pts", row["stats"]); self.assertNotIn("reb", row["stats"]); self.assertNotIn("minutes", row)

    def test_prob_over_matches_simulation_basics(self):
        self.assertGreater(P.prob_over(28, 0.14, 24.5), 0.5)
        self.assertLess(P.prob_over(20, 0.14, 24.5), 0.4)
        self.assertAlmostEqual(P.prob_over(5, 1e-4, 4.5), 0.5595, 2)     # close to a Poisson

    def test_projection_uses_role_and_absences(self):
        rows = []
        for n in range(12):
            for team, base in (("GSW", 100), ("SAS", 200)):
                for i in range(9):
                    pts = 30 if i == 0 else 12
                    rows.append({"season": 2027, "game_date": f"2026-11-{n + 1:02d}", "game_id": n, "team_abbreviation": team, "player_id": base + i, "player_name": f"P{base + i}",
                                 "min": 34 if i < 5 else 17.5, "pts": pts, "reb": 5, "ast": 4, "fg3m": 2, "season_type": "regular-season"})
        st = P.State()
        for season, day, _, box, _ in P.box_scores(pd.DataFrame(rows)):
            st.add_game(season, day, box)
        def pts(pid, miss): return P.mean(P.COEF["pts"], st.project("GSW", "SAS", [pid], miss, True, False)[pid]["x"]["pts"])
        self.assertTrue(22 < pts(100, {}) < 32, pts(100, {}))
        self.assertGreater(pts(101, {100: 1.0}), pts(101, {}) * 1.05)      # more to do when the star sits
        self.assertAlmostEqual(pts(100, {100: 0.5}), pts(100, {}), 1)      # projected as if he plays


if __name__ == "__main__":
    unittest.main()
