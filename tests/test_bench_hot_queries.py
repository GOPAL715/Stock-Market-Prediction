import unittest

from scripts.bench_hot_queries import ENDPOINTS, _parse_symbols, pct


class BenchHotQueriesTests(unittest.TestCase):
    def test_percentile_matches_nearest_rank_behavior(self):
        self.assertEqual(pct([5, 1, 3], 50), 3)
        self.assertEqual(pct([5, 1, 3], 95), 5)

    def test_symbol_parser_deduplicates_and_normalizes(self):
        self.assertEqual(_parse_symbols(" aapl,MSFT,AAPL "), ("AAPL", "MSFT"))
        with self.assertRaises(ValueError):
            _parse_symbols(" , ")

    def test_endpoint_contract_covers_required_hot_paths(self):
        paths = {path for _, path in ENDPOINTS}
        self.assertIn("/api/stocks?market=ALL", paths)
        self.assertIn("/api/screener?market=ALL", paths)
        self.assertIn("/api/digest?horizon=30", paths)
        self.assertIn("/api/stocks/AAPL/prediction?horizon=30", paths)


if __name__ == "__main__":
    unittest.main()
