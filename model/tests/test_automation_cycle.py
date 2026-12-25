import unittest
from datetime import datetime, timedelta, timezone
from automation_cycle import preserve_previous, remove_started_signals, safe_export

class AutomationCycleTests(unittest.TestCase):
    def test_carry_forward_without_new_signals(self):
        now = datetime.now(timezone.utc)
        old = {"meta": {"date": "2026-12-25", "generated_at_et": now.isoformat()},
               "slate": [{"sport": "nba", "event_id": "a", "proj":{"total":220},
                           "start_utc":(now+timedelta(hours=2)).isoformat(),"alerts":[{}]}]}
        new = {"meta":{"date":"2026-12-25"}, "slate":[{"sport":"nba","event_id":"a","proj":{},"status":"STATUS_SCHEDULED"}],
               "consolidated_discrepancies":[{"sport":"nba","event_id":"a"}]}
        result = remove_started_signals(preserve_previous(new, old, now), now)
        self.assertEqual(result["slate"][0]["proj"]["total"],220)
        self.assertTrue(result["slate"][0]["carried_snapshot"])
        self.assertEqual(result["slate"][0]["data_quality_badge"],"stale")
        self.assertEqual(result["consolidated_discrepancies"],[])
    def test_started_signal_removed(self):
        now = datetime.now(timezone.utc)
        d={"meta":{}, "slate":[{"sport":"nfl","event_id":"a","start_utc":(now-timedelta(hours=1)).isoformat(),"alerts":[{}]}],
           "consolidated_discrepancies":[{"sport":"nfl","event_id":"a"}]}
        self.assertEqual(remove_started_signals(d,now)["consolidated_discrepancies"],[])
    def test_clean_export(self):
        self.assertIsNone(safe_export(float("nan")))
        self.assertNotIn("example-secret",safe_export("https://test.com?apiKey=example-secret"))
if __name__=="__main__":
    unittest.main()
