import tempfile
import unittest

from app import create_app
from db import Store
from market import MarketEngine


class TestFundamentalAlerts(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.db_path = f.name
        self.pe = {"value": 20.0}

        def fake_fund(sc):
            return {s: {"market_cap": 1e11, "pe_ratio": self.pe["value"],
                        "dividend_yield": 0.5, "target_mean": 9999.0}
                    for s in sc}

        self.app = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                              auth_required=False, fundamentals_fetcher=fake_fund)
        self.client = self.app.test_client()

    def test_pe_crossing_fires_once(self):
        self.client.post("/api/fundamentals/refresh?market=ALL")  # pe=20 cached
        res = self.client.post("/api/fundamental-alerts", json={
            "symbol": "AAPL", "metric": "pe", "threshold": 25, "direction": "above"})
        self.assertEqual(res.status_code, 201, res.get_json())
        self.assertEqual(res.get_json()["last_value"], 20.0)
        fn = self.app.config["CHECK_FUNDAMENTAL_ALERTS"]
        self.pe["value"] = 30.0
        self.client.post("/api/fundamentals/refresh?market=ALL")  # pe=30 cached
        self.assertTrue(fn(force=True))
        notes = Store(self.db_path).notifications(0)
        self.assertEqual([n["kind"] for n in notes], ["fundamental_alert"])
        fn(force=True)  # inactive now -> no duplicate
        self.assertEqual(len(Store(self.db_path).notifications(0)), 1)

    def test_validation_and_delete(self):
        self.assertEqual(self.client.post("/api/fundamental-alerts", json={
            "symbol": "NOPE", "metric": "pe", "threshold": 1,
            "direction": "above"}).status_code, 400)
        self.assertEqual(self.client.post("/api/fundamental-alerts", json={
            "symbol": "AAPL", "metric": "nope", "threshold": 1,
            "direction": "above"}).status_code, 400)
        row = self.client.post("/api/fundamental-alerts", json={
            "symbol": "AAPL", "metric": "pe", "threshold": 25,
            "direction": "above"}).get_json()
        self.assertEqual(self.client.delete(
            f"/api/fundamental-alerts/{row['id']}").status_code, 200)
        self.assertEqual(self.client.delete(
            "/api/fundamental-alerts/9999").status_code, 404)


if __name__ == "__main__":
    unittest.main()
