"""Offline tests for phone alerts. Nothing is sent."""
import contextlib
import io
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import alerts
import price_watch as pw

NOON = datetime(2026, 12, 25, 17, tzinfo=timezone.utc)
TOPIC = "example-topic-for-tests-only"


def flag(**k):
    return {"matchup": "MIA @ BOS", "market": "moneyline", "side": "BOS", "line": None, "price": -180, "book": "BetMGM", "ev": 0.0411, "others": 3,
            "start_utc": (NOON + timedelta(hours=2)).isoformat(), **k}


class AlertTests(unittest.TestCase):
    def test_text(self):
        m, = alerts.messages([flag()], False, NOON)
        self.assertEqual(m["title"], "BOS to win -180 at BetMGM")
        self.assertIn("MIA @ BOS, Fri 2:00 PM ET. Pays 4.1% more than 3 other books", m["message"])
        self.assertEqual(alerts.pick(flag(market="spread", line=-3.5, price=105)), "BOS -3.5 (+105)")
        self.assertEqual(alerts.pick(flag(market="total", side="over", line=47.5, price=-105)), "Over 47.5 (-105)")

    def test_grouping_quiet_hours_and_started_games(self):
        self.assertEqual(len(alerts.messages([flag()] * 3, False, NOON)), 3)
        many = alerts.messages([flag()] * 5, True, NOON)
        self.assertEqual([m["title"] for m in many], ["Alerts are on", "5 plays to look at"])
        night = NOON.replace(hour=5)
        self.assertEqual((alerts.messages([flag()], False, night)[0]["priority"], alerts.messages([flag()], False, NOON)[0]["priority"]), (2, 4))
        self.assertEqual(alerts.messages([flag(start_utc=NOON.isoformat())], False, NOON), [])

    def run_main(self, topic, code=200):
        with tempfile.TemporaryDirectory() as td:
            box = Path(td) / "o.json"; box.write_text(json.dumps({"flags": [], "welcome": True})); out = io.StringIO()
            with mock.patch.dict(os.environ, {"NTFY_TOPIC": topic}), mock.patch.object(alerts.requests, "post", return_value=mock.Mock(status_code=code, text=topic)) as post, \
                 mock.patch.object(alerts.time, "sleep"), contextlib.redirect_stdout(out):
                alerts.main(["--outbox", str(box)])
            return post, out.getvalue()

    def test_topic_stays_private(self):
        for code in (200, 429, 403):
            post, text = self.run_main(TOPIC, code)
            self.assertNotIn(TOPIC, text); self.assertNotIn(TOPIC, post.call_args.args[0])
        post, text = self.run_main("short"); post.assert_not_called(); self.assertNotIn("short", text)
        self.run_main("")[0].assert_not_called()

    def test_each_flag_goes_out_once(self):
        now = datetime.now(timezone.utc)
        book = lambda n, a, b: {"book": n, "a": {"line": 3.5, "price": a}, "b": {"line": -3.5, "price": b}, "stale": False}
        d = {"slate": [{"sport": "nfl", "event_id": "1", "away": {"abbr": "GB"}, "home": {"abbr": "CHI"}, "start_utc": (now + timedelta(hours=2)).isoformat(),
                        "markets": [{"market": "spread", "side_labels": {"a": "GB", "b": "CHI"}, "books": [book("X", -110, -110), book("Y", -110, -110), book("Z", -125, 105)]}]}]}
        with tempfile.TemporaryDirectory() as td:
            td = Path(td); src, box = td / "d.json", td / "out.json"; seen = []
            src.write_text(json.dumps(d))
            for on in ("true", "true", "", "true"):
                with mock.patch.dict(os.environ, {"ALERTS_ON": on}):
                    pw.main(["--dashboard", str(src), "--data-dir", str(td / "data"), "--outbox", str(box)])
                b = json.loads(box.read_text()); seen.append((len(b["flags"]), b["welcome"]))
        self.assertEqual(seen, [(1, True), (0, False), (0, False), (0, True)])


if __name__ == "__main__":
    unittest.main()
