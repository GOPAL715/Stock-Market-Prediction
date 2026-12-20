import unittest

from market import MarketEngine
from tracking import breadth_advance_decline, market_breadth


class MarketBreadthTests(unittest.TestCase):
    def test_breadth_fixture(self):
        market = MarketEngine(mode="simulated")
        res = breadth_advance_decline(market, symbols=["AAPL", "MSFT", "GOOG"])
        self.assertEqual(res["total"], 3)
        self.assertEqual(res["advancers"] + res["decliners"] + res["unchanged"], 3)

    def test_legacy_market_breadth_keeps_ui_keys(self):
        market = MarketEngine(mode="simulated")
        res = market_breadth(market, symbols=["AAPL", "MSFT", "GOOG"])
        for key in ("symbols", "pct_above_sma50", "pct_above_sma200",
                    "pct_sma50_above_sma200", "pct_advancers_today", "avg_rsi_14"):
            self.assertIn(key, res)


if __name__ == "__main__":
    unittest.main()
