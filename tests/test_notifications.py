import tempfile
import unittest

from app import create_app
from market import MarketEngine


class TestNotificationCenter(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.market = MarketEngine()
        self.app = create_app(db_path=f.name, market=self.market, start_live=False)
        self.client = self.app.test_client()
        self.client.post("/register", data={"username": "alice", "password": "password123"})

    def fire_alert(self):
        price = self.market.get("AAPL")["price"]
        return self.client.post("/api/alerts", json={
            "symbol": "AAPL", "condition": "below",
            "target_price": round(price * 2, 2)}).get_json()

    def test_price_alert_creates_notification(self):
        self.fire_alert()
        data = self.client.get("/api/notifications").get_json()
        self.assertEqual(data["unread_count"], 1)
        note = data["notifications"][0]
        self.assertEqual(note["kind"], "price_alert")
        self.assertIn("AAPL", note["title"])

    def test_mark_read_and_read_all(self):
        self.fire_alert()
        nid = self.client.get("/api/notifications").get_json()["notifications"][0]["id"]
        out = self.client.post(f"/api/notifications/{nid}/read").get_json()
        self.assertIsNotNone(out["read_at"])
        self.assertEqual(self.client.get("/api/notifications?unread=1").get_json()["unread_count"], 0)
        self.fire_alert()
        self.client.post("/api/notifications/read-all")
        self.assertEqual(self.client.get("/api/notifications").get_json()["unread_count"], 0)
        self.assertEqual(self.client.post("/api/notifications/9999/read").status_code, 404)

    def test_isolation_between_users(self):
        self.fire_alert()
        nid = self.client.get("/api/notifications").get_json()["notifications"][0]["id"]
        self.client.get("/logout")
        self.client.post("/register", data={"username": "bob", "password": "password456"})
        self.assertEqual(self.client.get("/api/notifications").get_json()["notifications"], [])
        self.assertEqual(self.client.post(f"/api/notifications/{nid}/read").status_code, 404)

    def test_pagination_total_and_indexes(self):
        import sqlite3

        from db import Store

        self.fire_alert()
        self.fire_alert()
        data = self.client.get("/api/notifications?limit=1").get_json()
        self.assertEqual(len(data["notifications"]), 1)
        self.assertEqual(data["total"], 2)
        page2 = self.client.get("/api/notifications?limit=1&offset=1").get_json()
        self.assertEqual(len(page2["notifications"]), 1)
        self.assertNotEqual(data["notifications"][0]["id"],
                            page2["notifications"][0]["id"])
        # Indexes exist on the app DB (checked via a fresh Store on same file
        # is not possible here; use the notifications DB path from the app).
        conn = sqlite3.connect(self.client.application.config["STORE"].path)
        names = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index'")}
        conn.close()
        self.assertTrue({"idx_prediction_log_user_date", "idx_alerts_user_active",
                         "idx_notifications_user_id",
                         "idx_digest_snapshots_user"} <= names)

    def test_page_loads(self):
        self.assertEqual(self.client.get("/notifications").status_code, 200)


class TelegramAlertsTests(unittest.TestCase):
    def test_telegram_masking_and_injected_transport(self):
        import tempfile
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        app = create_app(db_path=tmp.name, market=MarketEngine(mode="simulated"),
                         start_live=False, auth_required=False)
        sent = []
        app.config["TELEGRAM_TRANSPORT"] = lambda url, payload: sent.append((url, payload))
        client = app.test_client()

        save = client.post("/api/notifications/telegram", json={
            "bot_token": "123456:ABC-SECRET-9876",
            "chat_id": "999000",
        })
        self.assertEqual(save.status_code, 200)
        self.assertEqual(save.get_json()["bot_token"], "***9876")

        got = client.get("/api/notifications/telegram").get_json()
        self.assertTrue(got["configured"])
        self.assertEqual(got["bot_token"], "***9876")

        test_resp = client.post("/api/notifications/telegram/test")
        self.assertEqual(test_resp.status_code, 200)
        self.assertTrue(test_resp.get_json()["ok"])
        self.assertEqual(len(sent), 1)
        self.assertIn("123456:ABC-SECRET-9876", sent[0][0])

        # Failure is logged, never raised
        def fail_transport(url, payload):
            raise RuntimeError("network down")
        app.config["TELEGRAM_TRANSPORT"] = fail_transport
        fail_resp = client.post("/api/notifications/telegram/test")
        self.assertEqual(fail_resp.status_code, 200)
        self.assertFalse(fail_resp.get_json()["ok"])
        self.assertIn("network down", fail_resp.get_json()["error"])

        # notify_user dispatches to Telegram as well (injected transport)
        sent.clear()
        app.config["TELEGRAM_TRANSPORT"] = lambda url, payload: sent.append((url, payload))
        app.config["NOTIFY_USER"](0, "price", "AAPL alert", "crossed 200")
        import time
        for _ in range(50):
            if sent:
                break
            time.sleep(0.02)
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][1]["text"], "AAPL alert\ncrossed 200")

    def test_error_message_never_leaks_bot_token(self):
        from alerts import send_telegram_message
        token = "123456:ABC-SECRET-9876"

        def fail_transport(url, payload):
            raise RuntimeError(f"POST failed for {url}")

        ok, err = send_telegram_message(token, "1", "hi", transport=fail_transport)
        self.assertFalse(ok)
        self.assertNotIn("ABC-SECRET", err)
        self.assertIn("***9876", err)


if __name__ == "__main__":
    unittest.main()
