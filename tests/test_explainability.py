import unittest

from market import MarketEngine
from prediction import explain_forecast


class ForecastExplainabilityTests(unittest.TestCase):
    def test_attribution_sums_to_predicted_delta(self):
        market = MarketEngine(mode="simulated")
        closes = [c for _, c in market.dated_closes("AAPL")]
        exp = explain_forecast("AAPL", closes, horizon_days=30)
        total = sum(exp["contributions_pct"].values())
        self.assertAlmostEqual(total, exp["predicted_change_pct"], places=3)


if __name__ == "__main__":
    unittest.main()
