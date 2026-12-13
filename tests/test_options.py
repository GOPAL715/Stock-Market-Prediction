import tempfile
import unittest

from app import create_app
from market import MarketEngine


def fake_options(symbol_currency):
    if "AAPL" not in symbol_currency:
        return {}
    return {"AAPL": {"expiry": "2026-12-18", "atm_strike": 340.0,
                     "straddle_mid": 12.5, "implied_move_pct": 3.7,
                     "atm_iv_pct": 42.1,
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
        self.assertEqual(res.get_json()["options"]["atm_iv_pct"], 42.1)
        # Prediction payload now carries the implied move.
        p = self.client.get("/api/stocks/AAPL/prediction").get_json()
        self.assertEqual(p["options_implied"]["implied_move_pct"], 3.7)
        # Provider has nothing for Indian symbols -> graceful 502.
        self.assertEqual(self.client.post(
            "/api/stocks/TCS/options/refresh").status_code, 502)
        self.assertEqual(self.client.get("/api/stocks/NOPE/options").status_code, 404)


    def test_chain_fetch_cache_and_refresh(self):
        calls = {"n": 0}

        def fake_chain(sc, expiry=None):
            calls["n"] += 1
            if "AAPL" not in sc:
                return {}
            return {"AAPL": {
                "expiry": expiry or "2026-12-18", "expiries": ["2026-12-18"],
                "current_price": 340.0,
                "calls": [{"strike": 340.0, "bid": 5.0, "ask": 5.4,
                           "last_price": 5.2, "open_interest": 100, "volume": 10}],
                "puts": [{"strike": 340.0, "bid": 4.8, "ask": 5.2,
                          "last_price": 5.0, "open_interest": 120, "volume": 12}],
            }}

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        client = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                            auth_required=False,
                            options_chain_fetcher=fake_chain).test_client()
        d = client.get("/api/stocks/AAPL/options/chain").get_json()
        self.assertEqual(d["chain"]["calls"][0]["strike"], 340.0)
        client.get("/api/stocks/AAPL/options/chain")  # cache hit: no new fetch
        self.assertEqual(calls["n"], 1)
        client.post("/api/stocks/AAPL/options/chain/refresh")
        self.assertEqual(calls["n"], 2)
        self.assertEqual(client.get("/api/stocks/TCS/options/chain").status_code, 502)


if __name__ == "__main__":
    unittest.main()
