import tempfile
import unittest

from alerts import condition_met, distance_pct, enrich
from app import create_app
from db import Store
from market import MarketEngine


class TestAlertLogic(unittest.TestCase):
    def test_condition_met(self):
        self.assertTrue(condition_met("above", 110, 100))
        self.assertTrue(condition_met("above", 100, 100))
        self.assertFalse(condition_met("above", 90, 100))
        self.assertTrue(condition_met("below", 90, 100))
        self.assertFalse(condition_met("below", 110, 100))
        with self.assertRaises(ValueError):
            condition_met("near", 100, 100)

    def test_distance_and_enrich(self):
        quote = {"price": 110.0, "currency": "USD", "country": "US", "name": "Apple Inc."}
        alert = {"condition": "above", "target_price": 100.0, "triggered_at": None}
        out = enrich(alert, quote)
        self.assertEqual(out["distance_pct"], 10.0)
        self.assertEqual(out["status"], "met")
        alert["triggered_at"] = "2026-01-01T00:00:00"
        self.assertEqual(enrich(alert, quote)["status"], "triggered")


class TestAlertStore(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.store = Store(f.name)

    def test_crud_and_trigger(self):
        a = self.store.alert_add("AAPL", "above", 300, "breakout")
        self.assertTrue(a["active"])
        self.store.alert_mark_triggered(a["id"], 301.5)
        a = self.store.alert(a["id"])
        self.assertFalse(a["active"])
        self.assertIsNotNone(a["triggered_at"])
        self.assertEqual(a["triggered_price"], 301.5)
        self.store.alert_reactivate(a["id"])
        a = self.store.alert(a["id"])
        self.assertTrue(a["active"])
        self.assertIsNone(a["triggered_at"])
        self.store.alert_remove(a["id"])
        self.assertIsNone(self.store.alert(a["id"]))


class TestTrailingMigration(unittest.TestCase):
    def test_old_alerts_table_upgraded(self):
        import sqlite3

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        conn = sqlite3.connect(f.name)
        conn.execute(
            "CREATE TABLE alerts (id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "symbol TEXT NOT NULL, condition TEXT NOT NULL "
            "CHECK (condition IN ('above', 'below')), "
            "target_price REAL NOT NULL, note TEXT NOT NULL DEFAULT '', "
            "user_id INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1, "
            "triggered_at TEXT, triggered_price REAL, "
            "created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
        conn.execute("INSERT INTO alerts (symbol, condition, target_price) "
                     "VALUES ('AAPL', 'above', 300)")
        conn.commit(); conn.close()
        store = Store(f.name)  # migrates: trailing constraint + columns
        self.assertEqual(store.alerts()[0]["symbol"], "AAPL")  # preserved
        created = store.alert_add("AAPL", "trailing", 200, "", trailing_pct=10,
                                  peak_price=200)
        self.assertEqual(created["condition"], "trailing")
        self.assertEqual(created["trailing_pct"], 10)


class TestAlertApi(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.market = MarketEngine()
        self.app = create_app(db_path=f.name, market=self.market, start_live=False,
                              auth_required=False)
        self.client = self.app.test_client()
        self.price = self.market.get("AAPL")["price"]

    def test_create_watching_alert(self):
        res = self.client.post("/api/alerts", json={
            "symbol": "aapl", "condition": "above",
            "target_price": round(self.price * 1.1, 2), "note": "hi"})
        self.assertEqual(res.status_code, 201)
        body = res.get_json()
        self.assertEqual(body["status"], "watching")
        self.assertEqual(body["country"], "US")
        self.assertLess(body["distance_pct"], 0)

    def test_create_already_met_fires_immediately(self):
        res = self.client.post("/api/alerts", json={
            "symbol": "RELIANCE", "condition": "below",
            "target_price": round(self.market.get("RELIANCE")["price"] * 2, 2)})
        body = res.get_json()
        self.assertEqual(body["status"], "triggered")
        self.assertFalse(body["active"])

    def test_validation(self):
        for payload in ({"symbol": "NOPE", "condition": "above", "target_price": 1},
                        {"symbol": "AAPL", "condition": "near", "target_price": 1},
                        {"symbol": "AAPL", "condition": "above", "target_price": -5},
                        {"symbol": "AAPL", "condition": "above"}):
            self.assertEqual(self.client.post("/api/alerts", json=payload).status_code,
                             400, payload)

    def test_evaluation_on_read_after_price_move(self):
        self.client.post("/api/alerts", json={
            "symbol": "AAPL", "condition": "above",
            "target_price": round(self.price * 1.01, 2)})
        # Simulate a price jump (white-box: deterministic, no reliance on ticks).
        self.market._quotes["AAPL"]["price"] = round(self.price * 1.05, 2)
        alerts = self.client.get("/api/alerts").get_json()
        self.assertEqual(alerts[0]["status"], "triggered")
        self.assertEqual(alerts[0]["triggered_price"], round(self.price * 1.05, 2))

    def test_delete_and_404s(self):
        a = self.client.post("/api/alerts", json={
            "symbol": "AAPL", "condition": "above",
            "target_price": round(self.price * 1.1, 2)}).get_json()
        self.assertEqual(self.client.delete(f"/api/alerts/{a['id']}").status_code, 200)
        self.assertEqual(self.client.delete("/api/alerts/9999").status_code, 404)
        self.assertEqual(self.client.patch("/api/alerts/9999",
                                           json={"active": True}).status_code, 404)

    def test_reactivate_triggered_alert(self):
        a = self.client.post("/api/alerts", json={
            "symbol": "AAPL", "condition": "below",
            "target_price": round(self.price * 2, 2)}).get_json()
        self.assertEqual(a["status"], "triggered")
        # Still below target, so reactivating re-fires immediately.
        out = self.client.patch(f"/api/alerts/{a['id']}",
                                json={"active": True}).get_json()
        self.assertEqual(out["status"], "triggered")

    def test_trailing_stop_ratchets_peak_then_fires(self):
        res = self.client.post("/api/alerts", json={
            "symbol": "AAPL", "condition": "trailing", "trailing_pct": 10})
        self.assertEqual(res.status_code, 201, res.get_json())
        self.assertEqual(res.get_json()["peak_price"], self.price)
        # Price rises 20%: peak ratchets up on evaluation (via GET list).
        self.market._quotes["AAPL"]["price"] = round(self.price * 1.2, 2)
        alerts = self.client.get("/api/alerts").get_json()
        self.assertEqual(alerts[0]["status"], "watching")
        self.assertEqual(alerts[0]["peak_price"], round(self.price * 1.2, 2))
        # Price falls 15% from the new peak -> fires (below -10% level).
        self.market._quotes["AAPL"]["price"] = round(self.price * 1.2 * 0.85, 2)
        alerts = self.client.get("/api/alerts").get_json()
        self.assertEqual(alerts[0]["status"], "triggered")
        # Validation: trailing_pct required and sane.
        self.assertEqual(self.client.post("/api/alerts", json={
            "symbol": "AAPL", "condition": "trailing"}).status_code, 400)
        self.assertEqual(self.client.post("/api/alerts", json={
            "symbol": "AAPL", "condition": "trailing", "trailing_pct": 95}).status_code, 400)

    def test_alerts_page_loads(self):
        self.assertEqual(self.client.get("/alerts").status_code, 200)


if __name__ == "__main__":
    unittest.main()
