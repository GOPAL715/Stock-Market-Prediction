import tempfile
import unittest
from datetime import datetime, timedelta

from app import create_app
from fundamentals import FundamentalsCache, market_cap_band, peer_comparison
from market import MarketEngine


class PeerComparisonTests(unittest.TestCase):
    def test_deterministic_peers_and_graceful_gaps(self):
        meta = {
            "AAPL": {"sector": "Tech", "country": "US"},
            "MSFT": {"sector": "Tech", "country": "US"},
            "GOOG": {"sector": "Tech", "country": "US"},
            "XOM": {"sector": "Energy", "country": "US"},
        }
        fmap = {"AAPL": {"pe_ratio": 28.0}, "MSFT": {}}
        res1 = peer_comparison("AAPL", meta, fmap)
        res2 = peer_comparison("AAPL", meta, fmap)
        self.assertEqual(res1, res2)
        self.assertEqual([r["symbol"] for r in res1["peers"]], ["AAPL", "GOOG", "MSFT"])
        self.assertIsNone(res1["peers"][1]["pe_ratio"])

    def test_market_cap_band_keeps_peers_comparable(self):
        self.assertEqual(market_cap_band(3e12), "mega")
        self.assertEqual(market_cap_band(5e10), "large")
        self.assertEqual(market_cap_band(5e9), "mid")
        self.assertEqual(market_cap_band(5e8), "small")
        self.assertEqual(market_cap_band(1e8), "micro")
        self.assertEqual(market_cap_band(None), "unknown")
        meta = {
            "AAPL": {"sector": "Tech", "market_cap": 3e12},
            "MSFT": {"sector": "Tech", "market_cap": 2.8e12},
            "TINY": {"sector": "Tech", "market_cap": 5e8},
            "XOM": {"sector": "Energy", "market_cap": 4e11},
            "GOOG": {"sector": "Tech", "market_cap": 1.8e12},
        }
        res = peer_comparison("AAPL", meta, {})
        self.assertEqual([r["symbol"] for r in res["peers"]], ["AAPL", "GOOG", "MSFT"])
        self.assertTrue(res["peers"][0]["is_target"])
        self.assertEqual(res["market_cap_band"], "mega")

    def test_segments_cache_ttl(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        cache = FundamentalsCache(tmp.name)
        self.assertIsNone(cache.segments("AAPL"))
        old = (datetime.now() - timedelta(days=2)).isoformat(timespec="seconds")
        cache.save_segments("AAPL", [{"name": "Cloud", "revenue": 100},
                                     {"name": "Ads", "revenue": 50}], fetched_at=old)
        self.assertIsNone(cache.segments("AAPL"))  # stale by TTL
        rows = cache.segments("AAPL", max_age_seconds=None)["segments"]
        self.assertEqual([r["name"] for r in rows], ["Cloud", "Ads"])
        self.assertEqual([r["share_pct"] for r in rows], [66.67, 33.33])
        cache.save_segments("AAPL", [{"name": "Cloud", "revenue": 10}])
        self.assertIsNotNone(cache.segments("AAPL"))


class PeerAndSegmentsApiTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        self.app = create_app(db_path=tmp.name, market=MarketEngine(mode="simulated"),
                              start_live=False, auth_required=False)
        self.client = self.app.test_client()

    def test_peer_comparison_route(self):
        res = self.client.get("/api/stocks/AAPL/peer-comparison?limit=3")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertEqual(data["symbol"], "AAPL")
        self.assertTrue(data["fields"])
        self.assertLessEqual(len(data["peers"]), 4)  # target + limit
        self.assertEqual(self.client.get("/api/stocks/NOPE/peer-comparison").status_code, 404)
        self.assertEqual(self.client.get("/api/stocks/AAPL/peer-comparison?limit=0").status_code, 400)

    def test_segments_route_refresh_cache_and_empty_state(self):
        self.app.config["SEGMENTS_FETCHER"] = lambda sc: {
            "AAPL": [{"name": "iPhone", "revenue": 200},
                     {"name": "Services", "revenue": 100}]}
        cold = self.client.get("/api/stocks/AAPL/segments").get_json()
        self.assertEqual(cold["segments"], [])
        self.assertIn("refresh", cold["message"])

        fetched = self.client.get("/api/stocks/AAPL/segments?refresh=1").get_json()
        self.assertFalse(fetched["cached"])
        self.assertEqual([s["name"] for s in fetched["segments"]], ["iPhone", "Services"])
        self.assertEqual(fetched["segments"][0]["share_pct"], 66.67)

        warm = self.client.get("/api/stocks/AAPL/segments").get_json()
        self.assertTrue(warm["cached"])
        self.assertEqual(len(warm["segments"]), 2)

        self.assertEqual(self.client.get("/api/stocks/NOPE/segments").status_code, 404)
        self.app.config["SEGMENTS_FETCHER"] = lambda sc: {}
        empty = self.client.get("/api/stocks/MSFT/segments?refresh=1").get_json()
        self.assertEqual(empty["segments"], [])
        self.assertIn("no segment", empty["message"].lower())


if __name__ == "__main__":
    unittest.main()
