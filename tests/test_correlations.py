import tempfile
import unittest

from app import create_app
from market import MarketEngine
from tracking import correlation_matrix, market_breadth


class TestCorrelationMatrix(unittest.TestCase):
    def test_matrix_properties(self):
        m = MarketEngine()
        out = correlation_matrix(m, ["AAPL", "MSFT", "TCS"], lookback=252)
        self.assertEqual(out["symbols"], ["AAPL", "MSFT", "TCS"])
        for i in range(3):
            self.assertEqual(out["matrix"][i][i], 1.0)
            for j in range(3):
                v = out["matrix"][i][j]
                self.assertTrue(v is None or -1 <= v <= 1)
                self.assertEqual(v, out["matrix"][j][i])

    def test_endpoint(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        c = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                       auth_required=False).test_client()
        d = c.get("/api/correlations?market=IN").get_json()
        self.assertEqual(len(d["symbols"]), 14)
        self.assertEqual(len(d["matrix"]), 14)
        self.assertEqual(c.get("/api/correlations?lookback=10").status_code, 400)
        self.assertEqual(c.get("/correlations").status_code, 200)


class TestBreadth(unittest.TestCase):
    def test_breadth_direct_and_endpoint(self):
        m = MarketEngine()
        out = market_breadth(m, ["AAPL", "MSFT"])
        self.assertEqual(out["symbols"], 2)
        self.assertTrue(0 <= out["pct_above_sma50"] <= 100)
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        c = create_app(db_path=f.name, market=m, start_live=False,
                       auth_required=False).test_client()
        d = c.get("/api/market-breadth?market=IN").get_json()
        self.assertEqual(d["symbols"], 14)
        self.assertIn("Finance", d["by_sector"])
        self.assertEqual(c.get("/api/market-breadth?market=XX").status_code, 400)


if __name__ == "__main__":
    unittest.main()
