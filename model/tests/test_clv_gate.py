"""Kinds of plays are judged at the closing price: losers pause, stay recorded, and can come back."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import clv_gate as C
import price_watch
import props

T0 = datetime(2027, 1, 1, 0, 30, tzinfo=timezone.utc)
days = lambda n, v, first=1: [(f"2027-01-{first + d:02d}", v + (.01 if i % 2 else -.01)) for d in range(n) for i in range(20)]


def play(**kw):
    return {"player": "P", "stat": "pts", "side": "over", "line": 20.5, "price": 100, "entry": (T0 - timedelta(hours=5)).isoformat(),
            "close": {"at": (T0 - timedelta(minutes=5)).isoformat(), "line": 20.5, "p": .5}, "status": "W", **kw}


class GateTest(unittest.TestCase):
    def test_rule(self):
        self.assertEqual(C.judge(days(4, -.05))["status"], "learning")          # 80 plays: too soon, however bad
        self.assertEqual(C.judge(days(6, -.05))["status"], "learning")          # 120 plays, but only six days
        self.assertEqual(C.judge(days(7, -.02))["status"], "paused")
        for v in (.02, 0.0): self.assertEqual(C.judge(days(7, v))["status"], "on")
        back = C.judge(days(7, -.02) + days(7, .02, 8))
        self.assertEqual((back["status"], C.judge(days(7, -.02) + days(4, .02, 8))["status"]), ("on", "paused"))

    def test_value_at_the_close(self):
        a = C.alphas(); v = lambda **kw: C.prop_value("nba", play(**kw), T0.isoformat(), a); close = play()["close"]
        self.assertAlmostEqual(v(), 0); self.assertAlmostEqual(v(price=110), .05)
        self.assertGreater(v(close={**close, "line": 21.5}), .05)               # the line went up after we took the over
        self.assertLess(v(close={**close, "line": 21.5}, side="under"), -.05)
        self.assertIsNone(v(close={**close, "at": (T0 - timedelta(hours=3)).isoformat()}))
        g = {"sport": "nfl", "market": "spread", "side": "BUF", "line": 3.5, "price": -110, "flagged_at": play()["entry"], "start_utc": T0.isoformat(),
             "close": {"line": 2.5, "p": .5, "captured_at": close["at"]}}
        self.assertGreater(C.game_value(g), C.game_value({**g, "close": {**g["close"], "line": 3.5}}))
        self.assertGreater(C.game_value({**g, "market": "total", "side": "under", "line": 45.5, "close": {**g["close"], "line": 44.5}}), 0)
        self.assertLess(C.game_value({**g, "market": "total", "side": "over", "line": 45.5, "close": {**g["close"], "line": 44.5}}), 0)

    def test_paused_props_are_hidden_recorded_and_left_out_of_the_record(self):
        saved = {"kinds": {"nba:pts": {"status": "paused"}}}
        pick = lambda stat: {"player": stat, "stat": stat, "side": "over", "line": 5.5, "price": 100, "ours": .6, "market": .5}
        found = {"top": {"nba:1": [pick("pts"), pick("reb")]}}
        props.hold_back(found, saved)
        self.assertEqual([[t["stat"] for t in found[k]["nba:1"]] for k in ("top", "held")], [["reb"], ["pts"]])
        g = {"start": T0.isoformat()}
        props.track_prop_prices(g, {}, found["top"]["nba:1"], T0 - timedelta(hours=2), None, found["held"]["nba:1"])
        g["final"] = {"pts": {"pts": 3}, "reb": {"reb": 9}}
        props.grade_posted(saved, "nba:1", g, "nba")
        self.assertEqual([t["stat"] for t in saved["posted"]["nba:1"]["plays"]], ["reb"]); self.assertEqual(saved["paused_plays"]["nba:1"]["plays"][0]["status"], "L")
        self.assertEqual((saved["posted_record"]["nba"]["w"], saved["posted_record"]["nba"]["l"]), (1, 0))
        self.assertEqual(saved["held_record"]["nba:pts"]["l"], 1)

    def test_paused_prices_are_not_shown_or_alerted(self):
        b = {"sport": "nba", "matchup": "A @ B", "start_utc": T0.isoformat(), "market": "total", "side": "over", "k": "a", "line": 5, "price": 100, "status": "open", "close": None, "flagged_at": T0.isoformat(), "book": "X", "ev": .02}
        s = price_watch.summary({"bets": [b, {**b, "held": True}], "updated_at": "x"})
        self.assertEqual((s["open"], len(s["latest"])), (1, 1))


if __name__ == "__main__":
    unittest.main()
