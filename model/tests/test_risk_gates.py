"""Offline tests for the stake safety gates and the line-shopping export."""
import unittest
from datetime import datetime, timezone

import dashboard
from data.types import MarketLine
from markets.discrepancy import apply_risk_gates


class RiskGateTests(unittest.TestCase):
    def test_clean_signal_is_unchanged(self):
        self.assertEqual(apply_risk_gates("actionable", 0.0075, 0.58, 0.52, False),
                         ("actionable", 0.0075, None, None))

    def test_degraded_data_is_tracked_but_never_staked(self):
        self.assertEqual(apply_risk_gates("actionable", 0.0075, 0.58, 0.52, True),
                         ("actionable", 0.0, None, "degraded_data"))

    def test_huge_gap_is_quarantined(self):
        for raw, mkt in ((0.7721, 0.5282), (0.30, 0.55)):
            tier, stake, why, _ = apply_risk_gates("strong", 0.01, raw, mkt, False)
            self.assertEqual((tier, stake), ("suspect", 0.0))
            self.assertIn("disagree", why)

    def test_existing_quarantine_is_kept(self):
        self.assertEqual(apply_risk_gates("suspect", 0.0, 0.9, 0.5, False)[0], "suspect")

    def test_book_quotes_orientation(self):
        now = datetime.now(timezone.utc)
        ln = MarketLine(book="draftkings", spread_home=-3.5, spread_home_price=-110, spread_away_price=-105,
                        total=47.5, over_price=-108, under_price=-112, ml_home=-175, ml_away=151,
                        captured_utc=now.isoformat())
        sp = dashboard._book_quotes([ln], "spread", "CHI", now, 60)[0]
        self.assertEqual((sp["a"], sp["b"]), ({"line": 3.5, "price": -105}, {"line": -3.5, "price": -110}))
        tot = dashboard._book_quotes([ln], "total", "CHI", now, 60)[0]
        self.assertEqual((tot["a"]["price"], tot["b"]["price"]), (-108, -112))
        ml = dashboard._book_quotes([ln], "moneyline", "CHI", now, 60)[0]
        self.assertEqual((ml["a"]["price"], ml["b"]["price"]), (151, -175))


if __name__ == "__main__":
    unittest.main()
