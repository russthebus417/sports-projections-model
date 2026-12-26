"""Offline tests for the automatic price-watch ledger."""
import copy
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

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

    def test_early_totals_are_logged_once_and_graded_apart(self):
        led = pw.update({"bets": []}, self.early(), NOW)
        led = pw.update(led, self.early(line=234.0), NOW + timedelta(minutes=30))
        self.assertEqual([b["line"] for b in led["early"]], [233.5])
        pw.update(led, self.early(result={"home_score": 110, "away_score": 112}, where="recent"), NOW + timedelta(days=1))
        s = pw.summary(led)
        self.assertEqual((s["early"]["w"], s["early"]["graded"], s["all"]["graded"], s["latest"]), (1, 1, 0, []))
        self.assertEqual((s["early"]["latest"][0]["open"], s["early"]["latest"][0]["status"]), (233.5, "W"))
        self.assertEqual(pw.summary({"bets": [], "updated_at": "x"})["early"]["graded"], 0)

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


if __name__ == "__main__":
    unittest.main()

