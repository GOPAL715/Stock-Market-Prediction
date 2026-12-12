import tempfile
import unittest

from app import create_app
from db import Store
from market import MarketEngine


class TestSignalFlips(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.db_path = f.name
        self.app = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                              auth_required=False)
        self.client = self.app.test_client()

    def test_seed_then_flip_notifies_once(self):
        self.client.post("/api/watchlist", json={"symbol": "AAPL"})
        fn = self.app.config["CHECK_SIGNAL_FLIPS"]
        store = Store(self.db_path)
        self.assertTrue(fn(force=True))  # seeds state, no notification yet
        self.assertEqual(store.notifications(0), [])
        current = self.client.get("/api/stocks/AAPL/prediction").get_json()["signals"]["30"]
        opposite = "Bearish" if current != "Bearish" else "Bullish"
        store.set_signal_state(0, "AAPL", opposite)
        self.assertTrue(fn(force=True))  # flip detected
        notes = store.notifications(0)
        flips = [n for n in notes if n["kind"] == "signal_flip"]
        self.assertEqual(len(flips), 1)
        self.assertIn("AAPL", flips[0]["title"])
        self.assertEqual(store.signal_state(0)["AAPL"], current)
        fn(force=True)  # no change -> no duplicate notification
        self.assertEqual(len([n for n in store.notifications(0)
                              if n["kind"] == "signal_flip"]), 1)


    def test_prediction_shift_notifies(self):
        self.client.post("/api/watchlist", json={"symbol": "AAPL"})
        fn = self.app.config["CHECK_SIGNAL_FLIPS"]
        store = Store(self.db_path)
        fn(force=True)  # seeds signal + prediction state, no notifications
        current = self.client.get("/api/stocks/AAPL/prediction").get_json()
        cur30 = next(e["change_pct"] for e in current["predictions"]
                     if e["horizon_days"] == 30)
        store.set_pred_state(0, "AAPL", cur30 + 10)  # pretend it was 10pts higher
        fn(force=True)
        shifts = [n for n in store.notifications(0) if n["kind"] == "prediction_shift"]
        self.assertEqual(len(shifts), 1)
        self.assertIn("AAPL", shifts[0]["title"])
        fn(force=True)  # state updated -> no duplicate
        self.assertEqual(len([n for n in store.notifications(0)
                              if n["kind"] == "prediction_shift"]), 1)


if __name__ == "__main__":
    unittest.main()
