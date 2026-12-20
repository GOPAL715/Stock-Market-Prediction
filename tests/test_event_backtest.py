import unittest

from backtest import apply_corporate_events


class EventDrivenBacktestTests(unittest.TestCase):
    def test_split_and_dividend_fixtures(self):
        ohlc = [
            ("2024-01-01", 100.0, 100.0, 100.0, 100.0),
            ("2024-01-02", 200.0, 200.0, 200.0, 200.0),
        ]
        adj = apply_corporate_events(ohlc, splits={"2024-01-02": 2.0}, dividends={"2024-01-02": 1.5})
        self.assertEqual(adj[0], ("2024-01-01", 100.0, 100.0, 100.0, 100.0))
        self.assertEqual(adj[1], ("2024-01-02", 100.0, 100.0, 100.0, 101.5))


if __name__ == "__main__":
    unittest.main()
