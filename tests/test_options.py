import tempfile
import unittest

from app import create_app
from market import MarketEngine


def fake_options(symbol_currency):
    if "AAPL" not in symbol_currency:
        return {}
    return {"AAPL": {"expiry": "2026-12-18", "atm_strike": 340.0,
                     "straddle_mid": 12.5, "implied_move_pct": 3.7,
                     "put_call_oi_ratio": 0.8, "current_price": 338.0}}


class TestOptions(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.client = create_app(db_path=f.name, market=MarketEngine(),
                                 start_live=False, auth_required=False,
                                 options_fetcher=fake_options).test_client()

    def test_refresh_and_get(self):
        before = self.client.get("/api/stocks/AAPL/options").get_json()
        self.assertFalse(before["cached"])
        res = self.client.post("/api/stocks/AAPL/options/refresh")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["options"]["implied_move_pct"], 3.7)
        # Prediction payload now carries the implied move.
        p = self.client.get("/api/stocks/AAPL/prediction").get_json()
        self.assertEqual(p["options_implied"]["implied_move_pct"], 3.7)
        # Provider has nothing for Indian symbols -> graceful 502.
        self.assertEqual(self.client.post(
            "/api/stocks/TCS/options/refresh").status_code, 502)
        self.assertEqual(self.client.get("/api/stocks/NOPE/options").status_code, 404)


if __name__ == "__main__":
    unittest.main()
