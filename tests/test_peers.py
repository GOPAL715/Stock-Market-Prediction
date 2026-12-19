import unittest

from fundamentals import peer_comparison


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


if __name__ == "__main__":
    unittest.main()
