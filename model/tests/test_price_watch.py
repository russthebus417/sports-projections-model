"""Offline tests for the automatic price-watch ledger."""
import copy
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import price_watch as pw

NOW = datetime(2026, 12, 25, 17, 0, tzinfo=timezone.utc)


def book(name, a, b, line=-3.5, stale=False):
    return {"book": name, "a": {"line": -line, "price": a}, "b": {"line": line, "price": b}, "stale": stale}


FAIR = [book("X", -110, -110), book("Y", -110, -110)]


def dash(books, hours=2, result=None, market="spread", where="slate"):
    labels = {"a": "over", "b": "under"} if market == "total" else {"a": "GB", "b": "CHI"}
    g = {"sport": "nfl", "event_id": "1", "away": {"abbr": "GB"}, "home": {"abbr": "CHI"}, "result": result,
         "start_utc": (NOW + timedelta(hours=hours)).isoformat(), "markets": [{"market": market, "side_labels": labels, "books": books}]}
    return {"slate": [], "recent": [], where: [g]}


class PriceWatchTests(unittest.TestCase):
    def flag(self, books=None, **k):
        return pw.update({"bets": []}, dash(books or [*FAIR, book("Z", -125, 105)], **k), NOW)

    def test_rule(self):
        b = self.flag()["bets"]
        self.assertEqual([(x["side"], x["price"], x["book"], x["line"], x["ev"]) for x in b], [("CHI", 105, "Z", -3.5, 0.025)])
        for bad in ([*FAIR, book("Z", -110, -110)], [FAIR[0], book("Z", -125, 105)], [*FAIR, book("Z", -125, 105, -2.5)],
                    [*FAIR, book("Z", -125, 105, stale=True)], [*FAIR, book("Z", -140, 125)]):
            self.assertEqual(self.flag(bad)["bets"], [])
        self.assertEqual(self.flag(hours=-1)["bets"], [])

    def test_first_price_is_kept_and_close_updates(self):
        led = self.flag()
        led = pw.update(led, dash([book("X", 120, -140), book("Y", 120, -140), book("Z", 118, -135)]), NOW + timedelta(hours=1))
        self.assertEqual((len(led["bets"]), led["bets"][0]["price"]), (1, 105))
        self.assertGreater(led["bets"][0]["close"]["p"], 0.55)
        self.assertTrue(pw.beat_close(led["bets"][0]))
        frozen = copy.deepcopy(led["bets"][0]["close"])
        pw.update(led, dash([book("X", -300, 240), book("Y", -300, 240)]), NOW + timedelta(hours=3))   # after the start
        self.assertEqual(led["bets"][0]["close"], frozen)

    def test_grading(self):
        cases = [("spread", "b", -3.5, 24, 20, "W"), ("spread", "b", -4, 24, 20, "P"), ("spread", "a", 3.5, 24, 20, "L"), ("spread", "a", 4.5, 24, 20, "W"),
                 ("moneyline", "a", None, 24, 20, "L"), ("moneyline", "b", None, 24, 20, "W"), ("total", "a", 43.5, 24, 20, "W"), ("total", "b", 43.5, 24, 20, "L"), ("total", "b", 44, 24, 20, "P")]
        for m, k, line, h, a, want in cases:
            self.assertEqual(pw.grade({"market": m, "k": k, "line": line}, {"result": {"home_score": h, "away_score": a}}), want, (m, k, line))

    def test_soccer_draw_is_not_an_away_win_or_push(self):
        game={"sport":"soccer","result":{"home_score":1,"away_score":1}}
        for k, want in (("a","L"),("b","L"),("d","W")):
            self.assertEqual(pw.grade({"market":"moneyline","k":k,"line":None},game),want)
        p={"margin":0,"spread":0,"total":2,"total_line":2,"win":.3,"market_win":.3,
           "model3":[.3,.4,.3],"market3":[.3,.25,.45]}
        g={"sport":"soccer","result":{"home":1,"away":1},"first":p}
        r=pw.game_metrics([g],"first")["winner"]
        self.assertEqual((r["w"],r["l"],r["n"]),(1,0,1))
        self.assertAlmostEqual(r["model_error"],.27)
        self.assertAlmostEqual(r["market_error"],.4275)
        p.pop("market3")
        self.assertEqual(pw.game_metrics([g],"first")["winner"]["n"],0)

    def test_settles_from_recent_once_and_reports(self):
        led = self.flag()
        later = NOW + timedelta(days=1)
        d = dash([], result={"home_score": 27, "away_score": 20}, where="recent")
        pw.update(led, d, later); pw.update(led, d, later)
        s = pw.summary(led)
        self.assertEqual((s["open"], s["all"]["w"], s["all"]["units"], s["all"]["roi"]), (0, 1, 1.05, 1.05))
        self.assertEqual(s["by_sport"]["nfl"]["graded"], 1)

    def early(self, ours=228.0, opened=233.5, line=233.5, price=-110, sport="nba", quality="good", **k):
        d = dash([book("X", -110, price, line), book("Y", -110, -120, line - 1)], market="total", **k)
        g = (d["slate"] or d["recent"])[0]
        for q in g["markets"][0]["books"]: q["a"]["line"] = q["b"]["line"]
        g.update(sport=sport, movement={"total_open": opened}, proj={"total": ours}, data_quality_badge=quality)
        return d

    def test_early_totals_need_a_big_gap_and_the_opening_number(self):
        led = pw.update({"bets": []}, self.early(), NOW)
        self.assertEqual([(b["side"], b["line"], b["price"], b["book"], b["open"]) for b in led["early"]], [("under", 233.5, -110, "X", 233.5)])
        self.assertEqual(led["bets"], [])
        self.assertEqual(pw.update({"bets": []}, self.early(ours=239.0), NOW)["early"][0]["side"], "over")
        for bad in (dict(ours=230.0), dict(line=233.0), dict(line=235.0), dict(price=-118), dict(sport="nhl"), dict(quality="degraded"), dict(hours=-1), dict(opened=None)):
            self.assertEqual(pw.update({"bets": []}, self.early(**bad), NOW)["early"], [], bad)

    def test_stopped_early_nba_totals_are_kept_but_never_plays(self):
        old = {"game": "nba:0", "sport": "nba", "matchup": "A @ B", "start_utc": NOW.isoformat(), "status": "L", "line": 220.5, "open": 220.5, "ours": 212.0, "side": "under", "price": -110, "close": None}
        led = pw.update({"bets": [], "early": [old]}, self.early(), NOW); new = led["early"][-1]; s = pw.summary(led)
        self.assertEqual((new["held"], new["why"], new["status"]), (True, "retired", "open")); self.assertEqual((s["early"]["l"], s["early"]["open"], s["kinds"]["early:nba"]["status"]), (1, 0, "retired"))

    @mock.patch.object(pw, "RETIRED", set())
    def test_early_totals_are_logged_once_and_graded_apart(self):
        led = pw.update({"bets": []}, self.early(), NOW)
        led = pw.update(led, self.early(line=234.0), NOW + timedelta(minutes=30))
        self.assertEqual([b["line"] for b in led["early"]], [233.5])
        pw.update(led, self.early(result={"home_score": 110, "away_score": 112}, where="recent"), NOW + timedelta(days=1))
        s = pw.summary(led)
        self.assertEqual((s["early"]["w"], s["early"]["graded"], s["all"]["graded"], s["latest"]), (1, 1, 0, []))
        self.assertEqual((s["early"]["latest"][0]["open"], s["early"]["latest"][0]["status"]), (233.5, "W"))
        self.assertEqual(pw.summary({"bets": [], "updated_at": "x"})["early"]["graded"], 0)

    def windy(self, wind=14.0, roof="open", hours=3, books=None, **k):
        d = dash(books or [book("A", -110, -110, 44.5), book("B", -108, -112, 44.5), book("C", -110, -110, 45), book("D", 100, -120, 45.5)], hours=hours, market="total", **k); g = (d["slate"] or d["recent"])[0]
        g["markets"][0]["consensus"] = {"line": 44.5}; g["line_context"] = {"weather": {"indoor": False, "roof": roof, "wind_speed_10m": wind}}; return d

    def test_windy_unders(self):
        l = pw.update({"bets": []}, self.windy(), NOW); self.assertEqual([(b["side"], b["line"], b["book"], b["price"], b["wind"]) for b in l["wind"]], [("under", 45, "C", -110, 14.0)])      # the best number, but not at -120
        pw.update(l, self.windy(wind=20.0), NOW); self.assertEqual(len(l["wind"]), 1)
        for k in (dict(wind=9.9), dict(roof="retractable"), dict(roof="canopy"), dict(hours=7), dict(wind=None)): self.assertEqual(pw.update({"bets": []}, self.windy(**k), NOW)["wind"], [], k)
        pw.update(l, self.windy(where="recent", hours=-4, result={"home_score": 20, "away_score": 17}), NOW + timedelta(hours=8)); s = pw.summary(l); self.assertEqual((l["wind"][0]["status"], s["wind"]["w"], s["wind"]["latest"][0]["wind"], s["all"]["graded"]), ("W", 1, 14.0, 0)); self.assertNotIn("wind:nfl", l["kinds"])

    def test_windy_unders_stop_if_they_lose(self):
        mk = lambda w, l: [{"status": "W"}] * w + [{"status": "L"}] * l; self.assertFalse(pw.wind_stopped(mk(20, 39))); self.assertTrue(pw.wind_stopped(mk(30, 30))); self.assertFalse(pw.wind_stopped(mk(31, 30)))

    def test_missing_result_is_voided_not_counted(self):
        led = pw.update(self.flag(), {"slate": [], "recent": []}, NOW + timedelta(days=10))
        self.assertEqual((led["bets"][0]["status"], pw.summary(led)["all"]["graded"]), ("void", 0))

    def test_line_moves(self):
        def b(m, k, line, close): return {"market": m, "k": k, "line": line, "price": -110, "close": {"line": close, "p": .5}}
        self.assertTrue(pw.beat_close(b("spread", "b", -2.5, -3.5))); self.assertFalse(pw.beat_close(b("spread", "a", 2.5, 3.5)))
        self.assertTrue(pw.beat_close(b("total", "a", 44.5, 46))); self.assertTrue(pw.beat_close(b("total", "b", 46, 44.5)))
        self.assertFalse(pw.beat_close(b("spread", "b", -3.5, -3.5)))

    def test_lifetime_game_accuracy_and_no_hindsight(self):
        ledger = {"bets": [], "updated_at": NOW.isoformat()}
        d = dash(FAIR)
        g = d["slate"][0]
        g["snapshot_captured_at"] = NOW.isoformat()
        g["proj"] = {"margin_home": 5, "total": 44, "home_win_prob": .6}
        g["markets"][0]["consensus"] = {"line": -3.5}
        pw.update_games(ledger, d, NOW)
        g["snapshot_captured_at"] = (NOW + timedelta(hours=1)).isoformat()
        g["proj"]["margin_home"] = 7
        pw.update_games(ledger, d, NOW + timedelta(hours=1))
        g["snapshot_captured_at"] = (NOW + timedelta(hours=3)).isoformat()
        g["proj"]["margin_home"] = 100
        g["result"] = {"home_score": 24, "away_score": 20}
        pw.update_games(ledger, d, NOW + timedelta(hours=4))
        pw.update_games(ledger, {"slate": [], "recent": []}, NOW + timedelta(days=20))
        r = pw.performance(ledger)["sports"]["nfl"]
        self.assertEqual((r["first"]["spread"]["model_error"], r["last"]["spread"]["model_error"]), (1, 3))
        self.assertEqual(r["last"]["graded"], 1)

    def test_clv_excludes_same_refresh_and_old_observation(self):
        led = self.flag()
        g = dash([book("X",120,-140),book("Y",120,-140),book("Z",118,-135)])
        pw.update(led, g, NOW + timedelta(hours=1, minutes=30))
        pw.update(led, dash([], result={"home_score":27,"away_score":20}, where="recent"), NOW + timedelta(days=1))
        self.assertEqual(pw.closing_metrics(led["bets"])["n"], 1)
        led["bets"][0]["close"]["captured_at"] = NOW.isoformat()
        self.assertEqual(pw.closing_metrics(led["bets"])["n"], 0)

    def test_files(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td); src = td / "d.json"
            d = dash([*FAIR, book("Z", -125, 105)]); d["slate"][0]["start_utc"] = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
            src.write_text(json.dumps(d))
            for _ in range(2):
                pw.main(["--dashboard", str(src), "--data-dir", str(td / "data")])
            self.assertEqual(json.loads(src.read_text())["price_watch"]["open"], 1)
            day, = (td / "data" / "prices").glob("*.json")
            self.assertEqual(len(json.loads(day.read_text())["nfl:1"]["markets"]["spread"]), 3)
            # History grows only when something changes, and keeps the earlier view.
            hist = lambda: json.loads(day.read_text())["nfl:1"]["history"]
            self.assertEqual(len(hist()), 1)
            self.assertEqual(hist()[0]["fair"]["spread"]["line"], -3.5)
            d["slate"][0]["markets"][0]["books"] = [book("X", -110, -110, -5), book("Y", -110, -110, -5)]
            d["slate"][0]["proj"] = {"margin_home": 5.25}; d["slate"][0]["drivers"] = ["OUT: GB Someone (-2pts)", "other"]
            src.write_text(json.dumps(d)); pw.main(["--dashboard", str(src), "--data-dir", str(td / "data")])
            self.assertEqual([h["fair"]["spread"]["line"] for h in hist()], [-3.5, -5])
            self.assertEqual((hist()[1]["model"], hist()[1]["news"]), ({"margin_home": 5.25}, ["OUT: GB Someone (-2pts)"]))
            (td / "data" / "price_watch.json").write_text("{broken")
            with self.assertRaises(ValueError):
                pw.main(["--dashboard", str(src), "--data-dir", str(td / "data")])
            self.assertEqual((td / "data" / "price_watch.json").read_text(), "{broken")



    def test_v2_power_devig_overround_and_book_weights(self):
        # 10.5% overround quote should be rejected by 1.09 cap
        m = {
            "market": "moneyline",
            "side_labels": {"a": "AWY", "b": "HOM"},
            "books": [
                {"book": "DraftKings", "a": {"line": None, "price": -125}, "b": {"line": None, "price": -125}, "stale": False},
                {"book": "Consensus", "a": {"line": None, "price": -110}, "b": {"line": None, "price": -110}, "stale": False},
                {"book": "BetRivers", "a": {"line": None, "price": -108}, "b": {"line": None, "price": -112}, "stale": False},
            ],
        }
        rs = pw.rows(m)
        self.assertEqual([r[0] for r in rs], ["BetRivers"])
        # Power devig on heavy favorite differs from naive multiplicative devig
        pa_pow, pb_pow = pw.devig_power_2way(pw.dec(-300), pw.dec(240))
        self.assertAlmostEqual(pa_pow + pb_pow, 1.0, places=9)
        self.assertGreater(pa_pow, (1 / pw.dec(-300)) / (1 / pw.dec(-300) + 1 / pw.dec(240)))
        # Weighted logit mean favors sharper DraftKings (1.5) over BetMGM (1.0)
        p_w = pw.logit_mean([0.60, 0.50], [pw.book_weight_for("DraftKings"), pw.book_weight_for("BetMGM")])
        self.assertGreater(p_w, pw.logit_mean([0.60, 0.50]))

    def test_v2_half_point_comparison_conservative(self):
        # 1.0-point gap is rejected; 0.5-point gap uses discrete sport distributions
        self.assertIsNone(pw.shift_prob("nba", "spread", -3.5, 0.50, -4.5))
        p_nba = pw.shift_prob("nba", "spread", -3.5, 0.50, -3.0)
        self.assertIsNotNone(p_nba)
        self.assertLess(p_nba, 0.50)
        # NFL key number 3 moves probability more than a non-key half-point
        p_nfl_key = abs(pw.shift_prob("nfl", "spread", 3.0, 0.50, 3.5) - 0.50)
        p_nfl_mid = abs(pw.shift_prob("nfl", "spread", 5.0, 0.50, 5.5) - 0.50)
        self.assertGreater(p_nfl_key, p_nfl_mid)
        # Soccer is not interpolated (exact-line only)
        self.assertIsNone(pw.shift_prob("soccer", "total", 2.5, 0.50, 2.0))

    def test_v2_player_props_separate_record_and_versioning(self):
        now = datetime(2026, 12, 27, 16, 0, tzinfo=timezone.utc)
        start = "2026-12-27T23:00:00+00:00"
        dash = {
            "slate": [{
                "sport": "nba", "event_id": "999", "start_utc": start,
                "away": {"abbr": "BOS"}, "home": {"abbr": "NYK"},
                "status": "STATUS_SCHEDULED", "markets": [], "snapshot_captured_at": now.isoformat(),
            }],
            "recent": [],
        }
        props_board = {
            "generated_at": now.isoformat(),
            "games": {
                "nba:999": {
                    "Jayson Tatum": {
                        "team": "BOS",
                        "stats": {
                            "pts": {
                                "line": 27.5, "p_over": 0.52, "n": 4,
                                "books": [
                                    {"book": "DraftKings", "line": 27.5, "over": -125, "under": 100},
                                    {"book": "FanDuel", "line": 27.5, "over": -125, "under": 100},
                                    {"book": "BetMGM", "line": 27.5, "over": -122, "under": -102},
                                    {"book": "BetRivers", "line": 27.5, "over": -102, "under": -118},
                                ],
                            }
                        },
                    }
                }
            },
        }
        # Existing pw_v1 history must remain untouched
        ledger = {
            "bets": [{
                "game": "nba:111", "sport": "nba", "matchup": "MIA @ BOS", "start_utc": "2026-12-25T19:30:00+00:00",
                "flagged_at": "2026-12-25T16:53:44+00:00", "market": "moneyline", "side": "BOS", "k": "b",
                "price": -180, "ev": 0.04, "line": None, "book": "BetMGM", "p": 0.67, "others": 3,
                "status": "W", "close": {"line": None, "p": 0.66}, "score": "MIA 85, BOS 131",
            }]
        }
        pw.update(ledger, dash, now, props_board=props_board, prop_results={})
        self.assertEqual(len(ledger["bets"]), 1)
        self.assertEqual(len(ledger["prop_bets"]), 1)
        pb = ledger["prop_bets"][0]
        self.assertEqual(pb["book"], "BetRivers")
        self.assertEqual(pb["side"], "over")
        self.assertEqual(pb["rule_version"], pw.RULE_VERSION)
        # Grade prop bet from prop_results without affecting main-line record
        prop_results = {"games": {"nba:999": {"final": {"Jayson Tatum": {"pts": 31}}}}}
        pw.update(ledger, dash, now + timedelta(hours=10), props_board=None, prop_results=prop_results)
        s = pw.summary(ledger)
        self.assertEqual(s["all"]["graded"], 1)
        self.assertEqual(s["by_version"]["pw_v1"]["graded"], 1)
        self.assertEqual(s["props"]["all"]["graded"], 1)
        self.assertEqual(s["props"]["all"]["w"], 1)


if __name__ == "__main__":
    unittest.main()

