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

    def test_page_loads(self):
        self.assertEqual(self.client.get("/notifications").status_code, 200)


if __name__ == "__main__":
    unittest.main()
