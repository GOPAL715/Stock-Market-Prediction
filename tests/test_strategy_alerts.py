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


class TestOIAlerts(unittest.TestCase):
    def test_oi_alert_fires_on_batch_change(self):
        import time as _time

        state = {"oi": 1000}

        def fake_chain2(sc, expiry=None):
            return {"AAPL": {"expiry": "2026-12-18", "expiries": ["2026-12-18"],
                             "current_price": 340.0, "max_pain_strike": 340.0,
                             "calls": [{"strike": 340.0, "open_interest": state["oi"],
                                        "implied_volatility_pct": 30.0}],
                             "puts": [{"strike": 340.0, "open_interest": 500,
                                       "implied_volatility_pct": 31.0}]}}

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        client = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                            auth_required=False,
                            options_chain_fetcher=fake_chain2).test_client()
        client.post("/api/stocks/AAPL/options/chain/refresh")  # batch 1: OI 1000
        res = client.post("/api/oi-alerts", json={
            "symbol": "AAPL", "strike": 340, "kind": "call",
            "direction": "above", "threshold_pct": 20})
        self.assertEqual(res.status_code, 201, res.get_data(as_text=True)[:200])
        self.assertEqual(client.post("/api/oi-alerts", json={
            "symbol": "NOPE", "threshold_pct": 10}).status_code, 400)
        self.assertEqual(client.post("/api/oi-alerts", json={
            "symbol": "AAPL", "threshold_pct": -5}).status_code, 400)
        _time.sleep(1.2)
        state["oi"] = 1600  # +60% on the watched strike
        client.post("/api/stocks/AAPL/options/chain/refresh")  # batch 2
        rows = client.get("/api/oi-alerts").get_json()  # evaluates + fires
        self.assertEqual(len(rows), 1)
        self.assertIsNotNone(rows[0]["triggered_at"])
        notes = client.get("/api/notifications").get_json()
        self.assertIn("oi_alert", [n["kind"] for n in notes["notifications"]])
        # No re-fire for the same batch.
        client.get("/api/oi-alerts")
        notes2 = client.get("/api/notifications").get_json()
        fired = [n for n in notes2["notifications"] if n["kind"] == "oi_alert"]
        self.assertEqual(len(fired), 1)
        self.assertEqual(client.delete(
            f"/api/oi-alerts/{rows[0]['id']}").status_code, 200)


if __name__ == "__main__":
    unittest.main()
