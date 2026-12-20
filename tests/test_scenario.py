import tempfile
import unittest

from tracking import STRESS_SCENARIOS, stress_test_portfolio


class ScenarioSimulatorTests(unittest.TestCase):
    def test_reproducible_beta_shock(self):
        pos = [{"symbol": "AAPL", "market_value": 1000.0}, {"symbol": "SPY", "market_value": 1000.0}]
        r = stress_test_portfolio(pos, -10.0, betas={"AAPL": 1.2, "SPY": 1.0})
        self.assertEqual(r["total_before"], 2000.0)
        self.assertEqual(r["total_after"], 1780.0)
        self.assertEqual(r["portfolio_impact_pct"], -11.0)

    def test_named_scenarios_are_reproducible_and_documented(self):
        pos = [{"symbol": "AAPL", "market_value": 1000.0, "sector": "Technology"},
               {"symbol": "JPM", "market_value": 500.0, "sector": "Finance"}]
        betas = {"AAPL": 1.2, "JPM": 0.9}
        for key in STRESS_SCENARIOS:
            a = stress_test_portfolio(pos, betas=betas, scenario=key)
            b = stress_test_portfolio(pos, betas=betas, scenario=key)
            self.assertEqual(a, b)
            self.assertEqual(a["scenario"]["key"], key)
            self.assertTrue(a["scenario"]["rationale"])
            self.assertEqual(len(a["positions"]), 2)

    def test_sector_tilt_and_empty_portfolio(self):
        pos = [{"symbol": "AAPL", "market_value": 1000.0, "sector": "Technology"}]
        rot = stress_test_portfolio(pos, betas={"AAPL": 1.0}, scenario="sector_rotation")
        self.assertEqual(rot["market_shock_pct"], 0.0)
        self.assertLess(rot["portfolio_impact_pct"], -5.0)
        empty = stress_test_portfolio([], scenario="index_gap")
        self.assertEqual(empty["total_before"], 0.0)
        self.assertEqual(empty["portfolio_impact_pct"], 0.0)
        self.assertIsNone(empty["worst_position"])
        with self.assertRaises(ValueError):
            stress_test_portfolio(pos, scenario="nope")


class StressRouteTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        from app import create_app
        from market import MarketEngine
        self.app = create_app(db_path=tmp.name, market=MarketEngine(mode="simulated"),
                              start_live=False, auth_required=False)
        self.client = self.app.test_client()

    def test_route_all_scenarios_and_validation(self):
        d = self.client.get("/api/paper-trades/stress").get_json()
        self.assertEqual(set(d["scenarios"]), set(STRESS_SCENARIOS))
        self.assertEqual(
            self.client.get("/api/paper-trades/stress?scenario=vol_spike")
            .get_json()["scenarios"].keys(), {"vol_spike"})
        self.assertEqual(
            self.client.get("/api/paper-trades/stress?scenario=nope").status_code, 400)


if __name__ == "__main__":
    unittest.main()
