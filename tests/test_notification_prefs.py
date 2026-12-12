import tempfile
import unittest

from app import create_app
from market import MarketEngine


class TestNotificationPrefs(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.app = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                              auth_required=False)
        self.client = self.app.test_client()
        self.market = self.client.application.config["MARKET"]

    def fire(self, symbol="AAPL"):
        price = self.market.get(symbol)["price"]
        return self.client.post("/api/alerts", json={
            "symbol": symbol, "condition": "below",
            "target_price": round(price * 2, 2)})

    def test_daily_batches_until_flush(self):
        self.client.put("/api/account/settings", json={"digest_frequency": "daily"})
        self.fire("AAPL")
        self.fire("RELIANCE")
        # Nothing delivered immediately.
        self.assertEqual(self.client.get("/api/notifications").get_json()["notifications"], [])
        fn = self.app.config["DAILY_DIGEST"]
        self.assertTrue(fn(force=True))
        notes = self.client.get("/api/notifications").get_json()["notifications"]
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["kind"], "daily_digest")
        self.assertIn("AAPL", notes[0]["body"])
        self.assertIn("RELIANCE", notes[0]["body"])
        self.assertFalse(fn(force=True))  # queue drained

    def test_off_drops_and_switch_to_immediate_flushes(self):
        self.client.put("/api/account/settings", json={"digest_frequency": "daily"})
        self.fire("AAPL")  # pending
        # Switching to immediate flushes the queue as individual notifications.
        self.client.put("/api/account/settings", json={"digest_frequency": "immediate"})
        notes = self.client.get("/api/notifications").get_json()["notifications"]
        self.assertEqual([n["kind"] for n in notes], ["price_alert"])
        # Off: events are dropped entirely.
        self.client.put("/api/account/settings", json={"digest_frequency": "off"})
        self.fire("RELIANCE")
        self.app.config["DAILY_DIGEST"](force=True)
        kinds = [n["kind"] for n in
                 self.client.get("/api/notifications").get_json()["notifications"]]
        self.assertEqual(kinds, ["price_alert"])


if __name__ == "__main__":
    unittest.main()
