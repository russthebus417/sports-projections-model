"""Test additive dashboard injury-report export without contacting any feeds."""
import unittest
from dashboard import _injury_report


class InjuryReportExportTests(unittest.TestCase):
    def test_missing_vs_empty(self):
        self.assertIsNone(_injury_report({}))
        self.assertEqual(_injury_report({"injuries": {}}), [])

    def test_actual_entries_preserve_status_and_source(self):
        ctx = {"injuries": {"PHI": [{"player": "Player One", "status": "Doubtful", "position": "G", "detail": "Ankle", "source": "espn", "date": "2026-12-26", "comment": "not exported"}, {"player": None}], "BOS": None}}
        self.assertEqual(_injury_report(ctx), [{"team": "PHI", "player": "Player One", "status": "Doubtful", "position": "G", "detail": "Ankle", "source": "espn", "date": "2026-12-26"}])


if __name__ == "__main__":
    unittest.main()
