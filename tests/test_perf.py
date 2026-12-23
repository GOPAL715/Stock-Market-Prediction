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
    def test_stock_list_payload_matches_frontend_contract(self):
        import tempfile

        from app import create_app
        from app_runtime import STOCK_LIST_FIELDS
        from market import MarketEngine

        expected = {
            "symbol", "name", "country", "currency", "price", "change",
            "change_pct", "updated_at", "sparkline", "real", "watched",
            "atm_iv_pct",
        }
        self.assertEqual(set(STOCK_LIST_FIELDS), expected - {"watched", "atm_iv_pct"})

        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        app = create_app(db_path=tmp.name, market=MarketEngine(mode="simulated"),
                         start_live=False, auth_required=False)
        row = app.test_client().get("/api/stocks?q=AAPL").get_json()[0]
        self.assertEqual(set(row), expected)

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

    def test_screener_cache_hit_and_refresh_invalidation(self):
        import tempfile

        from app import create_app
        from market import MarketEngine

        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        app = create_app(db_path=tmp.name, market=MarketEngine(mode="simulated"),
                         start_live=False, auth_required=False,
                         fundamentals_fetcher=lambda symbols: {
                             sym: {"market_cap": 1_000_000_000}
                             for sym in symbols})
        market = app.config["MARKET"]
        original = market.list_all
        calls = []

        def one_symbol(**kwargs):
            calls.append(kwargs)
            return [row for row in original(**kwargs) if row["symbol"] == "AAPL"]

        market.list_all = one_symbol
        client = app.test_client()
        query = "/api/screener?market=US&horizon=7"
        first = client.get(query).get_json()
        first_calls = len(calls)
        second = client.get(query).get_json()
        self.assertEqual(first, second)
        self.assertGreater(first_calls, 0)
        self.assertEqual(len(calls), first_calls)

        refresh = client.post("/api/stocks/AAPL/fundamentals/refresh")
        self.assertEqual(refresh.status_code, 200)
        client.get(query)
        self.assertEqual(len(calls), first_calls + 1)  # refresh dropped cache

    def test_digest_cache_hit_and_watchlist_invalidation(self):
        import tempfile

        from app import create_app
        from market import MarketEngine

        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        app = create_app(db_path=tmp.name, market=MarketEngine(mode="simulated"),
                         start_live=False, auth_required=False)
        market = app.config["MARKET"]
        original = market.list_all

        def one_symbol(**kwargs):
            return [row for row in original(**kwargs) if row["symbol"] == "AAPL"]

        market.list_all = one_symbol
        client = app.test_client()
        seeded = client.post(
            "/api/prediction-accuracy/backfill?symbol=AAPL").get_json()
        self.assertGreater(seeded["inserted"], 0)
        client.get("/api/digest?horizon=7")
        caches = app.extensions["stock_caches"]
        self.assertEqual(len(caches["digest"]), 1)
        client.get("/api/digest?horizon=7")
        self.assertEqual(len(caches["digest"]), 1)

        client.post("/api/watchlist", json={"symbol": "AAPL"})
        self.assertEqual(len(caches["digest"]), 0)
        client.get("/api/digest?horizon=7")
        self.assertEqual(len(caches["digest"]), 1)


if __name__ == "__main__":
    unittest.main()
