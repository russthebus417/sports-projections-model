"""python -m tests.test_cbb_line_teacher"""
import copy, json, math, unittest
from datetime import datetime, timedelta, timezone
import pandas as pd
import cbb_line_teacher as T

NOW = datetime(2027, 1, 5, 20, tzinfo=timezone.utc)
MODEL = {"intercept": 0., "weights": {}, "replayed": {}}
def card(i="9", start=NOW + timedelta(hours=3), seen=NOW - timedelta(minutes=10), line=-4., margin=6., pastl=1., **k):
    return {"sport": "ncaab", "event_id": i, "team_ids": {"home": "1", "away": "2"}, "home": {"abbr": "H"}, "away": {"abbr": "A"}, "neutral": False, "start_utc": start.isoformat(), "snapshot_captured_at": seen.isoformat(), "result": None,
            "proj": {"margin_home": margin}, "past_lines": {"margin": pastl}, "markets": [{"market": "spread", "consensus": {"line": line}}], **k}
finals = lambda *r: pd.DataFrame(r, columns=["gid", "h", "a", "hs", "as_"])

class Test(unittest.TestCase):
    def test_numbers_and_line_sign(self):
        g = T.record({}, [card()], {"9": 1.5}, [], MODEL, NOW)["games"]["9"]["first"]
        self.assertEqual((g["live"], g["own"], g["test_no_books"], g["test"], g["line"]), (6., 5., 6.5, 6.5, 4.))
    def test_tonights_line_never_changes_the_test(self):
        past = [["ncaab", str(i), "2026-12-%02d" % (1 + i % 28), "1" if i % 2 else "3", "2" if i % 3 else "4", 2., 0., None] for i in range(90)]; m = {**MODEL, "replayed": {str(i): .5 for i in range(90)}}
        a, b = (T.record({}, [card(line=v)], {"9": 1.}, past + [["ncaab", "ncaab:9", "2027-01-05", "1", "2", v, 0., None]], m, NOW)["games"]["9"]["first"] for v in (-4., 20.))
        self.assertEqual((a["test"], a["test_no_books"]), (b["test"], b["test_no_books"])); self.assertNotEqual(a["test"], a["test_no_books"])
    def test_past_gaps_are_measured_from_the_tests_number(self):
        r = T.own_rows([["ncaab", "ncaab:5", "2026-12-01", "1", "2", 3., 1., None], ["ncaab", "6", "2026-12-01", "1", "2", 3., 1., None], ["nba", "5", "2026-12-01", "1", "2", 3., 1., None]], {"5": 1.25})
        self.assertEqual([x[5] for x in r], [1.75])
    def test_first_forecast_is_locked_and_nothing_changes_after_tip(self):
        l = T.record({}, [card()], {"9": 1.}, [], MODEL, NOW); first = copy.deepcopy(l["games"]["9"]["first"]); T.record(l, [card(margin=9., seen=NOW)], {"9": 2.}, [], MODEL, NOW + timedelta(hours=1))
        self.assertEqual(l["games"]["9"]["first"], first); self.assertEqual(l["games"]["9"]["last"]["live"], 9.); kept = copy.deepcopy(l["games"])
        T.record(l, [card(margin=30.), card("10")], {"9": 5., "10": 1.}, [], MODEL, NOW + timedelta(hours=4)); self.assertEqual(l["games"], kept)
    def test_stale_or_carried_cards_are_skipped(self):
        for c in (card(seen=NOW - timedelta(hours=5)), card(carried_snapshot=True), card(sport="nba"), card(margin=math.nan)): self.assertEqual(T.record({}, [c], {"9": 1.}, [], MODEL, NOW)["games"], {})
    def test_only_the_same_teams_settle_it(self):
        l = T.record({}, [card()], {"9": 1.}, [], MODEL, NOW); T.grade(l, finals(("9", "2", "1", 70, 60))); self.assertIsNone(l["games"]["9"]["result"])
        T.grade(l, finals(("9", "1", "2", 70, 60))); self.assertEqual(l["games"]["9"]["result"], [70, 60]); T.grade(l, finals(("9", "1", "2", 1, 2))); self.assertEqual(l["games"]["9"]["result"], [70, 60])
    def test_summary_waits_for_enough_games(self):
        l = T.record({}, [card()], {"9": 1.}, [], MODEL, NOW); s = T.summary(l); self.assertEqual((s["recorded"], s["first"]["games"], s["status"]), (1, 0, "collecting"))
        T.grade(l, finals(("9", "1", "2", 70, 60))); s = T.summary(l); self.assertEqual((s["first"]["rmse"]["live"], s["first"]["rmse"]["line"], s["status"]), (4., 6., "collecting")); json.dumps(s, allow_nan=False)
        big = {"games": {str(i): {**copy.deepcopy(l["games"]["9"]), "day": f"d{i % 40}"} for i in range(400)}}
        for g in big["games"].values(): g["first"]["test"] = 9.
        self.assertEqual(T.summary(big)["status"], "ready to review: better")
        for g in big["games"].values(): g["first"]["test"] = 2.
        self.assertEqual(T.summary(big)["status"], "ready to review: not shown to be better")
    def test_a_missing_input_counts_as_ordinary(self):
        m = {"intercept": 1., "weights": {"p": [2., 3.]}}; self.assertEqual(T.adjust({"p": 4.}, m), 3.); self.assertEqual(T.adjust({"p": math.nan}, m), 1.); self.assertEqual(T.adjust({}, m), 1.)
    def test_model_uses_known_inputs_and_no_line(self):
        from tests.test_college_hoops import season
        from models import college_hoops as K
        g, box, _ = season(); box = box.assign(fgm=26., drb=25.); r = K.HoopsRating(K.enrich(g, box), "2027-01-20"); m = json.loads(T.MODEL.read_text())
        x = T.features(r, "1", "2", False, "2027-01-20", K.season_stats(g, box, "2027-01-20"), None, {"m": {"0": -5.}}, T.last_played(g, "2027-01-20")); self.assertEqual(set(x), set(m["weights"])); self.assertTrue(math.isfinite(T.adjust(x, m)))

if __name__ == "__main__": unittest.main()
