import unittest

from perf import TTLCache, trim_payload


class PerformanceTests(unittest.TestCase):
    def test_ttl_cache_and_trim(self):
        c = TTLCache(maxsize=2, ttl_s=10.0)
        c.set("a", 1, now=0.0)
        self.assertEqual(c.get("a", now=5.0), 1)
        self.assertIsNone(c.get("a", now=11.0))
        c.set("b", 2, now=12.0)
        c.set("c", 3, now=12.0)
        c.set("d", 4, now=12.0)
        self.assertIsNone(c.get("b", now=12.0))  # evicted

        self.assertEqual(trim_payload({"symbol": "AAPL", "price": 195, "raw": [1, 2]}, ["symbol", "price"]),
                         {"symbol": "AAPL", "price": 195})

    def test_invalidate_and_len(self):
        c = TTLCache(maxsize=4, ttl_s=10.0)
        c.set("a", 1, now=0.0)
        c.set("b", 2, now=0.0)
        self.assertEqual(len(c), 2)
        c.invalidate("a")
        self.assertIsNone(c.get("a", now=1.0))
        self.assertEqual(c.get("b", now=1.0), 2)
        c.invalidate()
        self.assertEqual(len(c), 0)


class StocksCacheTests(unittest.TestCase):
    def test_list_endpoint_reuses_cached_base_rows(self):
        import tempfile

        from app import create_app
        from market import MarketEngine
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        app = create_app(db_path=tmp.name, market=MarketEngine(mode="simulated"),
                         start_live=False, auth_required=False)
        market = app.config["MARKET"]
        calls = []
        original = market.list_all

        def counting(**kwargs):
            calls.append(kwargs)
            return original(**kwargs)

        market.list_all = counting
        client = app.test_client()
        r1 = client.get("/api/stocks?q=AAPL").get_json()
        r2 = client.get("/api/stocks?q=AAPL").get_json()
        self.assertEqual(len(calls), 1)  # second hit served from TTL cache
        self.assertEqual(r1, r2)
        self.assertTrue(all("watched" in row for row in r1))
        client.get("/api/stocks?q=MSFT")
        self.assertEqual(len(calls), 2)  # different query key


if __name__ == "__main__":
    unittest.main()
