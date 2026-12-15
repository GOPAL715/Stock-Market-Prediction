import tempfile
import unittest

from app import create_app
from db import Store
from market import MarketEngine


class TestFormulaAlerts(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.db_path = f.name
        self.market = MarketEngine()
        self.app = create_app(db_path=f.name, market=self.market, start_live=False,
                              auth_required=False)
        self.client = self.app.test_client()

    def test_create_validation_and_seeding(self):
        last = self.market.closes("AAPL")[-1]
        res = self.client.post("/api/formula-alerts", json={
            "symbol": "AAPL", "formula": f"close - {last + 10:.2f}"})
        self.assertEqual(res.status_code, 201, res.get_json())
        self.assertAlmostEqual(res.get_json()["last_value"], -10.0, places=1)
        self.assertTrue(res.get_json()["active"])
        self.assertEqual(self.client.post("/api/formula-alerts", json={
            "symbol": "AAPL", "formula": "bogus > 1"}).status_code, 400)
        self.assertEqual(self.client.post("/api/formula-alerts", json={
            "symbol": "NOPE", "formula": "close > 1"}).status_code, 400)
        self.assertEqual(self.client.post("/api/formula-alerts", json={
            "symbol": "AAPL", "formula": ""}).status_code, 400)

    def test_crossing_fires_once(self):
        last = self.market.closes("AAPL")[-1]
        self.client.post("/api/formula-alerts", json={
            "symbol": "AAPL", "formula": f"close - {last + 10:.2f}"})
        # Push the last close up so the formula crosses above 0.
        self.market._closes["AAPL"][-1] = last + 50
        fn = self.app.config["CHECK_FORMULA_ALERTS"]
        self.assertTrue(fn(force=True))
        notes = [n for n in Store(self.db_path).notifications(0)
                 if n["kind"] == "formula_alert"]
        self.assertEqual(len(notes), 1)
        self.assertIn("AAPL", notes[0]["title"])
        fn(force=True)  # inactive now -> no duplicate
        notes = [n for n in Store(self.db_path).notifications(0)
                 if n["kind"] == "formula_alert"]
        self.assertEqual(len(notes), 1)

    def test_list_and_delete(self):
        row = self.client.post("/api/formula-alerts", json={
            "symbol": "AAPL", "formula": "close - sma(close, 50)"}).get_json()
        rows = self.client.get("/api/formula-alerts").get_json()
        self.assertEqual(len(rows), 1)
        self.assertEqual(self.client.delete(
            "/api/formula-alerts/9999").status_code, 404)
        self.assertEqual(self.client.delete(
            f"/api/formula-alerts/{row['id']}").status_code, 200)
        self.assertEqual(self.client.get("/api/formula-alerts").get_json(), [])


if __name__ == "__main__":
    unittest.main()
