import tempfile
import unittest

from app import create_app
from market import MarketEngine
from realdata import INDEX_OPTIONS, yahoo_symbol


def fake_options(symbol_currency):
    if "AAPL" not in symbol_currency:
        return {}
    return {"AAPL": {"expiry": "2026-12-18", "atm_strike": 340.0,
                     "straddle_mid": 12.5, "implied_move_pct": 3.7,
                     "atm_iv_pct": 42.1,
                     "put_call_oi_ratio": 0.8, "current_price": 338.0,
                     "term_structure": [
                         {"expiry": "2026-12-18", "days": 5,
                          "atm_iv_pct": 42.1, "implied_move_pct": 3.7},
                         {"expiry": "2027-01-15", "days": 33,
                          "atm_iv_pct": 38.0, "implied_move_pct": 5.1}]}}


def fake_index_chain(*args, **kwargs):
    return {"NIFTY": {"expiry": "2026-12-31", "expiries": ["2026-12-31"],
                      "current_price": 26100.0, "max_pain_strike": 26000.0,
                      "calls": [{"strike": 26000.0, "last_price": 120.5,
                                 "open_interest": 1000,
                                 "implied_volatility_pct": 12.0}],
                      "puts": [{"strike": 26000.0, "last_price": 98.0,
                                "open_interest": 800,
                                "implied_volatility_pct": 12.4}]}}


