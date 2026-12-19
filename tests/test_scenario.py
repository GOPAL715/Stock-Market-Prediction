import unittest

from tracking import stress_test_portfolio


class ScenarioSimulatorTests(unittest.TestCase):
    def test_reproducible_beta_shock(self):
        pos = [{"symbol": "AAPL", "market_value": 1000.0}, {"symbol": "SPY", "market_value": 1000.0}]
        r = stress_test_portfolio(pos, -10.0, betas={"AAPL": 1.2, "SPY": 1.0})
        self.assertEqual(r["total_before"], 2000.0)
        self.assertEqual(r["total_after"], 1780.0)
        self.assertEqual(r["portfolio_impact_pct"], -11.0)


if __name__ == "__main__":
    unittest.main()
