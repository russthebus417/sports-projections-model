"""Offline tests for the NFL margin rating."""
from __future__ import annotations
import unittest
import pandas as pd
from models import nfl_rating as N


def season(week_max=8, qb="A1"):
    rows = []
    for w in range(1, week_max + 1):
        for h, a, d in (("AAA", "BBB", 10), ("CCC", "DDD", 0)) if w % 2 else (("BBB", "CCC", -7), ("DDD", "AAA", -10)):
            rows.append(dict(season=2026, week=w, home_team=h, away_team=a, home_score=20 + d, away_score=20, location="Home",
                             home_qb_id=qb if h == "AAA" else h[0] + "1", away_qb_id=qb if a == "AAA" else a[0] + "1"))
    return pd.DataFrame(rows)


PASSES = pd.DataFrame([dict(season=2026, week=w, team="AAA", qb=q, e=e, n=n) for w in range(1, 9) for q, e, n in (("A1", 12.0, 35.0), ("A2", -2.0, 3.0))])


class RatingTest(unittest.TestCase):
    def test_better_team_and_no_look_ahead(self):
        r = N.NFLRating(season(), PASSES, 2026, 9)
        self.assertGreater(r.margin("AAA", "BBB", 0, 0), r.margin("BBB", "AAA", 0, 0))
        self.assertIsNone(r.margin("AAA", "ZZZ", 0, 0))
        g = season(); late = g["week"] >= 5; g2 = g.copy(); g2.loc[late, "home_score"] = 99
        self.assertEqual(N.NFLRating(g, PASSES, 2026, 5).team, N.NFLRating(g2, PASSES, 2026, 5).team)

    def test_quarterback_out(self):
        r = N.NFLRating(season(), PASSES, 2026, 9)
        full, q = r.tonight("AAA", {}); self.assertEqual(q, "A1")
        half, _ = r.tonight("AAA", {"A1": .5}); out, _ = r.tonight("AAA", {"A1": 1.0})
        self.assertGreater(full, half); self.assertGreater(half, out); self.assertAlmostEqual(out, r.value("A2"))

    def test_usual_starter_returns_only_after_an_injury(self):
        g = season(); g.loc[(g["week"] == 8) & (g["away_team"] == "AAA"), "away_qb_id"] = "A2"
        r = N.NFLRating(g, PASSES, 2026, 9)
        self.assertEqual(r.tonight("AAA", {})[1], "A2")                    # benched: the new starter stays
        self.assertEqual(r.tonight("AAA", {}, {"A1"})[1], "A1")            # hurt last week, healthy now
        self.assertEqual(r.tonight("AAA", {"A1": 1.0}, {"A1"})[1], "A2")

    def test_books_name_the_starter(self):
        import json, tempfile
        from datetime import datetime, timedelta, timezone
        from types import SimpleNamespace as O
        from unittest import mock
        from models import nfl
        now = datetime(2026, 12, 27, 12, tzinfo=timezone.utc); qb = lambda team, n=3: {"team": team, "stats": {"pass_yds": {"books": [{"book": str(i)} for i in range(n)]}}}
        def read(games, at=now):
            with tempfile.NamedTemporaryFile("w", suffix=".json") as f:
                json.dump({"generated_at": at.isoformat(), "games": games}, f); f.flush(); return nfl.posted_starters(f.name, now)
        self.assertEqual(read({"nfl:1": {"New Guy": qb("NE"), "Solo Book": qb("NYJ", 2), "One": qb("KC"), "Two": qb("KC")}, "nba:1": {"X": qb("BOS")}}), {("nfl:1", "NE"): "New Guy"})
        self.assertEqual(read({"nfl:1": {"New Guy": qb("NE")}, "nfl:2": {"Other Guy": qb("NE")}}), {("nfl:1","NE"):"New Guy", ("nfl:2","NE"):"Other Guy"})
        self.assertEqual(read({"nfl:1": {"New Guy": qb("NE"),"Other Guy":qb("NE",2)}}), {})
        self.assertEqual(nfl.quarterback_names([("NE","A","A.Jones"),("NE","B","Al Jones")]), {})
        self.assertEqual(nfl.quarterback_names([("NE","A","A.Jones"),("NE","B","B.Jones")]), {("NE","a:jones"):"A",("NE","b:jones"):"B"})
        self.assertEqual(read({"nfl:1": {"New Guy": qb("NE")}}, now - timedelta(hours=13)), {}); self.assertEqual(nfl.posted_starters("/missing"), {})

        r = N.NFLRating(season(), PASSES, 2026, 9); m = nfl.NFLEngine.__new__(nfl.NFLEngine)
        g = season(); g["gameday"] = "2026-12-20"; m._get_games = lambda: g; m._injury_delta = lambda *a, **k: (0.0, 0.0, [])
        game = O(event_id="1", start_utc=now + timedelta(hours=3), status="STATUS_SCHEDULED", home=O(abbr="AAA"), away=O(abbr="CCC"), neutral_site=False)
        def run(posted=None, status=None, full=(), hurt="Al One"):
            m._margin_rating = lambda: {"rating": r, "names": {("AAA", "a:one"): "A1", ("AAA", "b:two"): "A2"}, "hurt": set(), "full": set(full), "posted": {("nfl:1", t): n for t,n in (posted or {}).items()}}
            notes = []; inj = {"AAA": [{"position": "QB", "player": hurt, "status": status}]} if status else {}
            return m._new_margin(game, O(injuries=inj), "AAA", "CCC", now, starters=notes)[0], notes
        base, _ = run(); out, _ = run(status="Out"); half, _ = run(status="Questionable")
        self.assertEqual(run({"AAA": "Al One"}), (base, []))                                    # same man: nothing changes
        got, notes = run({"AAA": "Bo Two"}); self.assertAlmostEqual(got, out); self.assertIn("Bo Two", notes[0]); self.assertIn(f"({1.125 * (out - base):+.1f} points)", notes[0])
        self.assertAlmostEqual(run({"AAA": "Bo Two"}, status="Out")[0], out)
        self.assertEqual(run({"AAA": "Cy New"}), (base, []))  # unverified identity is not a generic-QB substitution
        self.assertEqual(run({"AAA": "Bob One"}), (base, []))  # same surname alone is not a match
        self.assertEqual(run({"AAA": "Bo Two"}, status="Out", hurt="Bo Two")[0], base)
        self.assertEqual(run({"AAA": "Bo Two"}, status="Doubtful", hurt="Bo Two")[0], base)          # books still list a man the injury report rules out
        self.assertAlmostEqual(run(status="Questionable", full=["A1"])[0], base - .1 * (base - out)); self.assertAlmostEqual(half, (base + out) / 2)

    def test_elo_hears_about_a_new_quarterback(self):
        r = N.NFLRating(season(), PASSES, 2026, 9)
        self.assertAlmostEqual(r.recent("AAA"), r.value("A1"))                       # same starter all year: nothing to correct
        g = season(); g.loc[(g["week"] == 8) & (g["away_team"] == "AAA"), "away_qb_id"] = "A2"
        s = N.NFLRating(g, PASSES, 2026, 9); w = [.5 ** (i / N.ELO_QB_HALF) for i in range(8)]
        self.assertAlmostEqual(s.recent("AAA"), (s.value("A2") + sum(w[1:]) * s.value("A1")) / sum(w))
        self.assertIsNone(r.recent("ZZZ"))
        from models.base import Projection
        from models.elo import EloRatingEngine
        from models.pipeline import canonical_ensemble_blend
        e = EloRatingEngine("nfl"); flat, up = (e.predict("AAA", "BBB", player_margin_delta=d) for d in (0, 4.0))
        self.assertAlmostEqual(up["proj_margin"] - flat["proj_margin"], 4.0); self.assertGreater(up["home_win_prob"], flat["home_win_prob"])
        def blend(extra, elo):
            p = Projection(sport="nfl", event_id="1", model_name="m", proj_margin_home=6.0, proj_total=44.0, home_win_prob=.67, proj_home_score=25.0, proj_away_score=19.0, adjustments={"internal_weight_research": extra})
            W = {k: {"weights": [.3, .7], "mode": "logit", "temperature": 1.0, "s_ref": .06} for k in ("ml", "spread", "total")}
            return canonical_ensemble_blend("nfl", p, elo, W).proj_margin_home
        self.assertAlmostEqual(blend({"qb_elo_margin": 4.0}, up), .5 * 6 + .5 * up["proj_margin"], 1); self.assertAlmostEqual(blend({}, flat), .3 * 6 + .7 * flat["proj_margin"], 1)

    def test_designed_runs_count_but_kneels_and_trick_passes_do_not(self):
        play = lambda **k: {"season": 2026, "week": 1, "posteam": "AAA", "epa": .5, "pass": 0, "rush": 1, "passer_player_id": None, "rusher_player_id": "QB", "qb_scramble": 0, "qb_kneel": 0, "play_type": "run", **k}
        throw = lambda q: play(**{"pass": 1, "rush": 0, "passer_player_id": q, "rusher_player_id": None, "play_type": "pass"})
        d = N.dropbacks(pd.DataFrame([throw("QB")] * 10 + [throw("WR"), play(), play(qb_scramble=1), play(qb_kneel=1, play_type="qb_kneel"), play(rusher_player_id="RB"), play(rusher_player_id="WR")]))
        self.assertEqual(dict(zip(d["qb"], d["n"])), {"QB": 12.0, "WR": 1.0})

    def test_a_new_quarterback_moves_both_halves_of_the_total(self):
        import inspect, run
        from types import SimpleNamespace as O
        from datetime import date
        from models import nfl
        self.assertAlmostEqual(N.total_change(N.USUAL), 0.0); self.assertAlmostEqual(N.total_change(-5.15), -4.0)
        self.assertIn('"delta": wx["delta_total"] + sum(qb_total.values())', inspect.getsource(nfl.NFLEngine.project_raw))
        from models.elo import EloRatingEngine
        elo = EloRatingEngine("nfl"); old = run._get_live_elo; run._get_live_elo = lambda *a: elo
        try:
            game = O(home=O(abbr="NE"), away=O(abbr="DEN"), neutral_site=False); go = lambda s: run._live_elo_pred("nfl", game, date(2027, 1, 3), 0.0, s)[0]
            a, b = go(None), go({"pieces": [("weather", 1.0), ("qb_home", -4.0)], "delta": -3.0})
        finally: run._get_live_elo = old
        self.assertAlmostEqual(b["proj_total"] - a["proj_total"], -3.0, 1); self.assertEqual(b["total_parts"]["pieces"][-2:], [("weather", 1.0), ("qb_home", -4.0)])

    def test_state_file(self):
        s = N._state(); self.assertEqual(s["season"], 2025); self.assertGreater(len(s["qb"]), 60)


if __name__ == "__main__":
    unittest.main()
