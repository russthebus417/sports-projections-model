"""Offline tests for price availability, source times, scoring and the frozen study."""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import early_record as E
import early_study
from data import multibook_free

T0 = datetime(2026, 12, 30, 12, tzinfo=timezone.utc)
START = T0 + timedelta(hours=30)


def card(minutes, total=None, ours=230., spread=None, margin=0., eid="1", sport="nba", **k):
    at = (T0 + timedelta(minutes=minutes)).isoformat()
    def market(kind, line):
        a = line if kind == "total" or line is None else -line
        books = [{"book": b, "a": {"line": a, "price": p}, "b": {"line": line, "price": -115}}
                 for b, p in (("X", -112), ("Y", -105))] if line is not None else []
        return {"market": kind, "consensus": {"line": line}, "books": books}
    markets = [market("total", total), market("spread", spread)]
    return {"sport": sport, "event_id": eid, "start_utc": START.isoformat(), "snapshot_captured_at": at,
            "odds_check": {"at": at, "id": eid, "empty": [m["market"] for m in markets if not m["books"]]},
            "away": {"abbr": "AWY"}, "home": {"abbr": "HOM"}, "proj": {"total": ours, "margin_home": margin},
            "movement": {"total_open": total}, "markets": markets, **k}


def run(s, *cards):
    for c in cards:
        E.update(s, {"slate": [c]}, [], E.when(c["snapshot_captured_at"]))
    return s


def end(s, sport="nba"):
    return E.update(s, {"recent": [card(0, sport=sport, result={"home_score":120,"away_score":110})]}, [],
                    START + timedelta(hours=3))


