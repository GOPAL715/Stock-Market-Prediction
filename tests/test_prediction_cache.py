import sqlite3
import tempfile
import unittest

from app import create_app
from db import Store
from market import MarketEngine


class TestPredictionDiskCache(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.db_path = f.name
        self.app = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                              auth_required=False)
        self.client = self.app.test_client()

    def test_disk_cache_roundtrip_and_staleness(self):
        payload = self.client.get("/api/stocks/AAPL/prediction").get_json()
        store = Store(self.db_path)
        cached = store.get_cached_prediction("AAPL")
        self.assertIsNotNone(cached)
        self.assertEqual(cached["predictions"], payload["predictions"])
        self.assertEqual(store.prediction_cache_count(), 1)
        # Backdate -> stale -> miss.
        conn = sqlite3.connect(self.db_path)
        conn.execute("UPDATE prediction_cache SET computed_at = '2000-01-01T00:00:00'")
        conn.commit(); conn.close()
        self.assertIsNone(store.get_cached_prediction("AAPL"))

    def test_second_instance_serves_from_disk(self):
        first = self.client.get("/api/stocks/MSFT/prediction").get_json()
        client2 = create_app(db_path=self.db_path, market=MarketEngine(),
                             start_live=False, auth_required=False).test_client()
        second = client2.get("/api/stocks/MSFT/prediction").get_json()
        self.assertEqual(second["predictions"], first["predictions"])


if __name__ == "__main__":
    unittest.main()
