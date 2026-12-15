import tempfile
import unittest

from app import create_app
from market import MarketEngine


class TestStrategyAlerts(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.db_path = f.name
        self.client = create_app(db_path=f.name, market=MarketEngine(),
                                 start_live=False, auth_required=False).test_client()

    def test_create_seeds_and_lists(self):
        res = self.client.post("/api/strategy-alerts", json={
            "symbol": "AAPL", "entry": "close > sma(close, 5)",
            "exit": "close < sma(close, 5)"})
        self.assertEqual(res.status_code, 201, res.get_data(as_text=True)[:200])
        row = res.get_json()
        self.assertEqual(row["symbol"], "AAPL")
        self.assertIsNotNone(row["last_trade_date"])  # seeded at creation
        rows = self.client.get("/api/strategy-alerts").get_json()
        self.assertEqual(len(rows), 1)
        # Delete works; second delete 404s.
        self.assertEqual(self.client.delete(
            f"/api/strategy-alerts/{row['id']}").status_code, 200)
        self.assertEqual(self.client.get("/api/strategy-alerts").get_json(), [])
        self.assertEqual(self.client.delete(
            f"/api/strategy-alerts/{row['id']}").status_code, 404)

    def test_validation(self):
        self.assertEqual(self.client.post("/api/strategy-alerts", json={
            "symbol": "NOPE", "entry": "close > 1"}).status_code, 400)
        self.assertEqual(self.client.post("/api/strategy-alerts", json={
            "symbol": "AAPL", "entry": ""}).status_code, 400)
        self.assertEqual(self.client.post("/api/strategy-alerts", json={
            "symbol": "AAPL", "entry": "bogus > 1"}).status_code, 400)

    def test_fires_notification_on_new_trade(self):
        # Seed an alert whose last recorded trade is ancient: the next
        # evaluation must fire once and advance last_trade_date.
        app = create_app(db_path=self.db_path, market=MarketEngine(),
                         start_live=False, auth_required=False)
        from db import Store
        store = Store(self.db_path)
        store.create_strategy_alert(
            0, "AAPL", "close > sma(close, 5)", "close < sma(close, 5)",
            last_signal="buy", last_trade_date="1900-01-01")
        client = app.test_client()
        rows = client.get("/api/strategy-alerts").get_json()
        self.assertEqual(len(rows), 1)
        self.assertGreater(rows[0]["last_trade_date"], "1900-01-01")
        self.assertIsNotNone(rows[0]["triggered_at"])
        notes = client.get("/api/notifications").get_json()
        kinds = [n["kind"] for n in notes["notifications"]]
        self.assertIn("strategy_alert", kinds)
        # Second evaluation does not re-fire for the same trade.
        client.get("/api/strategy-alerts")
        notes2 = client.get("/api/notifications").get_json()
        fired = [n for n in notes2["notifications"] if n["kind"] == "strategy_alert"]
        self.assertEqual(len(fired), 1)


if __name__ == "__main__":
    unittest.main()
