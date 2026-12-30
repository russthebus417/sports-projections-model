"""python -m tests.test_past_lines"""
import json, tempfile, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
import past_lines as P, price_watch
from models.base import Projection
import how

def rows(sport="nba", gap=4., n=90, start="2026-11-01"):
    """The books always rate AAA `gap` points better than we do; everyone else is where we have them."""
    d = datetime.fromisoformat(start); T = ["AAA", "BBB", "CCC", "DDD", "EEE", "FFF"]; out = []
    for i in range(n):
        h, a = T[i % 6], T[(i * 5 + 1 + i // 6) % 6]
        if h == a: a = T[(T.index(a) + 1) % 6]
        v = gap * ((h == "AAA") - (a == "AAA")); out.append([sport, str(i), (d + timedelta(days=i // 3)).date().isoformat(), h, a, v, 2., v / 10])
    return out
def card(sport="nba", past=None, start="2026-12-30T00:00:00+00:00", seen="2026-12-29T20:00:00+00:00", **k):
    return {"sport": sport, "event_id": "1", "start_utc": start, "snapshot_captured_at": seen, "home": {"abbr": "AAA"}, "away": {"abbr": "BBB"}, "proj": {"margin_home": 5., "total": 220., "home_win_prob": .6}, "past_lines": past,
            "markets": [{"market": "spread", "consensus": {"line": -7.}}, {"market": "total", "consensus": {"line": 224.}}, {"market": "moneyline", "consensus": {"fair_prob_b": .65}}], **k}
NOW = datetime(2026, 12, 29, 21, tzinfo=timezone.utc)

class T(unittest.TestCase):
    def test_goes_most_of_the_way_towards_the_books(self):
        x = P.expect("nba", "2026-12-15", "AAA", "BBB", rows=rows()); self.assertTrue(1.9 < x["margin"] < 3.21, x); self.assertAlmostEqual(x["total"], 1., delta=.1)
        self.assertLess(P.expect("nba", "2026-12-15", "CCC", "AAA", rows=rows())["margin"], -1.9)
        level = rows(gap=0.); y = P.expect("nba", "2026-12-15", "AAA", "BBB", rows=[[*r[:5], 4., 2., 0.] for r in level]); self.assertAlmostEqual(y["margin"], 2., delta=.05)      # off by the same for everyone: half

    def test_never_sees_the_same_day_or_later(self):
        r = rows(); day = "2026-11-25"; a = P.expect("nba", day, "AAA", "BBB", rows=r); self.assertEqual(a, P.expect("nba", day, "AAA", "BBB", rows=[x if x[2] < day else [*x[:5], 99., 99., 9.] for x in r]))

    def test_needs_enough_games_and_a_known_sport(self):
        self.assertIsNone(P.expect("nba", "2026-12-15", "AAA", "BBB", rows=rows(n=50))); self.assertIsNone(P.expect("ufc", "2026-12-15", "a", "b", rows=rows()))

    def test_capped(self): self.assertEqual(P.expect("nba", "2026-12-15", "AAA", "BBB", rows=rows(gap=60.))["margin"], 6.)

    def test_moves_everything_together_and_parts_add_up(self):
        for sport, m, t, p, mv in (("nba", 5., 220., .64, {"margin": 2., "total": 3.}), ("nhl", .3, 6., .55, {"win": .2, "total": -.4})):
            q = Projection(sport=sport, event_id="1", model_name="x", proj_margin_home=m, proj_total=t, home_win_prob=p, proj_home_score=(t + m) / 2, proj_away_score=(t - m) / 2, adjustments={"how_final": {**how.finish([("home", m)], m), "total": how.finish_total(t - 1, [("home", 1.)], t)}})
            P.apply(sport, q, mv, "AAA", "BBB"); self.assertGreater(q.home_win_prob, p); self.assertGreater(q.proj_margin_home, m); self.assertAlmostEqual(q.proj_total, t + mv["total"], 2); self.assertAlmostEqual(q.proj_home_score + q.proj_away_score, q.proj_total, delta=.011)
            h = q.adjustments["how_final"]; self.assertAlmostEqual(sum(v for _, v in h["pieces"]), q.proj_margin_home, delta=.02); self.assertAlmostEqual(h["total"]["start"] + sum(v for _, v in h["total"]["pieces"]), q.proj_total, delta=.02); self.assertIn("pastlines", dict(h["pieces"]))
            if sport == "nhl": self.assertAlmostEqual(P.logit(q.home_win_prob), 1.2 * (P.logit(p) + .2), delta=.02); self.assertAlmostEqual(q.adjustments["past_lines"]["win"], P.logit(q.home_win_prob) - P.logit(p), delta=.01); self.assertIn("stretch", dict(h["pieces"]))

    def test_win_chances_lean_to_the_better_team(self):
        f = lambda sport, p, m, t: Projection(sport=sport, event_id="1", model_name="x", proj_margin_home=m, proj_total=t, home_win_prob=p, proj_home_score=(t + m) / 2, proj_away_score=(t - m) / 2, adjustments={}, uncertainty={"home_win_prob_ci80": [.2, .5]})
        q = f("nhl", .4, -.4, 6.); P.apply("nhl", q, None, "A", "B"); self.assertLess(q.home_win_prob, .4); self.assertLess(q.proj_margin_home, -.4); self.assertEqual(q.proj_total, 6.)
        q = f("nba", .7, 6., 220.); P.apply("nba", q, None, "A", "B"); self.assertEqual(q.proj_margin_home, 6.); P.surer("nba", q); self.assertAlmostEqual(q.home_win_prob, .734, 2); self.assertEqual(q.proj_margin_home, 6.); self.assertEqual(q.uncertainty["home_win_prob_ci80"][1], .5)
        q = f("nba", .5, 0., 220.); P.surer("nba", q); self.assertEqual(q.home_win_prob, .5)

    def test_record_compares_our_own_number(self):
        g = P.record({"slate": [card(past={"margin": 1., "total": 2., "win": .1})]}, {}, NOW)["games"]["nba:1"]; self.assertEqual(g, ["2026-12-29", "AAA", "BBB", 3., 6., None])

    def test_record_stops_at_the_start(self):
        for c in (card(seen="2026-12-30T00:10:00+00:00"), card(start="2026-12-29T20:30:00+00:00"), card(carried_snapshot=True), card("ncaab")): self.assertEqual(P.record({"slate": [c]}, {}, NOW)["games"], {})
        self.assertEqual(P.record({"slate": [card("ncaab", team_ids={"home": "7", "away": "9"})]}, {}, NOW)["games"]["ncaab:1"][1:3], ["7", "9"])

    def test_live_record_replaces_the_starting_one(self):
        first = next(r for r in P.seed() if r[0] == "ncaab")
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "p.json"; f.write_text(json.dumps({"games": {"ncaab:zz": [first[2], first[3], first[4], 9., 9., None]}})); same = [r for r in P.load(f) if r[0] == "ncaab" and r[2:5] == first[2:5]]; self.assertEqual([r[5] for r in same], [9.])

    def test_early_total_rule_uses_our_number_alone(self):
        c = {"sport": "nba", "data_quality_badge": "good", "movement": {"total_open": 220.}, "proj": {"total": 223.}, "markets": []}; seen = []; real = price_watch.rows; price_watch.rows = lambda m: seen.append(1) or []
        try:
            c["markets"] = [{"market": "total"}]; price_watch.find_early(c); self.assertEqual(seen, []); price_watch.find_early({**c, "past_lines": {"total": -1.5}}); self.assertEqual(seen, [1])
        finally: price_watch.rows = real

    def test_box_scores_mix_into_the_football_rating(self):
        import pandas as pd
        from models import college_rating as C
        g = pd.DataFrame([dict(gid=str(i), season=2026, day=f"2026-09-{i+1:02d}", start=pd.Timestamp(f"2026-09-{i+1:02d}", tz="UTC"), h="1", a="2", hs=20., as_=20., neutral=False) for i in range(8)])
        row = lambda i, t, y, fd: dict(game_id=i, team_id=t, totalYards=y, firstDowns=fd, thirdDownEff="6-14", totalPenaltiesYards="5-40", completionAttempts="18/30", rushingAttempts=35)
        box = pd.DataFrame([r for i in range(7) for r in (row(i, 1, 480, 25), row(i, 2, 280, 15))]); d = C.deserved(g, box); self.assertGreater(d.hs[0] - d.as_[0], 15); self.assertEqual((d.hs[7], d.as_[7]), (20., 20.))      # level score, one-sided play; no box score, real score
        a = C.CollegeRating("ncaaf", g, "2026-10-01"); m0, t0 = a.predict("1", "2"); q = C.CollegeRating("ncaaf", d, "2026-10-01"); m1, t1 = q.predict("1", "2"); m, t = C.add_box(a, g, box, "2026-10-01", None).predict("1", "2")
        self.assertGreater(m, m0); self.assertAlmostEqual(m, .65 * m0 + .35 * m1, 6); self.assertAlmostEqual(t, .65 * t0 + .35 * t1, 6); self.assertIn("ncaaf_box", C.load_state())

if __name__ == "__main__": unittest.main()
