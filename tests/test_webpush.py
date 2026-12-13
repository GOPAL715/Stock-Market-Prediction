import json
import tempfile
import unittest

from app import create_app
from market import MarketEngine


class TestWebPush(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.calls = []

        def fake_sender(info, data):
            self.calls.append((info, json.loads(data)))
            return True

        self.market = MarketEngine()
        self.client = create_app(db_path=f.name, market=self.market, start_live=False,
                                 auth_required=False, webpush_sender=fake_sender).test_client()

    def subscribe(self, endpoint="https://push.example.com/sub1"):
        return self.client.post("/api/push/subscribe", json={
            "subscription": {"endpoint": endpoint,
                             "keys": {"p256dh": "abc", "auth": "def"}}})

    def test_subscribe_and_alert_pushes(self):
        res = self.subscribe()
        self.assertEqual(res.status_code, 201, res.get_json())
        key = self.client.get("/api/push/vapid-public-key").get_json()
        self.assertTrue(key["public_key"])
        self.assertIn("configured", key)
        price = self.market.get("AAPL")["price"]
        self.client.post("/api/alerts", json={
            "symbol": "AAPL", "condition": "below", "target_price": round(price * 2, 2)})
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0][1]["kind"], "price_alert")
        # Validation + unsubscribe stops delivery.
        self.assertEqual(self.client.post("/api/push/subscribe", json={
            "subscription": {"endpoint": "http://insecure.example.com"}}).status_code, 400)
        self.client.delete("/api/push/subscribe",
                           json={"endpoint": "https://push.example.com/sub1"})
        price2 = self.market.get("MSFT")["price"]
        self.client.post("/api/alerts", json={
            "symbol": "MSFT", "condition": "below", "target_price": round(price2 * 2, 2)})
        self.assertEqual(len(self.calls), 1)


if __name__ == "__main__":
    unittest.main()
