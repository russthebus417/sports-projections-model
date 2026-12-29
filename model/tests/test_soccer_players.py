"""python -m tests.test_soccer_players"""
import unittest
from datetime import date, datetime, timedelta, timezone
import soccer, soccer_players as sp

NOW = datetime(2026, 12, 29, 15, tzinfo=timezone.utc)
def man(i, st=True, sub=False, pos="CM", goals=0): return {"athlete": {"id": i, "displayName": f"P{i}"}, "position": {"abbreviation": pos}, "starter": st, "subbedIn": sub, "stats": [{"name": "totalGoals", "value": goals}]}
def side(t, ids, bench=()): return {"team": {"id": t}, "roster": [man(i) for i in ids] + [man(i, False) for i in bench]}
def summary(h, a): return {"rosters": [h, a]}
A = [f"a{i}" for i in range(11)]; B = [f"b{i}" for i in range(11)]

def web(games, pre=None):
    """games: summaries in order, one a week from Aug 8."""
    def get(u):
        if "scoreboard" in u:
            if "eng.1" not in u: return {"events": []}
            ym = u.split("dates=")[1][:6]; ev = []
            for i in range(len(games)):
                d = date(2026, 8, 8) + timedelta(days=7 * i)
                if f"{d:%Y%m}" == ym: ev.append({"id": i, "date": f"{d}T15:00Z", "competitions": [{"status": {"type": {"completed": True}}}]})
            return {"events": ev}
        e = u.split("event=")[1]; return pre if e == "next" else games[int(e)]
    return get
def match(hours=5, league="eng.1"): return {"league": league, "event_id": "next", "start": NOW + timedelta(hours=hours), "completed": False, "home": {"team_id": "1"}, "away": {"team_id": "2"}}

class T(unittest.TestCase):
    def setUp(self):
        full = summary(side("1", A), side("2", B)); self.games = [full] * 9 + [summary(side("1", A[1:] + ["a99"]), side("2", B))]
        self.store = {}; self.assertEqual(sp.refresh(self.store, NOW.date(), web(self.games)), 10)

    def test_reads_each_match_once(self):
        self.assertEqual(sp.refresh(self.store, NOW.date(), web(self.games)), 0); self.assertEqual(self.store["leagues"]["eng.1"]["clubs"]["1"]["n"], 10)

    def test_failed_reads_are_tried_again(self):
        s = {}; self.assertEqual(sp.refresh(s, NOW.date(), lambda u: None), 0); self.assertEqual(s["leagues"]["eng.1"]["read"], []); self.assertEqual(sp.refresh(s, NOW.date(), web(self.games)), 10)

    def test_man_who_sat_last_match(self):
        r = sp.check(self.store, match(), NOW, web(self.games)); self.assertEqual(r["lineups"], "expected"); self.assertEqual([p["name"] for p in r["players"]["home"]], ["Pa0"])
        self.assertAlmostEqual(r["margin"], -.04 * .9 * .5, 3); self.assertIn("missed the last match", r["notes"]["missing_home"]["text"]); self.assertNotIn("missing_away", r["notes"])

    def test_lineups_replace_the_guess(self):
        pre = summary(side("1", A), side("2", B[2:] + ["b98", "b99"], bench=[B[1]])); r = sp.check(self.store, match(1), NOW, web(self.games, pre))
        self.assertEqual(r["lineups"], "confirmed"); self.assertEqual(r["players"]["home"], []); self.assertAlmostEqual(r["margin"], .07 * (1 + .88), 3); self.assertIn("on the bench", r["notes"]["missing_away"]["text"])

    def test_half_a_lineup_is_not_a_lineup(self):
        self.assertEqual(sp.check(self.store, match(1), NOW, web(self.games, summary(side("1", A[:5]), side("2", B))))["lineups"], "expected")

    def test_champions_league_waits_for_lineups(self):
        self.assertIsNone(sp.check(self.store, match(5, "uefa.champions"), NOW, web(self.games)))
        self.assertEqual(sp.check(self.store, match(1, "uefa.champions"), NOW, web(self.games, summary(side("1", A), side("2", B))))["lineups"], "confirmed")

    def test_new_season_starts_over(self):
        sp.refresh(self.store, date(2027, 8, 20), lambda u: {"events": []}); self.assertEqual(self.store["leagues"]["eng.1"]["clubs"], {})

    def test_moves_margin_not_total_and_adds_up(self):
        t = lambda n: {"name": n, "short_name": n, "abbr": n, "gp": 10, "gf": 14, "ga": 12, "points": 15}; lg = soccer.LEAGUE_BY_SLUG["eng.1"]; out = {"margin": .2, "cost": {"home": 0., "away": .2}, "notes": {}}
        for rated in (None, {"home": 1.5, "away": 1.2, "home_edge": .3, "reasons": None}):
            a, b = soccer.project_match(t("X"), t("Y"), lg, rated), soccer.project_match(t("X"), t("Y"), lg, rated, out)
            self.assertAlmostEqual(b["margin_home"] - a["margin_home"], .23 if rated else .2, delta=.02); self.assertAlmostEqual(a["total"], b["total"], delta=.02); self.assertAlmostEqual(dict(b["how"]["pieces"])["missing_away"], .2, delta=.01)
            self.assertAlmostEqual(sum(v for _, v in b["how"]["pieces"]), b["margin_home"], delta=.03)

if __name__ == "__main__": unittest.main()
