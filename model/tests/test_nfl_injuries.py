import unittest
import pandas as pd
from models import nfl_injuries as J


def snaps():
    r = []
    for w in range(1, 13):
        for n, pos, pct in (("Star End Jr.", "DE", .9), ("Cheap End", "DE", .8), ("Backup End", "DE", .3), ("Gone End", "DE", .9 if w <= 3 else None), ("Big Tackle", "T", 1.0), ("Other Tackle", "T", 1.0), ("Swing Tackle", "T", .1), ("Kick Er", "K", 0.)):
            if pct is not None: r.append(dict(season=2026, week=w, player=n, pfr_player_id=n.replace(" ", ""), position=pos, team="OAK", offense_pct=pct if pos == "T" else 0., defense_pct=pct if pos == "DE" else 0.))
    return pd.DataFrame(r)


class InjuryValue(unittest.TestCase):
    def setUp(self): self.r = J.Roles(snaps(), lambda t: {"OAK": "LV"}.get(t, t), {"pay": {"StarEndJr.": 13.0, "GoneEnd": 13.0, "BigTackle": 9.0}, "espn": {"77": "BigTackle"}})
    def one(self, name, status="Out", practice=None, **k):
        v, rows = self.r.price("LV", [{"player": name, "status": status, "position": "DE", **k}], practice); return v, rows[0] if rows else None

    def test_quality_role_and_replacement(self):
        star, row = self.one("Star End"); cheap, _ = self.one("Cheap End"); self.assertGreater(star, 2.0); self.assertLess(cheap, .5); self.assertAlmostEqual(row["pay_over_backup"], 13 - .35)
        self.assertAlmostEqual(star, min(row["recent_share"], row["snap_share"]) * (J.ROLE + J.PAY * row["pay_over_backup"]), places=2)

    def test_long_absence_is_already_in_the_rating(self):
        old, _ = self.one("Gone End", "Injured Reserve"); self.assertLess(old, .35); v, row = self.one("Never Played"); self.assertEqual(v, 0); self.assertIn("No recent snaps", row["source"])
        self.assertEqual(self.one("Kick Er")[0], 0)

    def test_chances(self):
        self.assertEqual([J.sits(s) for s in ("Out", "Injured Reserve", "Doubtful", "Questionable", "Day-To-Day", "Active", None)], [1, 1, .97, .30, .30, 0, 0])
        self.assertEqual([J.sits("Questionable", p) for p in ("Full Participation in Practice", "Limited Participation in Practice", "Did Not Participate In Practice")], [.15, .28, .55])
        full, _ = self.one("Star End"); q, row = self.one("Star End", "Questionable", {"starend": "Full Participation in Practice"}); self.assertAlmostEqual(q, .15 * row["base_impact"], places=2); self.assertLess(q, .2 * full); self.assertEqual(self.one("Star End", "Active"), (0, None))

    def test_ids_first_then_whole_names(self):
        self.assertEqual(self.r.find("LV", "espn:77", "Someone Else"), "BigTackle"); self.assertIsNone(self.r.find("LV", None, "Wrong Tackle")); self.assertIsNone(self.r.find("KC", None, "Star End"))
        self.assertGreater(self.one("Star End", player_id="espn:999")[0], 2)

    def test_pay_file(self):
        s = J._state(); self.assertGreater(len(s["pay"]), 1000); self.assertGreater(len(s["espn"]), 1500); self.assertTrue(all(0 < v < 40 for v in s["pay"].values()))

    def test_both_halves_and_the_breakdown_agree(self):
        import how
        h = {"pieces": [("home", 2.0), ("hurtdef_home", -2.0)], "notes": {}}; elo = {"elo_home": 1500, "elo_away": 1500, "elo_diff": 50}
        out = how.combine(h, .5, elo, 25, (0., 0.), -.0, None, [("hurtdef_home", -2.0)]); self.assertAlmostEqual(dict(out["pieces"])["hurtdef_home"], -2.0); self.assertAlmostEqual(sum(v for _, v in out["pieces"]), 0, places=2)


if __name__ == "__main__":
    unittest.main()
