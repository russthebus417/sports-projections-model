import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock
import ahead

NOW = datetime(2026, 12, 27, 18, tzinfo=timezone.utc); TODAY = date(2026, 12, 27)


class Ahead(unittest.TestCase):
    def test_waits_between_checks_but_not_across_days(self):
        saved = {"date": "2026-12-27", "checked_at": (NOW - timedelta(minutes=5)).isoformat()}
        self.assertFalse(ahead.due(saved, TODAY, NOW)); self.assertTrue(ahead.due(saved, date(2026, 12, 28), NOW)); self.assertTrue(ahead.due({}, TODAY, NOW))

    def test_uses_its_own_database_and_never_carries_plays(self):
        card = lambda i, s, d: {"sport": s, "event_id": i, "start_utc": f"{d}T23:00:00+00:00", "proj": {"total": 44.0}, "alerts": [1], "suspects": [1], "top_tier": "strong", "line_history": [1]}
        cons = []
        def collect(sport, day, store, con, **k):
            cons.append(con); self.assertFalse(store)
            if sport == "nhl": raise RuntimeError("feed down")
            return {"game_results": []}
        saved = {"games": [card("old", "nhl", "2026-12-28"), card("gone", "nba", "2026-12-28"), card("past", "nhl", "2026-12-27")]}
        with mock.patch.object(ahead.run, "collect", collect), mock.patch.object(ahead.dashboard, "build_dashboard", lambda *a, **k: {"slate": [card("1", "nfl", "2026-12-28"), {**card("2", "nfl", "2026-12-28"), "proj": {}}]}):
            out = ahead.build(TODAY, NOW, saved)
        self.assertEqual([c["event_id"] for c in out["games"]], ["1", "old"])      # a failed feed keeps its last forecast; a finished or dropped game goes
        c = out["games"][0]; self.assertEqual((c["alerts"], c["suspects"], c["top_tier"], c["ahead"]), ([], [], "none", True)); self.assertNotIn("line_history", c)
        self.assertEqual(len({id(x) for x in cons}), 1); self.assertEqual(sum(1 for _ in cons), 7 + 2 * 3)

    def test_short_check_only_in_the_hours_lines_go_up(self):
        at = lambda h, m=0: datetime(2026, 12, 27, h, m, tzinfo=timezone.utc)      # Eastern is five hours behind
        self.assertTrue(ahead.quick(at(20).isoformat(), at(20, 9), 8)); self.assertFalse(ahead.quick(at(20).isoformat(), at(20, 5), 8)); self.assertFalse(ahead.quick(at(18).isoformat(), at(18, 30), 8)); self.assertFalse(ahead.quick(None, at(20), 8))

    def test_short_check_touches_tomorrows_nba_games_only(self):
        card = lambda i, s, d: {"sport": s, "event_id": i, "start_utc": f"{d}T23:00:00+00:00", "proj": {"total": 220.0}, "snapshot_captured_at": "old"}; asked = []
        def collect(sport, day, *a, **k): asked.append((sport, day.isoformat())); return {"game_results": []}
        saved = {"date": "2026-12-27", "checked_at": "2026-12-27T17:50:00+00:00", "games": [card("t", "nba", "2026-12-28"), card("gone", "nba", "2026-12-28"), card("later", "nba", "2026-12-29"), card("f", "nfl", "2026-12-28")]}
        with mock.patch.object(ahead.run, "collect", collect), mock.patch.object(ahead.dashboard, "build_dashboard", lambda *a, **k: {"slate": [card("t", "nba", "2026-12-28")]}):
            out = ahead.build(TODAY, NOW, saved, ahead.QUICK)
        self.assertEqual(asked, [("nba", "2026-12-28")]); seen = {c["event_id"]: c["snapshot_captured_at"] for c in out["games"]}
        self.assertEqual(set(seen), {"t", "later", "f"}); self.assertEqual((seen["later"], seen["f"]), ("old", "old")); self.assertNotEqual(seen["t"], "old")
        self.assertEqual(out["checked_at"], saved["checked_at"])      # so the full check still comes round on time
        self.assertEqual(out["quick_at"], NOW.isoformat(timespec="seconds"))


if __name__ == "__main__":
    unittest.main()
