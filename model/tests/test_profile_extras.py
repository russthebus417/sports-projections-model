import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import profile_extras as P


def athlete(i, name=None, pos="G"):
    return {"id": str(i), "displayName": name or f"Player {i}", "position": {"abbreviation": pos}, "jersey": str(i)}


def leader(i, value):
    return {"athlete": {"$ref": f"http://sports.core.api.espn.com/v2/sports/basketball/leagues/mens-college-basketball/seasons/2027/athletes/{i}?lang=en"},
            "value": value, "displayValue": str(value)}


def event(completed=True, winners=(True, False)):
    return {"id": "100", "name": "UFC Test", "date": "2026-12-13T02:00Z", "competitions": [{
        "id": "200", "date": "2026-12-13T02:00Z",
        "status": {"period": 2, "type": {"completed": completed}},
        "competitors": [
            {"id": "1", "winner": winners[0], "athlete": {"displayName": "Fighter One"}},
            {"id": "2", "winner": winners[1], "athlete": {"displayName": "Fighter Two"}},
        ]}]}


class ProfileExtrasTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.now = datetime(2026, 12, 27, 17, tzinfo=timezone.utc)
        self.calls = []
        self.fail = False

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, data):
        P.save(self.root / name, data)

    def setup_college(self):
        self.write("teams.json", {"sports": {"ncaab": {"teams": [
            {"abbr": "DUKE", "name": "Duke Blue Devils"}, {"abbr": "KU", "name": "Kansas Jayhawks"}]}}})
        self.write("teams/ncaab.json", {"season": 2027, "teams": {
            "DUKE": {"games": [], "players": []}, "KU": {"games": [], "players": []}}})

    def get(self, url):
        self.calls.append(url)
        if self.fail:
            raise RuntimeError("offline")
        if "/teams?limit=" in url:
            return {"sports": [{"leagues": [{"teams": [
                {"team": {"id": "150", "abbreviation": "DUKE", "displayName": "Duke Blue Devils"}},
                {"team": {"id": "2305", "abbreviation": "KU", "displayName": "Kansas Jayhawks"}}]}]}]}
        if url.endswith("/roster"):
            tid = url.split("/")[-2]
            return {"team": {"id": tid}, "athletes": [athlete(i) for i in range(1, 15)]}
        if url.endswith("/leaders"):
            return {"categories": [{"name": "pointsPerGame", "leaders": [leader(i, 30 - i) for i in range(1, 15)]}]}
        raise AssertionError(url)

    def test_college_priority_cache_and_failure_retention(self):
        self.setup_college()
        original = (self.root / "teams/ncaab.json").read_text()
        dash = {"upcoming": [{"sport": "ncaab", "matchup": "KU @ DUKE"}]}
        dash["upcoming"] = [{"sport": "ncaab", "matchup": "OTHER @ KU"}]
        P.run(self.root, dash, self.now, P.Fetcher(get=self.get), max_tasks=1)
        d = P.load_profiles(self.root, "ncaab")["teams"]
        self.assertEqual(list(d), ["KU"])
        self.assertEqual(len(d["KU"]["players"]), 10)
        self.assertEqual(d["KU"]["players"][0]["stats"], "29 pts")

        P.run(self.root, dash, self.now, P.Fetcher(get=self.get))
        self.assertEqual(set(P.load_profiles(self.root, "ncaab")["teams"]), {"KU", "DUKE"})
        self.calls.clear()
        P.run(self.root, dash, self.now + timedelta(hours=1), P.Fetcher(get=self.get))
        self.assertEqual(self.calls, [])

        self.fail = True
        P.run(self.root, dash, self.now + timedelta(days=4), P.Fetcher(get=self.get))
        after = P.load_profiles(self.root, "ncaab")["teams"]
        self.assertEqual(after["KU"]["players"], d["KU"]["players"])
        self.assertIn("retry_at", after["KU"])
        self.assertEqual((self.root / "teams/ncaab.json").read_text(), original)

    def test_grouped_football_roster_and_missing_leader(self):
        roster = {"team": {"id": "61"}, "athletes": [
            {"position": "offense", "items": [athlete(2, pos="QB")]},
            {"position": "defense", "items": [athlete(3, pos="LB")]}]}

        def get(url):
            if url.endswith("/roster"):
                return roster
            if url.endswith("/leaders"):
                return {"categories": [
                    {"name": "passingYards", "leaders": [leader(1, 2878), leader(2, 380)]},
                    {"name": "totalTackles", "leaders": [leader(3, 77)]}]}
            if url.endswith("/athletes/1"):
                return {**athlete(1, "Season Leader", "QB"), "active": True,
                        "team": {"$ref": "http://sports.core.api.espn.com/v2/sports/football/leagues/college-football/seasons/2026/teams/61"}}
            raise AssertionError(url)

        out = P.build_roster(P.Fetcher(get=get), "ncaaf", "61", {}, 2026)
        self.assertEqual([p["id"] for p in out["players"]], ["1", "3", "2"])
        self.assertEqual(out["players"][0]["stats"], "2878 pass yds")
        with self.assertRaises(ValueError):
            P.check_team(roster, "99")

    def test_soccer_uses_domestic_league_and_includes_goalkeeper(self):
        calls = []

        def get(url):
            calls.append(url)
            rows = []
            for i in range(1, 13):
                a = athlete(i, pos="G" if i == 12 else "F")
                a["defaultLeague"] = {"$ref": "http://sports.core.api.espn.com/v2/sports/soccer/leagues/eng.1?lang=en"}
                a["statistics"] = {"splits": {"categories": [{"stats": [
                    {"name": "appearances", "value": 13 - i},
                    {"name": "totalGoals", "value": 1},
                    {"name": "goalAssists", "value": 0},
                    {"name": "saves", "value": 4}]}]}}
                rows.append(a)
            return {"team": {"id": "359"}, "season": {"year": 2026}, "athletes": rows}

        out = P.build_roster(P.Fetcher(get=get), "soccer", "359", {"league": "uefa.champions"}, None)
        self.assertEqual(out["competition"], "Premier League")
        self.assertIn("/eng.1/", calls[-1])
        self.assertEqual(len(out["players"]), 10)
        self.assertEqual(sum(p["pos"] == "G" for p in out["players"]), 1)

    def test_unranked_soccer_roster_spreads_positions(self):
        rows = [athlete(i, pos="G") for i in range(1, 5)] + [athlete(i, pos=p) for i, p in enumerate(["F", "M", "D"] * 4, 5)]
        players, ranked = P.select_soccer(rows)
        self.assertFalse(ranked)
        self.assertEqual({p["pos"] for p in players}, {"F", "M", "D", "G"})
        self.assertTrue(all("stats" not in p for p in players))

    def test_fights_skip_upcoming_and_preserve_draw_and_no_contest(self):
        self.assertIsNone(P.parse_fight(event(False), "200", "1"))
        f = P.parse_fight(event(), "200", "1", {"result": {"displayName": "KO/TKO"}})
        self.assertEqual((f["date"], f["opponent"], f["result"], f["method"], f["round"]),
                         ("2026-12-12", "Fighter Two", "W", "KO/TKO", 2))
        self.assertEqual(P.parse_fight(event(), "200", "2")["result"], "L")
        self.assertEqual(P.parse_fight(event(winners=(False, False)), "200", "1", {"result": {"name": "draw"}})["result"], "D")
        self.assertEqual(P.parse_fight(event(winners=(False, False)), "200", "1", {"result": {"displayName": "No Contest"}})["result"], "NC")
        self.assertEqual(P.parse_fight(event(winners=(False, False)), "200", "1")["result"], "")

        base = "http://sports.core.api.espn.com/v2/sports/mma/leagues/ufc/events/100"

        def get(url):
            self.calls.append(url)
            if "eventlog" in url:
                return {"events": {"items": [
                    {"played": False, "event": {"$ref": base}, "competition": {"$ref": base + "/competitions/999"}},
                    {"played": True, "event": {"$ref": base}, "competition": {"$ref": base + "/competitions/200"}}]}}
            if url.endswith("/scoreboard/100"):
                return event()
            if url.endswith("/status"):
                return {"result": {"displayName": "Submission"}}
            raise AssertionError(url)

        out = P.build_fights(P.Fetcher(get=get), "1", {})
        self.assertEqual(len(out["fights"]), 1)
        self.calls.clear()
        again = P.build_fights(P.Fetcher(get=get), "1", out)
        self.assertEqual(again, out)
        self.assertEqual(len(self.calls), 1)

    def test_time_budget_stops_requests(self):
        f = P.Fetcher(budget=-1, get=self.get)
        with self.assertRaises(P.OutOfTime):
            f.get("https://example.invalid")
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
