import unittest

from nifty_context import build_indian_market_context


class TestNiftyContext(unittest.TestCase):
    def test_empty_data_marks_unavailable(self):
        ctx = build_indian_market_context("NIFTY", "2026-12-31", "30m")
        self.assertEqual(ctx["status"], "UNAVAILABLE")
        self.assertEqual(ctx["option_chain"]["status"], "UNAVAILABLE")
        self.assertEqual(ctx["india_vix"]["status"], "UNAVAILABLE")

    def test_stale_data_marks_stale(self):
        ctx = build_indian_market_context(
            "BANKNIFTY",
            "2026-12-31",
            "15m",
            india_vix=14.2,
            is_stale=True,
        )
        self.assertEqual(ctx["status"], "STALE")
        self.assertEqual(ctx["symbol"], "BANKNIFTY")

    def test_valid_data_returns_ok_with_units_and_source(self):
        ctx = build_indian_market_context(
            "NIFTY",
            "2026-12-31",
            "30m",
            option_chain={"pcr": 1.12, "max_oi_strike": 26000},
            india_vix=13.5,
            advance_decline_ratio=1.4,
            events=[{"title": "RBI Policy", "source": "nse", "source_ts": "2026-12-26T05:00:00Z"}],
            portfolio_risk={"net_delta": 0.25, "max_loss_inr": 5000},
            source="upstox",
            source_ts="2026-12-26T05:00:00Z",
        )
        self.assertEqual(ctx["status"], "OK")
        self.assertEqual(ctx["source"], "upstox")
        self.assertEqual(ctx["india_vix"]["units"], "index")
        self.assertEqual(ctx["events"]["status"], "OK")
        self.assertEqual(ctx["portfolio_risk"]["status"], "OK")


if __name__ == "__main__":
    unittest.main()
