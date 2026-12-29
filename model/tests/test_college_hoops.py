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

    def test_walk_forward_mismatch_ablation(self):
        from research.cbb_mismatch_study import walk, summarize
        rows=walk(self.full,None)
        self.assertGreater(len(rows),0)
        self.assertTrue(np.allclose(rows.full-rows.half,rows.gap*.5))
        self.assertTrue(np.allclose(rows.full-rows.none,rows.gap))
        day=rows.day.iloc[-1]; changed=self.full.copy()
        changed.loc[changed.day>=day,["hs","xh"]]+=100
        other=walk(changed,None)
        self.assertTrue(np.allclose(rows.full,other.full))
        self.assertEqual(summarize(rows)["n"],len(rows))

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

    def test_every_player_has_a_worth(self):
        p = self.players(); gone = p[~((p["p"] == "a") & (p["gid"].astype(int) >= 5))]; v = K.values(gone, "2026-12-20")["1"]
        self.assertEqual((v["a"][2], v["b"][2], v["a"][0]), (3, 0, "Al Ace")); full = K.values(p, "2026-12-20")["1"]["a"]; self.assertGreater(full[1], v["a"][1]); self.assertGreater(v["a"][1], 2 * v["b"][1])
        self.assertGreater(K.values(p, "2026-12-20", {"b": ["1", 12., 0.]})["1"]["b"][1], K.values(p, "2026-12-20")["1"]["b"][1])      # last season's play helps too
        out = K.absent(K.sat_out(gone, "2026-12-20"), {"1": v}); self.assertEqual([q for q, *_ in out["1"]], ["a"]); self.assertAlmostEqual(out["1"][0][2] * K.MARGIN[6], K.LONG * K.SAT[3] * v["a"][1] + K.LAST * dict((q, w) for q, _, w in K.sat_out(gone, "2026-12-20").get("1", [])).get("a", 0), 1)
        r = K.HoopsRating(self.full, "2027-01-20", out=out); r.values = {"1": v}; m, t = r.predict("1", "2"); mp, start, tp = r.why("1", "2")
        self.assertAlmostEqual(start + sum(x for _, x in tp), t, 1); self.assertAlmostEqual(dict(tp)["missing_home"], -K.THIN * K.SAT[3] * v["a"][1], 6); self.assertLess(m, self.r.predict("1", "2")[0])

    def test_who_has_been_playing_lately(self):
        rows = [dict(gid=str(i), p=p, t="1", min=m, v=v, day=f"2026-12-{i + 1:02d}", name=n) for i in range(8) for p, m, v, n in (("a", 10. if i < 5 else 30., 8. if i < 5 else 24., "Al Ace"), ("b", 30. if i < 5 else 10., 6. if i < 5 else 2., "Bo Role"), ("c", 30., 9., "Cy Role"))]
        moves = K.shifts(pd.DataFrame(rows), "2026-12-20"); self.assertGreater(moves["1"]["a"][1], 0); self.assertGreater(moves["1"]["b"][1], 0); self.assertAlmostEqual(sum(v[2] for v in moves["1"].values()), 0, 2)
        self.assertEqual(K.shifts(pd.DataFrame(rows), "2026-12-05"), {})      # too few games
        r = K.HoopsRating(self.full, "2027-01-20"); r.moves = moves; gain = r.shift("1"); self.assertGreater(gain, 0); self.assertAlmostEqual(r.predict("1", "2")[0] - self.r.predict("1", "2")[0], gain); self.assertAlmostEqual(dict(r.why("1", "2")[0])["minutes_home"], gain); self.assertAlmostEqual(r.pieces("2", "1")["minutes"], -gain)
        self.assertIn("has played", r.shifted("1")); self.assertLess(r.shift("1", {"a"}), gain); r.moves = {"1": {"z": ["Zed", 9., .3]}}; self.assertEqual(r.shift("1"), K.SHIFT_CAP)
        r.moves = moves; C.drop_reported(r, {"home": {"abbr": "T1", "id": "1"}, "away": {"abbr": "T2", "id": "2"}}, [{"team": "T1", "player": "Al Ace", "status": "Out"}]); self.assertNotIn("a", r.moves["1"])

    def test_reports_use_his_own_rating_and_only_add_what_is_left(self):
        from models import college_availability as V
        now = datetime(2027, 1, 20, 12, tzinfo=timezone.utc); g = {"home": {"abbr": "T1", "id": "1"}, "away": {"abbr": "T2", "id": "2"}}; row = {"team": "T1", "player": "Al Ace", "status": "Out", "date": "2027-01-20T06:00:00+00:00"}
        go = lambda **k: V.apply("ncaab", g, 5., 150., [{**row, **k}], {}, now)
        m, t, a = go(player_value=[8., 0]); self.assertAlmostEqual(m, 5 - 8 * K.REPORTED, 2); self.assertAlmostEqual(t, 150 - 8 * K.REPORTED_TOTAL, 2); self.assertIn("his own rating", a["players"][0]["reason"])
        m, _, a = go(player_value=[8., 2], already_in_rating=True); self.assertAlmostEqual(m, 5 - 8 * K.LONG * (1 - K.SAT[2]), 2); self.assertIn("missed the last 2 games", a["players"][0]["reason"])
        self.assertEqual(go(player_value=[8., 2], already_in_rating=True, status="Questionable")[0], 5.)

    def test_card_adds_up_and_counts_a_player_once(self):
        now = datetime(2027, 1, 20, 12, tzinfo=timezone.utc); side = lambda i: {"id": i, "abbr": f"T{i}", "name": f"Team {i}", "short": f"Team {i}", "record": "5-5", "rank": None, "colors": ["111111", "222222"], "score": None}
        g = {"id": "9", "start": now + timedelta(hours=5), "home": side("1"), "away": side("2"), "neutral": False, "note": "", "status": "STATUS_SCHEDULED", "final": False, "detail": ""}
        r = K.HoopsRating(self.full, "2027-01-20", out={"1": [("a", "Al Ace", 6.0)]}); r.version = "college_hoops_v1"
        c = C.build("ncaab", g, [], None, r, None, now); self.assertEqual(c["model_version"], "college_hoops_v1"); self.assertAlmostEqual(sum(v for _, v in c["how"]["pieces"]), c["proj"]["margin_home"], 2)
        self.assertIn(["missing_home", round(-6 * K.MARGIN[6], 2)], c["how"]["pieces"]); self.assertEqual(c["how"]["notes"]["missing_home"]["text"], "Al Ace (sat last game)."); self.assertLess(abs(dict(c["how"]["pieces"]).get("other", 0)), .25)
        t = c["how"]["total"]; self.assertAlmostEqual(t["start"] + sum(v for _, v in t["pieces"]), c["proj"]["total"], 2); self.assertLess(abs(dict(t["pieces"]).get("other", 0)), .05); self.assertTrue(any("Al Ace sat out Team 1's last game" in d for d in c["drivers"]))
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

    def test_days_ahead(self):
        r = K.HoopsRating(self.full, "2026-12-27"); r.tired = {"1"}; later = r.on("2027-01-02"); self.assertEqual((later.tired, later.early, r.early, r.tired), (set(), False, True, {"1"})); self.assertAlmostEqual(r.home_points - later.home_points, K.MARGIN[3])
        self.assertAlmostEqual(later.features("1", "2")[0][3], 0.); self.assertEqual(r.on("2026-12-30").home_points, r.home_points)
        now = datetime(2026, 12, 27, 15, tzinfo=timezone.utc); r.version = "college_hoops_v1"; seen = []; side = lambda i: {"id": i, "abbr": f"T{i}", "name": f"Team {i}", "short": f"Team {i}", "record": "", "rank": None, "colors": ["111111", "222222"], "score": None}
        from data.types import MarketLine
        def board(sport, day): seen.append(day); return [{"id": f"g{day.day}", "start": datetime(day.year, day.month, day.day, 23, tzinfo=timezone.utc), "home": side("1"), "away": side("24"), "neutral": False, "note": "", "status": "STATUS_SCHEDULED", "final": False, "detail": ""}]
        ln = lambda b: MarketLine(book=b, total=140.5, over_price=-110, under_price=-110, open_total=140.5, captured_utc=now.isoformat())
        was = C.scoreboard, C.odds, C.match; C.scoreboard, C.odds, C.match = board, lambda s, d: ["x"], lambda g, e: ([ln("DraftKings"), ln("FanDuel"), ln("BetMGM")], 1)
        try: out = C.look_ahead(r, now.date(), now, {}); again = C.look_ahead(r, now.date(), now + timedelta(minutes=5), out)
        finally: C.scoreboard, C.odds, C.match = was
        self.assertEqual((len(out["games"]), len(seen), again), (6, 6, None)); self.assertEqual(out["games"][0]["movement"]["total_open"], 140.5); self.assertEqual(out["games"][0]["data_quality_badge"], "degraded")
        ledger = {}; dash = {"slate": [], "recent": []}; P.update(ledger, dash, now, ahead=[{**x, "proj": {"total": 150.0}} for x in out["games"]]); self.assertEqual(len(ledger["early"]), 6); b = ledger["early"][0]; self.assertEqual((b["held"], b["why"], b["side"], b["line"]), (True, "untested", "over", 140.5))
        self.assertEqual(b["coverage_warning"], "no verified player availability report")
        earned = {"kinds": {"early:ncaab": {"status": "on", "avg": .02}}}
        P.update(earned, dash, now, ahead=[{**x, "proj": {"total": 150.0}} for x in out["games"]])
        self.assertTrue(all(b["held"] for b in earned["early"]))
        self.assertIsNone(P.find_early({**out["games"][0], "proj": {"total": 150.0}, "data_quality_reasons": ["only a few games to judge Team 1 by", "no verified player availability report"]}))
        P.update(ledger, dash, now, ahead=[{**x, "proj": {"total": 150.0}} for x in out["games"]]); self.assertEqual(len(ledger["early"]), 6)      # once per game
        self.assertEqual(P.summary({**ledger, "updated_at": now.isoformat()})["aside"]["latest"][0]["ours"], 150.0)

    def test_becomes_a_play_only_when_earned(self):
        k = lambda s, v: {"early:ncaab": {"status": s, "avg": v}}; self.assertTrue(P.earned(k("on", .015), "early:ncaab")); self.assertFalse(P.earned(k("on", .004), "early:ncaab")); self.assertFalse(P.earned(k("learning", .05), "early:ncaab")); self.assertFalse(P.earned(k("paused", .05), "early:ncaab")); self.assertFalse(P.earned({"price:soccer": {"status": "on", "avg": .05}}, "price:soccer")); self.assertFalse(P.earned(None, "early:ncaab"))


if __name__ == "__main__":
    unittest.main()
