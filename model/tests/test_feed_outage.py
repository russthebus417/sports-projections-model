"""One feed going down must not stop the whole update."""
import json
import os
import sqlite3
import tempfile
import time
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import automation_cycle
import config
import run
from data import http
from data.types import Game, TeamSide


class Reply:
    def __init__(self, code, content=b"{}"):
        self.status_code, self.content = code, content

    def raise_for_status(self):
        pass

    def json(self):
        return json.loads(self.content)


class FeedOutageTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        for p in (mock.patch.object(config, "CACHE_DIR", Path(self.td.name)), mock.patch.object(http.time, "sleep")):
            p.start(); self.addCleanup(p.stop)

    def get(self, reply, **k):
        with mock.patch.object(http._session, "get", return_value=reply):
            return http.get("https://x.test/a", cache_seconds=1, **k)

    def age(self, hours):
        f, = Path(self.td.name).glob("*.cache")
        t = time.time() - hours * 3600
        os.utime(f, (t, t))

    def test_saved_copy_only_when_allowed_and_recent(self):
        self.assertEqual(self.get(Reply(200, b'{"v": 1}')), {"v": 1})
        self.age(5)
        self.assertEqual(self.get(Reply(502), stale_seconds=36 * 3600), {"v": 1})
        with self.assertRaises(http.FetchError):
            self.get(Reply(502))
        self.age(40)
        with self.assertRaises(http.FetchError):
            self.get(Reply(502), stale_seconds=36 * 3600)

    def test_broken_reply_does_not_replace_saved_copy(self):
        self.get(Reply(200, b'{"v": 1}')); self.age(5)
        self.assertEqual(self.get(Reply(200, b"<html>"), stale_seconds=36 * 3600), {"v": 1})

    def test_ratings_outage_gives_no_projection_not_a_crash(self):
        g = Game(sport="nba", event_id="1", home=TeamSide("LAL", "LAL", "L"), away=TeamSide("PHI", "PHI", "P"),
                 start_utc=datetime.now(timezone.utc) + timedelta(hours=3))
        engine = mock.Mock(); engine.name = "t"; engine.project.side_effect = http.FetchError("502")
        with mock.patch.object(run.espn, "scoreboard", return_value=[g]), mock.patch.object(run.espn, "league_injuries", return_value={}), \
             mock.patch.object(run.espn, "summary", return_value={}), mock.patch.object(run.espn, "summary_injuries", return_value={}), \
             mock.patch.object(run.odds_sources, "attach_multibook", return_value={}), mock.patch.object(run, "get_engine", return_value=engine), \
             mock.patch.object(run, "_live_elo_pred", return_value=(None, 0, 0)):
            r = run.collect("nba", date.today(), False, None)
        self.assertFalse(r["game_results"][0].proj.is_ready)
        self.assertEqual(r["alerts"], [])
        self.assertTrue(r["errors"])

    def test_all_sports_down_keeps_last_published(self):
        out = Path(self.td.name) / "d.json"
        with mock.patch.object(automation_cycle.db, "connect", return_value=sqlite3.connect(":memory:")), \
             mock.patch.object(automation_cycle.run, "_active_drift_sports", return_value=set()), \
             mock.patch.object(automation_cycle.run, "collect", side_effect=http.FetchError("down")), \
             mock.patch.dict(os.environ, {"ODDS_API_KEY": ""}):
            with self.assertRaisesRegex(RuntimeError, "Every sport failed"):
                automation_cycle.cycle(out, None)
        self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
