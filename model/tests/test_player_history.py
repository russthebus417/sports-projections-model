"""Offline tests for display-only season player history."""
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import pandas as pd

import player_history
import team_pages as T


def row(pid, name, team, day, minutes=30, fga=10, fta=2, tov=1):
    return dict(player_id=pid, name=name, team=team, when=day, game_date_iso=day, pos="",
                gid="g" + day, min=minutes, pts=12, reb=4, ast=3, fg3m=1, fga=fga, fta=fta, tov=tov)


class PlayerHistoryTest(unittest.TestCase):
    def test_full_season_usage_and_missing_values(self):
        rows = []
        for i in range(25):
            day = (datetime(2026, 11, 1) + pd.Timedelta(days=i)).strftime("%Y-%m-%d")
            rows += [row(1, "One", "TOR", day), row(2, "Two", "TOR", day)]
        rows[-1]["pts"] = float("nan")
        rows.append(row(3, "Did Not Play", "TOR", "2026-11-01", minutes=0))
        h = player_history.build("nba", pd.DataFrame(rows), ["TOR"], {}, 2027, lambda s, a: a)
        t = h["teams"]["TOR"]
        self.assertEqual(len(t["games"]), 25)
        self.assertEqual([p["name"] for p in t["players"]], ["One", "Two"])
        one, two = t["players"]
        self.assertEqual(len(one["rows"]), 25)
        self.assertEqual(one["rows"][0][1 + h["stats"].index("usage")], 50)
        self.assertIsNone(two["rows"][-1][1 + h["stats"].index("pts")])
        json.dumps(h, allow_nan=False)

    def test_traded_player_starts_after_leaving_previous_team(self):
        rows = [
            row(1, "Moved", "BOS", "2026-11-01"),
            row(2, "Other", "TOR", "2026-11-02"),
            row(1, "Moved", "TOR", "2026-11-05"),
            row(2, "Other", "TOR", "2026-11-05"),
        ]
        h = player_history.build("nba", pd.DataFrame(rows), ["TOR", "BOS"], {}, 2027, lambda s, a: a)
        moved = next(p for p in h["teams"]["TOR"]["players"] if p["name"] == "Moved")
        self.assertEqual(h["teams"]["TOR"]["games"][moved["since"]][0], "2026-11-05")
        self.assertNotIn("BOS", [k for k, v in h["teams"].items() if v["players"]])

    def test_history_failure_does_not_change_team_pages(self):
        t = pd.DataFrame([row(1, "One", "TOR", f"2026-12-{d:02d}") for d in (25, 26, 27)])
        now = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)
        with mock.patch.object(T, "results", return_value=[("2026-12-27", "BOS", "TOR", 90, 100, -3, 200, 120, -140)]),              mock.patch.object(T, "player_rows", return_value=t),              mock.patch.object(T.games, "__defaults__", (lambda s, d: {},)):
            base = T.build("nba", ["TOR", "BOS"], {}, {}, {}, now)
            history = {}
            page = T.build("nba", ["TOR", "BOS"], {}, {}, {}, now, history=history)
            self.assertEqual(base, page)
            self.assertIn("nba", history)
            with mock.patch.object(player_history, "build", side_effect=ValueError("bad data")):
                history = {}
                self.assertEqual(base, T.build("nba", ["TOR", "BOS"], {}, {}, {}, now, history=history))
                self.assertEqual(history, {})

    def test_save_writes_separate_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "history" / "nba.json"
            player_history.save(p, {"version": 1})
            player_history.save(p, {"version": 1})
            self.assertEqual(json.loads(p.read_text()), {"version": 1})


if __name__ == "__main__":
    unittest.main()
