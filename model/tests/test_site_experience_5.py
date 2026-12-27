import copy
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pregame_archive
import soccer
import team_pages as T
from tests.test_soccer import _sample_standings


class SiteExperience5Test(unittest.TestCase):
    def test_soccer_keeps_each_competition_and_summarizes_domestic_league(self):
        now = datetime(2026, 12, 26, tzinfo=timezone.utc)
        epl = soccer.parse_standings(_sample_standings(), soccer.LEAGUE_BY_SLUG["eng.1"])
        ucl = copy.deepcopy(epl)
        for row in ucl.values():
            row.update(record="3-2-1", rank=9, gp=6, points=11)
        summary, pages = soccer.build_club_pages([], {"uefa.champions": ucl, "eng.1": epl}, now)
        comps = pages["teams"]["ARS"]["competitions"]
        self.assertEqual(comps["EPL"]["rank"], 1)
        self.assertEqual(comps["UCL"]["record"], "3-2-1")
        self.assertEqual(next(x for x in summary if x["abbr"] == "ARS")["league_code"], "EPL")

    def test_extra_players_include_referenced_players_with_dated_logs(self):
        rows = []
        for i in range(1, 5):
            rows.append(dict(player_id=1, name="Patrick Kane", team="CHI", when=f"2026-11-{i:02d}", pos="R",
                             toi_min=18, shots_on_goal=3, points=1, goals=0, assists=1,
                             game_date_iso=f"2026-11-{i:02d}", opp="SEA", ha=1, pf=3, pa=2, gid=str(i)))
        rows.append(dict(player_id=2, name="Recent Player", team="CHI", when="2026-12-26", pos="C",
                         toi_min=18, shots_on_goal=2, points=0, goals=0, assists=0,
                         game_date_iso="2026-12-26", opp="SEA", ha=1, pf=3, pa=2, gid="9"))
        t = pd.DataFrame(rows)
        regular = T.players("nhl", t)
        self.assertNotIn("Patrick Kane", [p["name"] for p in regular.get("CHI", [])])
        dash = {"slate": [{"sport": "nhl", "away": {"abbr": "CHI"}, "home": {"abbr": "SEA"},
                           "injury_report": [{"team": "CHI", "player": "Patrick Kane", "status": "Out"}]}]}
        extra = T.extra_players("nhl", t, regular, dash, {}, {})
        self.assertEqual([p["name"] for p in extra["CHI"]], ["Patrick Kane"])
        self.assertEqual(extra["CHI"][0]["games"][-1][0], "2026-11-04")

    def test_archive_keeps_only_pregame_analysis(self):
        now = datetime(2026, 12, 27, 12, tzinfo=timezone.utc)
        g = {"sport": "nba", "event_id": "1", "start_utc": (now + timedelta(hours=1)).isoformat(),
             "snapshot_captured_at": now.isoformat(), "away": {"abbr": "AAA"}, "home": {"abbr": "BBB"},
             "proj": {"margin_home": 2, "total": 220, "home_win_prob": .55}, "drivers": ["Saved note"], "markets": []}
        saved = pregame_archive.update({}, [{"slate": [g]}], now)
        self.assertEqual(saved["games"]["nba:1"]["drivers"], ["Saved note"])
        later = copy.deepcopy(g)
        later.update(snapshot_captured_at=(now + timedelta(hours=3)).isoformat(), drivers=["After the game"],
                     result={"home_score": 110, "away_score": 100})
        after = pregame_archive.update(saved, [{"slate": [later]}], now + timedelta(hours=3))
        self.assertEqual(after, saved)
        trimmed = {k: g[k] for k in ("sport", "event_id", "start_utc", "snapshot_captured_at", "away", "home", "proj")}
        trimmed["result"] = {"home_score": 110, "away_score": 100}
        self.assertEqual(pregame_archive.update(saved, [{"recent": [trimmed]}], now + timedelta(hours=3)), saved)
        self.assertEqual(pregame_archive.update(saved, [], now + timedelta(days=15))["games"], {})

    def test_archive_command_persists_previous_dashboard(self):
        now = datetime.now(timezone.utc)
        g = {"sport": "nhl", "event_id": "2", "start_utc": (now - timedelta(minutes=5)).isoformat(),
             "snapshot_captured_at": (now - timedelta(minutes=20)).isoformat(),
             "away": {"abbr": "AAA"}, "home": {"abbr": "BBB"}, "proj": {"total": 6}, "drivers": ["Before"]}
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "previous.json").write_text(json.dumps({"slate": [g]}))
            (d / "current.json").write_text(json.dumps({"slate": []}))
            pregame_archive.main(["--dashboard", str(d / "current.json"), "--previous", str(d / "previous.json"),
                                  "--out-dir", str(d / "archive")])
            out = json.loads((d / "archive" / "nhl.json").read_text())
            self.assertEqual(out["games"]["nhl:2"]["drivers"], ["Before"])
        workflow = (Path(__file__).resolve().parents[2] / ".github/workflows/free-projections.yml").read_text()
        self.assertIn("model/pregame_archive.py", workflow)
        self.assertIn("pregame_analysis", next(line for line in workflow.splitlines() if 'git -C "$dest" add -A' in line))


if __name__ == "__main__":
    unittest.main()
