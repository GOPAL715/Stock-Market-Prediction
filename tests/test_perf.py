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


if __name__ == "__main__":
    unittest.main()
