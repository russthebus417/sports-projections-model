"""The pieces must add up to the published number."""
import json
import unittest
from datetime import datetime, timezone

import how
from models import nba_lineup as L
from models.base import Projection
from models.elo import EloRatingEngine
from models.distributions import total_slope
from models.pipeline import canonical_ensemble_blend

W = {k: {"weights": [.3, .7], "mode": "logit", "temperature": 1.0, "s_ref": .06} for k in ("ml", "spread", "total")}


class HowTest(unittest.TestCase):
    def test_baseball_weather_reaches_both_halves_of_the_total(self):
        import inspect
        from models.elo import EloRatingEngine
        from models.mlb import MLBEngine
        self.assertIn('"shared_total": {"key": "weather", "delta": wp["delta_runs"]}', inspect.getsource(MLBEngine.project_raw))
        e = EloRatingEngine("mlb"); calm, hot = e.predict("NYY", "BOS"), e.predict("NYY", "BOS", player_total_delta=1.0)
        self.assertAlmostEqual(hot["proj_total"] - calm["proj_total"], 1.0, delta=.1)
        self.assertAlmostEqual(hot["proj_margin"], calm["proj_margin"], delta=.05)

    def test_blend_adds_up_in_every_sport(self):
        for sport, m, tot in (("nfl", 6.0, 44.0), ("nba", 6.0, 225.0), ("nhl", .4, 6.1)):
            for neutral in (False, True):
                e = EloRatingEngine(sport); e.update("AAA", "BBB", 30, 10); qb = 4.0 if sport == "nfl" else 0.0
                adj = {"how": {"pieces": [("team_home", m - 1), ("home", 1.0)], "notes": {"x": 1}, "results": "team", "total": {"start": tot - 2, "pieces": [("attack_home", 2.0)]}}, **({"internal_weight_research": {"qb_elo_margin": qb, "qb_elo_sides": [qb + 1, 1.0]}} if qb else {})}
                p = Projection(sport=sport, event_id="1", model_name="m", proj_margin_home=m, proj_total=tot, home_win_prob=.6, proj_home_score=3, proj_away_score=2, adjustments=adj)
                got = canonical_ensemble_blend(sport, p, e.predict("AAA", "BBB", neutral=neutral, player_margin_delta=qb), W); x = got.adjustments["how_final"]; parts = dict(x["pieces"])
                self.assertAlmostEqual(sum(parts.values()), got.proj_margin_home, 2); self.assertEqual(x["notes"], {"x": 1})
                self.assertLess(abs(parts.get("other", 0)), .06 if sport == "nhl" else .02, sport)
                self.assertAlmostEqual(x["total"]["start"] + sum(v for _, v in x["total"]["pieces"]), got.proj_total, 2); self.assertEqual(x["total"]["total"], round(got.proj_total, 2))
                if sport != "nhl": self.assertLess(abs(dict(x["total"]["pieces"]).get("other", 0)), .02, sport)
                if qb: self.assertEqual((parts["qb_home"], parts["qb_away"]), (2.5, -.5))
                if neutral: self.assertAlmostEqual(parts["home"], (.5 if qb else .3) * 1.0)

    def test_nba_pieces_match_the_model(self):
        v = lambda a, b, c, d: {"season": a, "recent": b, "usual": c, "lineup": d}; rest = lambda b, t, r: {"b2b": b, "three_in_4": t, "rest_days": r}
        h, a, hr, ar = v(5, 4, 8, 6), v(-2, 1, 3, 3.5), rest(True, False, 0), rest(False, True, 2)
        for neutral in (False, True):
            p = dict(L.pieces(h, a, hr, ar, neutral, "DEN", (9.0, 3.5), 4.0)); self.assertAlmostEqual(sum(p.values()), L.margin(h, a, hr, ar, neutral, "DEN"))
            self.assertAlmostEqual(p["missing_home"], L.COEF[7] * -3.0); self.assertAlmostEqual(p["missing_away"], 0.0); self.assertLess(p["tired_home"], 0); self.assertGreater(p["tired_away"], 0); self.assertEqual(p["altitude"], 0.0 if neutral else .8)

    def test_fair_shares_add_up_and_ignore_order(self):
        base, p = how.fair(lambda on: (2 if "a" in on else 1) * (3 if "b" in on else 1), ["a", "b", "c"]); self.assertEqual(base, 1); self.assertAlmostEqual(base + sum(v for _, v in p), 6); self.assertEqual(dict(p), {"a": 2.0, "b": 3.0, "c": 0.0})

    def test_ufc_breakdown_adds_up_to_the_win_chance(self):
        import ufc
        a = {"name": "Al Jab", "record": "12-3-0", "age": 38, "reach_in": 72, "stats": {"strikeLPM": 5.1, "strikeAccuracy": 50, "takedownAvg": 1, "takedownAccuracy": 40, "submissionAvg": .2}}; h = {"name": "Bo Kick", "record": "9-1-0", "age": 27, "reach_in": 75, "stats": {"strikeLPM": 3.2, "strikeAccuracy": 44, "takedownAvg": 3, "takedownAccuracy": 45, "submissionAvg": 1}}
        p = ufc.project_bout(a, h, "lightweight", 3); x = p["how"]; k = dict(x["pieces"]); self.assertEqual(x["kind"], "win"); self.assertAlmostEqual(50 + sum(k.values()), 100 * p["home_win_prob"], 2)
        t = x["total"]; self.assertAlmostEqual(t["start"] + sum(v for _, v in t["pieces"]), p["proj_rounds"], 2); self.assertGreater(k["age"], 0); self.assertLess(k["striking"], 0); self.assertGreater(k["takedowns"], 0); self.assertEqual(x["notes"]["reach"]["text"], "Al Jab 72-inch reach, Bo Kick 75-inch reach.")

    def test_baseball_breakdown_matches_the_runs(self):
        from models.mlb import MLBEngine, LG_FIP, LG_RUNS_TEAM as R
        h, a = {"rs_g": 5.1, "ra_g": 4.0, "team_id": 1}, {"rs_g": 4.2, "ra_g": 4.9, "team_id": 2}; ts = {"A": h, "B": a}
        x = MLBEngine._how(ts, (h, a), (3.4, 4.8), ("Ace", "TBD"), (1.03, 1.), (0., .2), 1.05, .12, {"note": "wind out 9 mph", "delta_runs": .3}); allow = lambda t, f: .6 * f / LG_FIP * R + .4 * t["ra_g"]
        mh = (5.1 * 1.03 * allow(a, 4.8) / R + .2) * 1.05; ma = 4.2 * allow(h, 3.4) / R * 1.05; self.assertAlmostEqual(sum(v for _, v in x["pieces"]), mh - ma + .12, 6); self.assertAlmostEqual((sum(v for _, v in x["total"]["pieces"]) - .3) / total_slope("mlb"), mh + ma - 2 * R, 6)
        self.assertGreater(dict(x["pieces"])["starter_home"], 0); self.assertIn("not named yet", x["notes"]["starter_away"]["text"])

    def test_hockey_breakdown_matches_the_goals(self):
        from models.nhl import NHLEngine
        T = {f"T{i}": {"xgf60": 2.4 + i / 20, "xga60": 2.9 - i / 25, "pp_xgf60": 7 + i / 9, "pk_xga60": 7.5 - i / 9, "finishing": (i - 5) / 50, "real_pp": True, "real_pk": True} for i in range(10)}; tr = {"teams": T, "lg_xgf60": 2.6, "lg_pp": 7.4, "lg_pk": 7.4}
        x = NHLEngine._how(tr, "T8", "T1", {"name": "Gus Pads", "gsax60": .3, "status": "confirmed"}, {"name": "league_avg", "gsax60": 0., "status": "unconfirmed"}, True, False, .12); h, a = T["T8"], T["T1"]
        mu = lambda o, d: (2.6 + o["xgf60"] - 2.6 + d["xga60"] - 2.6) * .86 + (7.4 + o["pp_xgf60"] - 7.4 + d["pk_xga60"] - 7.4) * .11 + o["finishing"]
        self.assertAlmostEqual(sum(v for _, v in x["pieces"]), mu(h, a) - mu(a, h) + .85 * .3 + .12 - __import__("models.nhl", fromlist=["TIRED"]).TIRED["home"], 6); self.assertAlmostEqual(sum(v for _, v in x["total"]["pieces"]), mu(h, a) + mu(a, h) - .255 - 2 * (2.6 * .86 + 7.4 * .11), 6) if total_slope("nhl") == 1 else self.assertAlmostEqual(sum(v for _, v in x["total"]["pieces"]) / total_slope("nhl"), mu(h, a) + mu(a, h) - .255 - 2 * (2.6 * .86 + 7.4 * .11), 6)
        self.assertEqual(x["notes"]["goalie_home"]["text"], "Gus Pads, 0.30 goals a game better than average."); self.assertRegex(x["notes"]["attack_home"]["text"], r"#2 of 10\.$")

    def test_the_simulation_can_shift_the_margin(self):
        x = how.settle(how.finish([("shots", -.2), ("home", .11)], -.32), -.38)
        self.assertEqual(x["margin_home"], -.38); self.assertAlmostEqual(sum(v for _, v in x["pieces"]), -.38)

    def test_overtime_is_not_counted_twice(self):
        from types import SimpleNamespace as O
        from models.simulator import _game_input_from_projection as build, simulate_game
        for sport, h, a in (("nhl", 3.2, 2.7), ("mlb", 4.9, 4.1)):
            r = simulate_game(build(O(sport=sport, event_id="1"), O(sport=sport, proj_margin_home=h - a, proj_total=h + a, proj_home_score=h, proj_away_score=a), n_sims=60000)); self.assertAlmostEqual(float(r.total.mean()), h + a, delta=.05); self.assertAlmostEqual(float(r.margin.mean()), h - a, delta=.06)

    def test_weather_counts_in_full_and_shows_up(self):
        from models.adjustments import nfl_weather_delta as W
        calm, gale = W({"roof": "open", "wind_speed_10m": 4}), W({"roof": "open", "wind_speed_10m": 16, "precipitation_4h": .1}); self.assertEqual((calm["delta_total"], W({"roof": "dome", "indoor": True})["delta_total"]), (.97, .97)); self.assertAlmostEqual(gale["delta_total"], .97 - 4.11 - 1.46, 2)
        self.assertEqual(W({"roof": "open", "wind_speed_10m": 45, "precipitation_4h": 2})["delta_total"], -9.5); self.assertEqual(W(None)["delta_total"], 0); self.assertEqual(W({"roof": "open"})["applied"], False); self.assertEqual(gale["note"], "16 mph wind and 0.10 inches of rain in the forecast")
        e = EloRatingEngine("nfl"); self.assertAlmostEqual(e.predict("A", "B", player_total_delta=-4)["proj_total"], e.predict("A", "B")["proj_total"] - 4)

    def test_referees(self):
        import nba_refs as R
        s = R.add({"season": 2026, "n": 400, "usual": 45.0, "refs": {}}, [(60.0, ["Al Whistle", "Bo Quiet"])] * 40 + [(45.0, ["Bo Quiet", "Cy New"])] * 5); up = R.effect(s, ["Al Whistle", "Bo Quiet", "Cy New"]); self.assertGreater(up["delta_total"], 0); self.assertLessEqual(up["delta_total"], R.CAP); self.assertIsNone(R.effect(s, ["Al Whistle", "Who", "Else"]))
        real = json.loads(R.STATE.read_text()); self.assertGreater(len(real["refs"]), 80); self.assertLessEqual(max(abs(R.effect(real, [a, a, a])["delta_total"]) for a in real["refs"]), R.CAP)

    def test_no_player_ids(self):
        from models.nfl import how_names
        self.assertEqual((how_names("Carson Beck"), how_names(None), how_names(float("nan"))), (["Carson Beck"], [], []))

    def test_names(self):
        d = [{"player": "A", "applied_pts": 2, "miss_prob": 1}, {"player": "B", "applied_pts": 3, "miss_prob": .5}, {"player": "C", "applied_pts": .1, "miss_prob": 1}, {"player": "Q", "position": "QB", "applied_pts": 9}]
        self.assertEqual(how.names(d), ["B (may play)", "A"])


if __name__ == "__main__":
    unittest.main()
