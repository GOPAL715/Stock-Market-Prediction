import tempfile
import unittest

from app import create_app
from market import MarketEngine
from tracking import correlation_matrix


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


if __name__ == "__main__":
    unittest.main()
