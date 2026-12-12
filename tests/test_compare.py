import tempfile
import unittest

from app import create_app
from market import MarketEngine
from tracking import compare_series


class TestCompare(unittest.TestCase):
    def test_direct(self):
        m = MarketEngine()
        out = compare_series(m, ["AAPL", "MSFT"], "6M")
        self.assertEqual(out["series"]["AAPL"][0], 100.0)
        self.assertEqual(len(out["series"]["AAPL"]), len(out["dates"]))
        self.assertEqual(len(out["series"]["MSFT"]), len(out["dates"]))

    def test_endpoint(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        c = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                       auth_required=False).test_client()
        d = c.get("/api/compare?symbols=AAPL,TCS&range=1M").get_json()
        self.assertEqual(set(d["returns"]), {"AAPL", "TCS"})
        self.assertEqual(c.get("/api/compare?symbols=NOPE").status_code, 400)
        self.assertEqual(c.get("/api/compare?symbols=AAPL&range=1D").status_code, 400)
        self.assertEqual(c.get("/compare").status_code, 200)


if __name__ == "__main__":
    unittest.main()