class TestIndexOptions(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.client = create_app(db_path=f.name, market=MarketEngine(),
                                 start_live=False, auth_required=False,
                                 options_chain_fetcher=fake_index_chain).test_client()

    def test_yahoo_mapping(self):
        self.assertEqual(yahoo_symbol("NIFTY", "INR"), "^NSEI")
        self.assertEqual(yahoo_symbol("SPX", "USD"), "^GSPC")
        self.assertIn("BANKNIFTY", INDEX_OPTIONS)

    def test_index_chain_endpoint(self):
        res = self.client.get("/api/indices/NIFTY/options/chain")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["index"])
        self.assertEqual(data["chain"]["current_price"], 26100.0)
        self.assertEqual(data["chain"]["calls"][0]["strike"], 26000.0)
        # Unknown index -> 404; known index with no provider data -> 502.
        self.assertEqual(
            self.client.get("/api/indices/FOO/options/chain").status_code, 404)
        self.assertEqual(
            self.client.get("/api/indices/SPX/options/chain").status_code, 502)

    def test_index_options_page(self):
        res = self.client.get("/indices/options")
        self.assertEqual(res.status_code, 200)
        self.assertIn("Index options", res.get_data(as_text=True))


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
        # Market list + single quote carry ATM IV from the options cache.
        lst = self.client.get("/api/stocks").get_json()
        aapl_row = next(r for r in lst if r["symbol"] == "AAPL")
        self.assertEqual(aapl_row["atm_iv_pct"], 42.1)
        self.assertEqual(
            self.client.get("/api/stocks/AAPL").get_json()["atm_iv_pct"], 42.1)
        preds = self.client.get("/api/predictions?market=US&horizon=30").get_json()
        pa = next(r for r in preds["predictions"] if r["symbol"] == "AAPL")
        self.assertEqual(pa["atm_iv_pct"], 42.1)
        csv_text = self.client.get(
            "/api/reports/predictions.csv?market=US&horizon=30").get_data(as_text=True)
        self.assertIn("atm_iv_pct", csv_text.splitlines()[0])
        self.assertIn("AAPL", csv_text)
        # Prediction payload now carries the implied move.
        p = self.client.get("/api/stocks/AAPL/prediction").get_json()
        self.assertEqual(p["options_implied"]["implied_move_pct"], 3.7)
        # IV vs realized vol enrichment (derived, not stored in the cache)
        oi = p["options_implied"]
        self.assertGreater(oi["realized_vol_30d_pct"], 0)
        self.assertEqual(oi["realized_vol_30d_pct"],
                         p["indicators"]["volatility_30d_annualized_pct"])
        self.assertEqual(oi["iv_rv_ratio"],
                         round(42.1 / oi["realized_vol_30d_pct"], 2))
        self.assertEqual(oi["iv_rv_spread_pct"],
                         round(42.1 - oi["realized_vol_30d_pct"], 1))
        self.assertEqual(oi["term_structure"][1]["atm_iv_pct"], 38.0)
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
                           "last_price": 5.2, "open_interest": 100, "volume": 10,
                           "implied_volatility_pct": 40.0}],
                "puts": [{"strike": 340.0, "bid": 4.8, "ask": 5.2,
                          "last_price": 5.0, "open_interest": 120, "volume": 12,
                          "implied_volatility_pct": 41.0}],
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
        # The fresh chain fetch recorded one ATM IV snapshot (call IV 40%).
        iv = client.get("/api/stocks/AAPL/options/iv-history").get_json()
        self.assertEqual(iv["stats"]["count"], 1)
        self.assertEqual(iv["stats"]["current_iv_pct"], 40.0)
        self.assertIsNotNone(iv["stats"]["current_rv_pct"])
        client.post("/api/stocks/AAPL/options/chain/refresh")
        self.assertEqual(calls["n"], 2)
        self.assertEqual(client.get("/api/stocks/TCS/options/chain").status_code, 502)


    def test_oi_changes_between_fetches(self):
        import time as _time

        state = {"oi": 1000}

        def fake_chain2(sc, expiry=None):
            return {"AAPL": {"expiry": "2026-12-18", "expiries": ["2026-12-18"],
                             "current_price": 340.0, "max_pain_strike": 340.0,
                             "calls": [{"strike": 340.0, "open_interest": state["oi"],
                                        "implied_volatility_pct": 30.0}],
                             "puts": [{"strike": 340.0, "open_interest": 500,
                                       "implied_volatility_pct": 31.0}]}}

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        client = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                            auth_required=False,
                            options_chain_fetcher=fake_chain2).test_client()
        client.post("/api/stocks/AAPL/options/chain/refresh")
        _time.sleep(1.2)  # batches are timestamped to the second
        state["oi"] = 1750
        client.post("/api/stocks/AAPL/options/chain/refresh")
        data = client.get("/api/stocks/AAPL/options/oi-changes").get_json()
        self.assertEqual(data["expiry"], "2026-12-18")
        call_change = next(c for c in data["changes"] if c["kind"] == "call")
        self.assertEqual(call_change["open_interest"], 1750)
        self.assertEqual(call_change["prev_open_interest"], 1000)
        self.assertEqual(call_change["change"], 750)
        self.assertEqual(client.get(
            "/api/stocks/NOPE/options/oi-changes").status_code, 404)

    def test_black_scholes_greeks_atm(self):
        from fundamentals import black_scholes_greeks

        call = black_scholes_greeks(340.0, 340.0, 30, 0.30, True)
        put = black_scholes_greeks(340.0, 340.0, 30, 0.30, False)
        # ATM with r=0: call delta just above 0.5, put delta = call - 1.
        self.assertTrue(0.5 < call["delta"] < 0.55)
        self.assertAlmostEqual(put["delta"], call["delta"] - 1, places=3)
        self.assertGreater(call["gamma"], 0)
        self.assertLess(call["theta"], 0)  # long options decay
        self.assertGreater(call["vega"], 0)
        # No IV quoted / expired -> None fields, never zero-fill.
        none = black_scholes_greeks(340.0, 340.0, 30, 0, True)
        self.assertIsNone(none["delta"])
        self.assertIsNone(black_scholes_greeks(340.0, 340.0, 0, 0.3, True)["gamma"])


    def test_iv_history_percentile(self):
        holder = {"iv": 30.0}

        def fake(sc):
            if "AAPL" not in sc:
                return {}
            return {"AAPL": {"expiry": "2026-12-18", "atm_strike": 340.0,
                             "straddle_mid": 12.5, "implied_move_pct": 3.7,
                             "atm_iv_pct": holder["iv"],
                             "put_call_oi_ratio": 0.8, "current_price": 338.0}}

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        client = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                            auth_required=False, options_fetcher=fake).test_client()
        for iv in (30.0, 35.0, 40.0, 50.0, 45.0):
            holder["iv"] = iv
            self.assertEqual(client.post("/api/stocks/AAPL/options/refresh").status_code, 200)
        data = client.get("/api/stocks/AAPL/options/iv-history").get_json()
        self.assertEqual(data["stats"]["count"], 5)
        self.assertEqual(data["stats"]["current_iv_pct"], 45.0)
        self.assertEqual(data["stats"]["iv_percentile_pct"], 80.0)  # 4 of 5 <= 45
        self.assertIsNotNone(data["history"][0]["fetched_at"])
        # Prediction payload carries the percentile once >=5 snapshots exist.
        p = client.get("/api/stocks/AAPL/prediction").get_json()
        self.assertEqual(p["options_implied"]["iv_percentile_pct"], 80.0)
        self.assertEqual(client.get("/api/stocks/NOPE/options/iv-history").status_code, 404)


    def test_max_pain_strike(self):
        from fundamentals import max_pain_strike

        def row(k, oi):
            return {"strike": float(k), "open_interest": oi}

        # Heavy put OI at 110 pins max pain there:
        # pain(100)=20*10=200 (puts), pain(110)=10*10=100 (calls).
        calls = [row(100, 10), row(110, 5)]
        puts = [row(100, 5), row(110, 20)]
        self.assertEqual(max_pain_strike(calls, puts), 110.0)
        # Symmetric OI: tie broken toward the lower strike.
        puts[1] = row(110, 10)
        self.assertEqual(max_pain_strike(calls, puts), 100.0)
        self.assertIsNone(max_pain_strike([], []))


    def test_refresh_all(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        client = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                            auth_required=False, options_fetcher=fake_options).test_client()
        res = client.post("/api/options/refresh-all?market=US").get_json()
        self.assertGreaterEqual(res["updated_symbols"], 1)
        iv = client.get("/api/stocks/AAPL/options/iv-history").get_json()
        self.assertEqual(iv["stats"]["count"], 1)
        self.assertEqual(client.post(
            "/api/options/refresh-all?market=XX").status_code, 400)


    def test_scheduler_refresh_records_iv_and_throttles(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        app = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                         auth_required=False, options_fetcher=fake_options)
        client = app.test_client()
        fn = app.config["REFRESH_OPTIONS_SCHEDULED"]
        self.assertTrue(fn(force=True))
        iv = client.get("/api/stocks/AAPL/options/iv-history").get_json()
        self.assertEqual(iv["stats"]["count"], 1)
        # Throttled: a non-force call within the hour does nothing.
        self.assertFalse(fn())


    def test_iv_surface_endpoint(self):
        def fake_surface(sc, expiry=None):
            if "AAPL" not in sc:
                return {}
            exp = expiry or "2026-12-18"
            base_iv = 40.0 if exp == "2026-12-18" else 35.0
            rows_c = [{"strike": float(k), "implied_volatility_pct": base_iv + (k - 340) / 100}
                      for k in (330, 340, 350)]
            rows_p = [{"strike": float(k), "implied_volatility_pct": base_iv + 2}
                      for k in (330, 340, 350)]
            return {"AAPL": {"expiry": exp, "expiries": ["2026-12-18", "2027-01-15"],
                             "current_price": 340.0, "calls": rows_c, "puts": rows_p}}

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        client = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                            auth_required=False,
                            options_chain_fetcher=fake_surface).test_client()
        data = client.get("/api/stocks/AAPL/options/iv-surface?expiries=2").get_json()
        self.assertEqual(len(data["surface"]), 2)
        self.assertEqual(data["surface"][0]["expiry"], "2026-12-18")
        self.assertEqual([p["strike"] for p in data["surface"][0]["points"]],
                         [330.0, 340.0, 350.0])
        self.assertEqual(data["surface"][1]["points"][1]["call_iv_pct"], 35.0)
        self.assertEqual(client.get(
            "/api/stocks/AAPL/options/iv-surface?expiries=9").status_code, 400)
        self.assertEqual(client.get(
            "/api/stocks/NOPE/options/iv-surface").status_code, 404)


if __name__ == "__main__":
    unittest.main()
