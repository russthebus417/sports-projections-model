"""College basketball: the fuller rating, players who sat out, and early totals that are recorded but never plays."""
import unittest
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

import college as C
import price_watch as P
from models import college_hoops as K


def season(n_teams=24, days=30, seed=1):
    rng = np.random.default_rng(seed); teams = [str(i) for i in range(1, n_teams + 1)]; good = dict(zip(teams, np.linspace(12, -12, n_teams))); rows, box = [], []
    for d in range(days):
        day = pd.Timestamp("2026-11-05T23:00Z") + pd.Timedelta(days=2 * d); p = rng.permutation(teams)
        for i in range(0, n_teams, 2):
            h, a = p[i], p[i + 1]; m = good[h] - good[a] + 3.4 + rng.normal(0, 8); t = 148 + rng.normal(0, 10); gid = str(len(rows))
            rows.append(dict(gid=gid, season=2027, start=day, day=day.strftime("%Y-%m-%d"), h=h, a=a, hs=round((t + m) / 2), as_=round((t - m) / 2), neutral=False))
            box += [dict(gid=gid, t=x, fga=60., m3=float(rng.integers(3, 12)), a3=22., mf=14., af=20., orb=10., tov=12.) for x in (h, a)]
    return pd.DataFrame(rows), pd.DataFrame(box), good


class HoopsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.g, cls.box, cls.good = season(); cls.full = K.enrich(cls.g, cls.box); cls.r = K.HoopsRating(cls.full, "2027-01-20")

    def test_finds_the_better_team(self):
        r = self.r; pm, pt = r.predict("1", "24"); self.assertGreater(pm, 15); self.assertTrue(130 < pt < 170)
        true = [self.good[h] - self.good[a] for h in self.good for a in self.good if h != a]; ours = [r.predict(h, a, True)[0] for h in self.good for a in self.good if h != a]
        self.assertGreater(np.corrcoef(true, ours)[0, 1], .95)

    def test_luck_only_moves_part_of_the_score_and_needs_a_box(self):
        self.assertLess((self.full["xh"] - self.full["hs"]).abs().max(), 6); self.assertAlmostEqual(self.full["pos"].median(), 60 - 10 + 12 + 8.8)
        bare = K.enrich(self.g, None); self.assertTrue((bare["xh"] == bare["hs"]).all()); K.HoopsRating(bare, "2027-01-20").predict("1", "2")

    def test_pieces_and_no_rest(self):
        day = self.g["day"].max(); after = (pd.Timestamp(day) + pd.Timedelta(days=1)).strftime("%Y-%m-%d"); r = K.HoopsRating(self.full, after); self.assertEqual(len(r.tired), 24); r.tired = {"2"}
        self.assertAlmostEqual(r.pieces("1", "2")["rest"], K.MARGIN[5]); self.assertEqual(r.pieces("1", "2", True)["home"], 0)
        self.assertTrue(3 < K.HoopsRating(self.full, "2026-12-20").home_points < 5.5); self.assertTrue(2 < self.r.home_points < 4)

    def players(self):
        rows = [dict(gid=str(i), p=p, t="1", min=30., v=v, day=f"2026-12-{i + 1:02d}", name=n) for i in range(8) for p, v, n in (("a", 24., "Al Ace"), ("b", 9., "Bo Role"), ("c", 8., "Cy Role")) if not (p == "a" and i == 7)]
        return pd.DataFrame(rows)

    def test_who_sat_out(self):
        out = K.sat_out(self.players(), "2026-12-20"); self.assertEqual([(p, n) for p, n, _ in out["1"]], [("a", "Al Ace")]); self.assertGreater(out["1"][0][2], 3)
        self.assertEqual(K.sat_out(self.players(), "2026-12-08"), {})      # he played the game before
        r = K.HoopsRating(self.full, "2027-01-20", out=out); base = self.r.predict("1", "2")[0]
        self.assertAlmostEqual(base - r.predict("1", "2")[0], K.MARGIN[6] * out["1"][0][2]); self.assertAlmostEqual(r.predict("1", "2", skip={"a"})[0], base)

    def test_card_adds_up_and_counts_a_player_once(self):
        now = datetime(2027, 1, 20, 12, tzinfo=timezone.utc); side = lambda i: {"id": i, "abbr": f"T{i}", "name": f"Team {i}", "short": f"Team {i}", "record": "5-5", "rank": None, "colors": ["111111", "222222"], "score": None}
        g = {"id": "9", "start": now + timedelta(hours=5), "home": side("1"), "away": side("2"), "neutral": False, "note": "", "status": "STATUS_SCHEDULED", "final": False, "detail": ""}
        r = K.HoopsRating(self.full, "2027-01-20", out={"1": [("a", "Al Ace", 6.0)]}); r.version = "college_hoops_v1"
        c = C.build("ncaab", g, [], None, r, None, now); self.assertEqual(c["model_version"], "college_hoops_v1"); self.assertAlmostEqual(sum(v for _, v in c["how"]["pieces"]), c["proj"]["margin_home"], 2)
        self.assertIn(["missing", round(-6 * K.MARGIN[6], 2)], c["how"]["pieces"]); self.assertEqual(c["how"]["notes"]["missing"]["home"], ["Al Ace (sat last game)"]); self.assertTrue(any("Al Ace sat out Team 1's last game" in d for d in c["drivers"]))
        self.assertEqual(C.known_out("ncaab", g, r, [{"team": "T1", "player": "Al Ace", "status": "Out"}]), {"a"})

    def test_early_college_totals_are_recorded_not_played(self):
        now = datetime(2027, 1, 20, 12, tzinfo=timezone.utc); q = lambda k: {"line": 150.5, "price": -110}
        book = lambda n: {"book": n, "a": q("a"), "b": q("b"), "captured_at": now.isoformat(), "stale": False}
        game = {"sport": "ncaab", "event_id": "9", "data_quality_badge": "good", "movement": {"total_open": 150.5}, "proj": {"total": 156.0}, "markets": [{"market": "total", "side_labels": {"a": "over", "b": "under"}, "books": [book("X"), book("Y"), book("Z")]}]}
        rows = P.rows; P.rows = lambda m: [(b["book"], b["a"]["line"], .5, b) for b in m["books"]]
        try:
            f = P.find_early(game); self.assertEqual((f["side"], f["line"]), ("over", 150.5)); self.assertIsNone(P.find_early({**game, "proj": {"total": 155.0}})); self.assertIsNotNone(P.find_early({**game, "sport": "nba", "proj": {"total": 155.0}})); self.assertIsNone(P.find_early({**game, "sport": "nhl"}))
        finally: P.rows = rows
        self.assertIn("ncaab", P.NO_PLAYS)


if __name__ == "__main__":
    unittest.main()