class Study(unittest.TestCase):
    def test_same_event_and_market(self):
        for blank in (card(0, eid="2"), card(0, odds_check=None), card(0, carried_snapshot=True),
                      card(-240), card(0, odds_check={"at":T0.isoformat(), "id":"1", "empty":["spread"]})):
            s = run({}, blank, card(20, 220))
            self.assertFalse(s["games"]["nba:1"]["first"]["total"]["fresh"])
        s = run({}, card(0), card(10, 220))
        f = s["games"]["nba:1"]["first"]["total"]
        self.assertTrue(f["fresh"])
        self.assertEqual((f["price"], f["book"], f["opposite"]), (-105, "Y", -115))
        # Cached card is not a second observation.
        log = []
        E.update(s, {}, [{"games": [card(10, 220)]}], T0+timedelta(hours=2), log)
        self.assertFalse(log)
        self.assertNotIn("follow", s["games"]["nba:1"])

    def test_line_is_one_a_book_offers(self):
        def split(minutes, a, b, ours):
            c = card(minutes, (a + b) / 2, ours=ours)
            for q, n in zip(c["markets"][0]["books"], (a, b)):
                q["a"]["line"] = q["b"]["line"] = n
            return c
        for ours, line in ((230., 221), (210., 220)):      # a tie goes to the line closer to our number
            f = run({}, card(0), split(10, 220, 221, ours))["games"]["nba:1"]["first"]["total"]
            self.assertEqual((f["line"], f["fresh"], f["eligible"]), (line, True, True))
        x = E.look(split(10, 220, 220, 230.), "total")
        self.assertIn("p_high", x)
        self.assertNotIn("p_high", E.look(split(10, 220, 221, 230.), "total"), "one book is not a closing price")

    def test_log_keeps_only_changes(self):
        s, log = {}, []
        for c in (card(0), card(10), card(20, 220), card(30, 220), card(40, 220.5), card(50, 220)):
            E.update(s, {"slate": [c]}, [], E.when(c["snapshot_captured_at"]), log)
        self.assertEqual([r["total"].get("line") for r in log if "total" in r], [None, 220, 220.5, 220])
        self.assertEqual(s["games"]["nba:1"]["last"]["total"]["t"], (T0 + timedelta(minutes=50)).isoformat())
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "2026-12-29.jsonl").write_text("a\n"); (Path(d) / "2026-12-30.jsonl").write_text("b\n")
            E.pack(Path(d), "2026-12-30")
            self.assertEqual(sorted(p.name for p in Path(d).iterdir()), ["2026-12-29.jsonl.gz", "2026-12-30.jsonl"])

    def test_snapshots(self):
        s = run({}, card(0), card(60, 222), card(600, 222.5), card(1500, 223),
                card(1710, 223), card(1752, 223), card(1805, 260))
        g = s["games"]["nba:1"]
        self.assertEqual(set(g["at"]), {"24","6","2","1"})
        self.assertEqual(g["at"]["24"]["total"]["left"], 20)
        self.assertEqual(g["at"]["24"]["total"]["book"], "Y")
        self.assertEqual(g["last"]["total"]["line"], 223)
        self.assertEqual(g["follow"]["total"]["first_unavailable"]["minutes"], 540)
        r = end(s)["record"]["nba:total:fresh"]
        self.assertEqual((r["w"], r["toward"]), (1,1))
        self.assertAlmostEqual(r["units"], 100/105, places=4)
        self.assertFalse(s["results"]["nba:total:fresh"]["nba:1"]["available"])

    def test_original_side_next_and_close(self):
        second = card(27, 222, ours=216)
        second["markets"][0]["books"].pop()
        s = run({}, card(0), card(10, 222), second, card(80, 224), card(1790, 225))
        h = s["games"]["nba:1"]["follow"]["total"]
        self.assertEqual((h["next"]["minutes"],h["next"]["price"]), (17, -112))
        self.assertEqual(h["first_unavailable"]["minutes"], 70)
        row = end(s)["results"]["nba:total:fresh"]["nba:1"]
        self.assertTrue(row["available"])
        self.assertFalse(row["same_price"])
        self.assertGreater(row["cv"], row["next_cv"])
        self.assertGreater(row["next_cv"], 0)
        self.assertAlmostEqual(row["next_profit"], 100/112)

    def test_prices_and_coverage(self):
        bad = card(10, 222)
        bad["markets"][0]["books"] = []
        expensive = card(10, 222)
        for q in expensive["markets"][0]["books"]:
            q["a"]["price"] = -120
        for x in (bad, expensive, card(10, 222, movement={"total_open":215}), card(10, 226)):
            s = end(run({}, card(0), x))
            self.assertFalse(s["record"])
            self.assertIn("total", s["games"]["nba:1"]["first"])
        self.assertIn("nba:total:unknown", end(run({}, card(10, 222)))["record"])
        for n in (4,5):
            s = run({}, card(0, sport="ncaab"), card(30,227,sport="ncaab",min_games_played=n))
            self.assertEqual(bool(s["watch"]), n == 5)

    def test_spread_and_time(self):
        for margin, last, side in [(7, -4, "HOM"), (-7, 4, "AWY")]:
            s = run({}, card(0,sport="ncaaf"),card(10,spread=0,margin=margin,sport="ncaaf"))
            self.assertEqual(s["watch"][0]["side"],side)
            run(s, card(1790,spread=last,sport="ncaaf"))
            row = end(s,"ncaaf")["results"]["ncaaf:spread:fresh"]["ncaaf:1"]
            self.assertGreater(row["cv"],0)
            self.assertIsNone(row["next_cv"])
        self.assertFalse(run({},card(0,spread=-1.5,sport="nhl"))["games"]["nhl:1"]["first"])

    def test_raw_absence(self):
        event = {"start_time": START.isoformat(), "id":2}
        def parse(**fields):
            return multibook_free.parse_games({"games":[{**event,**fields}]})[0]["odds_check"]
        self.assertIsNone(parse())
        self.assertIn("total",parse(markets={})["empty"])
        self.assertNotIn("total",parse(markets={"68":{"event":{"total":[{"invalid":1}]}}})["empty"])

    def test_archive_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            path, dash = folder/"early_lines.json",folder/"dashboard.json"
            path.write_text('{"games":{"old":{}}}')
            dash.write_text("{}")
            with patch.object(sys,"argv",["early_record","--dashboard",str(dash),"--data-dir",tmp,"--out",str(path)]):
                E.main()
                saved = json.loads(path.read_text())
                self.assertFalse(saved["games"])
                E.main()
                self.assertEqual(saved["since"],E.read(path)["since"])
                self.assertIn("old", E.read(folder/"early_lines_v1.json")["games"])

    def test_pilot_freezes_and_no_repeated_testing(self):
        def sample(i):
            at = (T0+timedelta(days=i)).isoformat()
            return dict(day=at[:10],entry=at,profit=1,cv=.02 + .01*(i%2),next_profit=None,
                        next_cv=None,checked=False,available=False,same_price=False)
        plan = {}
        data = [sample(i) for i in range(100)]
        early_study.evaluate(plan,data,data[-1]["entry"])
        self.assertEqual(plan["required"],100)
        data.extend(sample(i) for i in range(100,201))
        report = early_study.evaluate(plan,data,data[-1]["entry"])
        self.assertEqual(report["phase"],"Promising")
        data.extend(dict(sample(i),cv=-.5) for i in range(201,400))
        self.assertEqual(early_study.evaluate(plan,data,data[-1]["entry"])["final"],report["final"])


if __name__ == "__main__":
    unittest.main()
