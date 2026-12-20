import math
import random
import tempfile
import unittest
from datetime import date, timedelta

from app import create_app
from market import MarketEngine
from realdata import PriceCache, yahoo_symbol


def fake_rows(start_price, n=400):
    rng = random.Random(7)
    rows, price = [], start_price
    start = date(2024, 1, 1)
    for i in range(n):
        price *= math.exp(rng.gauss(0.0003, 0.015))
        rows.append({
            "date": (start + timedelta(days=i)).isoformat(),
            "open": round(price * 0.999, 2), "high": round(price * 1.01, 2),
            "low": round(price * 0.99, 2), "close": round(price, 2),
            "volume": 123456,
        })
    return rows


def fake_fetcher(symbol_currency):
    """AAPL + RELIANCE get real-shaped data; INFY gets too little (fallback);
    every other symbol gets nothing (simulated fallback)."""
    return {
        "AAPL": fake_rows(200.0),
        "RELIANCE": fake_rows(3000.0),
        "INFY": fake_rows(1800.0, n=100),
    }


class TestRealMode(unittest.TestCase):
    def setUp(self):
        self.market = MarketEngine(mode="auto", fetcher=fake_fetcher)

    def test_yahoo_symbol_mapping(self):
        self.assertEqual(yahoo_symbol("RELIANCE", "INR"), "RELIANCE.NS")
        self.assertEqual(yahoo_symbol("AAPL", "USD"), "AAPL")
        # TATAMOTORS.NS was delisted in the demerger; PV arm trades as TMPV.NS
        self.assertEqual(yahoo_symbol("TATAMOTORS", "INR"), "TMPV.NS")

    def test_rows_from_frame_adjusts_ohlc(self):
        import pandas as pd

        from realdata import _rows_from_frame

        idx = pd.to_datetime(["2024-01-02", "2024-01-03"])
        frame = pd.DataFrame(
            {"Open": [99.0, 50.0], "High": [101.0, 52.0], "Low": [98.0, 49.0],
             "Close": [100.0, 51.0], "Adj Close": [50.0, 51.0],
             "Volume": [1000, 2000]}, index=idx)
        rows = _rows_from_frame(frame)
        # Pre-split bar scaled by 0.5 so the series is continuous.
        self.assertEqual(rows[0]["close"], 50.0)
        self.assertEqual(rows[0]["open"], 49.5)
        self.assertEqual(rows[0]["high"], 50.5)
        self.assertEqual(rows[1]["close"], 51.0)
        # Without 'Adj Close' the frame passes through unscaled.
        rows2 = _rows_from_frame(frame.drop(columns=["Adj Close"]))
        self.assertEqual(rows2[0]["close"], 100.0)
        # Intraday scaling uses the same helper.
        from realdata import _scaled_ohlc
        o, h, l, c = _scaled_ohlc(
            {"Open": 99.0, "High": 101.0, "Low": 98.0, "Adj Close": 50.0}, 100.0)
        self.assertEqual((o, h, l, c), (49.5, 50.5, 49.0, 50.0))

    def test_bhavcopy_parsers_and_import(self):
        from realdata import (
            PriceCache,
            import_bhavcopy,
            parse_bhavcopy_csv,
            parse_bse_bhavcopy_csv,
        )

        nse_csv = (
            "SYMBOL,SERIES,DATE1,PREVCLOSE,OPEN,HIGH,LOW,CLOSE,LAST,"
            "TOTTRDVOL,TOTTRDVAL\n"
            "RELIANCE,EQ,16-Dec-2026,2900.0,2910.0,2950.0,2905.0,2940.5,"
            "2939.0,1234567,3620000000\n"
            "TCS,BE,16-Dec-2026,3900.0,3910.0,3920.0,3890.0,3905.0,"
            "3904.0,2222,8670000\n"
            "SOMEIDX,XX,16-Dec-2026,1,1,1,1,1,1,1,1\n")
        rows = parse_bhavcopy_csv(nse_csv)
        self.assertEqual(set(rows), {"RELIANCE", "TCS"})  # XX series skipped
        self.assertEqual(rows["RELIANCE"]["close"], 2940.5)
        self.assertEqual(rows["RELIANCE"]["date"], "2026-12-16")
        self.assertEqual(rows["RELIANCE"]["volume"], 1234567)

        bse_csv = (
            "SC_CODE,SC_NAME,SC_GROUP,OPEN,HIGH,LOW,CLOSE,LAST,PREVCLOSE,"
            "NO_OF_SHRS\n"
            "500325,RELIANCE INDS.,A,2910,2951,2906,2941,2940,2900,999\n"
            "999999,UNKNOWN CO,A,10,11,9,10.5,10,10,5\n")
        brows = parse_bse_bhavcopy_csv(
            bse_csv, name_to_symbol={"RELIANCEINDS": "RELIANCE"})
        self.assertEqual(set(brows), {"RELIANCE"})
        self.assertEqual(brows["RELIANCE"]["close"], 2941.0)

        # Import merges into PriceCache without network (fake opener).
        import io as _io
        import zipfile as _zip

        def make_zip(csv_text, inner):
            buf = _io.BytesIO()
            with _zip.ZipFile(buf, "w") as zf:
                zf.writestr(inner, csv_text)
            return buf.getvalue()

        def opener(url):
            if "bseindia" in url:
                return make_zip(bse_csv, "EQ161226_CSV.CSV")
            return make_zip(nse_csv, "cm16DEC2026bhav.csv")

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        cache = PriceCache(f.name)
        result = import_bhavcopy(cache, "2026-12-16",
                                 name_to_symbol={"RELIANCEINDS": "RELIANCE"},
                                 opener=opener)
        self.assertEqual(result["nse"], 2)
        self.assertEqual(result["bse"], 1)
        loaded = cache.load_all(min_rows=1)
        # NSE row wins over BSE for RELIANCE (2940.5 not 2941.0).
        rel = [r for r in loaded["RELIANCE"] if r["date"] == "2026-12-16"]
        self.assertEqual(rel[0]["close"], 2940.5)

    def test_bhavcopy_endpoint(self):
        def fake_bhav(date_iso):
            return {"RELIANCE": {"date": date_iso, "open": 2910.0,
                                 "high": 2950.0, "low": 2905.0,
                                 "close": 2940.5, "volume": 1234567}}

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        client = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                            auth_required=False,
                            bhavcopy_fetcher=fake_bhav).test_client()
        res = client.post("/api/data/bhavcopy", json={"date": "2026-12-16"})
        self.assertEqual(res.status_code, 200, res.get_data(as_text=True)[:200])
        self.assertEqual(res.get_json()["imported_symbols"], 1)
        self.assertEqual(client.post("/api/data/bhavcopy", json={
            "date": "16-12-2026"}).status_code, 400)
        from realdata import PriceCache
        loaded = PriceCache(f.name).load_all(min_rows=1)
        self.assertEqual(loaded["RELIANCE"][0]["close"], 2940.5)

    def test_real_symbols_replace_simulated(self):
        self.assertEqual(self.market.real_symbols, ["AAPL", "RELIANCE"])
        q = self.market.get("RELIANCE")
        self.assertTrue(q["real"])
        self.assertEqual(q["country"], "IN")
        self.assertIn("Yahoo", q["data_source"])
        expected = fake_rows(3000.0)[-1]["close"]
        self.assertEqual(q["price"], expected)

    def test_short_or_missing_history_falls_back(self):
        for sym in ("INFY", "TCS"):
            q = self.market.get(sym)
            self.assertFalse(q["real"], sym)
            self.assertEqual(q["data_source"], "Simulated")

    def test_tick_does_not_move_real_prices(self):
        before = self.market.get("AAPL")["price"]
        for _ in range(5):
            self.market.tick()
        self.assertEqual(self.market.get("AAPL")["price"], before)

    def test_history_uses_real_dates(self):
        hist = self.market.history("AAPL", "1M")
        self.assertEqual(len(hist), 30)
        self.assertEqual(hist[-1]["date"], fake_rows(200.0)[-1]["date"])
        self.assertEqual(hist[-1]["close"], fake_rows(200.0)[-1]["close"])

    def test_ohlc_preserves_real_bars(self):
        bars = self.market.ohlc("AAPL", "1M")
        rows = fake_rows(200.0)
        self.assertEqual(len(bars), 30)
        self.assertEqual(bars[-1]["date"], rows[-1]["date"])
        self.assertEqual(bars[-1]["open"], rows[-1]["open"])
        self.assertEqual(bars[-1]["high"], rows[-1]["high"])
        self.assertEqual(bars[-1]["low"], rows[-1]["low"])
        self.assertEqual(bars[-1]["close"], rows[-1]["close"])
        self.assertEqual(bars[-1]["volume"], rows[-1]["volume"])

    def test_intraday_real_bars(self):
        def fake_intraday(sc):
            return {"AAPL": [
                {"date": "2026-12-11T09:30:00", "open": 200.0, "high": 201.0,
                 "low": 199.0, "close": 200.5, "volume": 1000},
                {"date": "2026-12-11T09:35:00", "open": 200.5, "high": 202.0,
                 "low": 200.0, "close": 201.5, "volume": 1200},
            ]}

        market = MarketEngine(mode="auto", fetcher=fake_fetcher,
                              intraday_fetcher=fake_intraday)
        bars = market.ohlc("AAPL", "1D")
        self.assertEqual(len(bars), 2)
        self.assertEqual(bars[0]["date"], "09:30")
        self.assertEqual(bars[-1]["close"], 201.5)
        points = market.history("AAPL", "1D")
        self.assertEqual(points[-1]["close"], 201.5)
        # Simulated engine ignores intraday fetcher (78 synthetic bars).
        sim = MarketEngine(intraday_fetcher=fake_intraday)
        self.assertEqual(len(sim.ohlc("AAPL", "1D")), 78)

    def test_fetch_intraday_requests_prepost(self):
        import sys
        import types
        from unittest.mock import patch

        import pandas as pd

        seen = {}

        class FakeTicker:
            def __init__(self, ticker):
                self.ticker = ticker

            def history(self, **kwargs):
                seen.update(kwargs)
                idx = pd.to_datetime(["2026-12-11 09:00", "2026-12-11 09:30",
                                      "2026-12-11 16:00", "2026-12-11 19:55"])
                return pd.DataFrame(
                    {"Open": [1, 2, 3, 4], "High": [1, 2, 3, 4],
                     "Low": [1, 2, 3, 4], "Close": [1, 2, 3, 4],
                     "Volume": [10, 10, 10, 10]}, index=idx)

        fake_yf = types.SimpleNamespace(Ticker=FakeTicker)
        from realdata import fetch_intraday

        with patch.dict(sys.modules, {"yfinance": fake_yf}):
            out = fetch_intraday({"AAPL": "USD"})
        self.assertTrue(seen.get("prepost"))
        self.assertEqual(seen.get("interval"), "5m")
        rows = out["AAPL"]
        self.assertEqual(rows[0]["date"], "2026-12-11T09:00:00")  # pre-market bar kept
        self.assertEqual(rows[-1]["date"], "2026-12-11T19:55:00")  # post-market kept

    def test_fetcher_failure_in_auto_mode_falls_back(self):
        def boom(_):
            raise RuntimeError("network down")

        market = MarketEngine(mode="auto", fetcher=boom)
        self.assertEqual(market.real_symbols, [])
        self.assertGreater(market.get("AAPL")["price"], 0)

    def test_health_reports_mode_and_sources(self):
        db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        db.close()
        client = create_app(db_path=db.name, market=self.market,
                            start_live=False).test_client()
        health = client.get("/api/health").get_json()
        self.assertEqual(health["mode"], "auto")
        self.assertEqual(health["real_symbols"], 2)
        self.assertEqual(health["simulated_symbols"], health["symbols"] - 2)


class TestPriceCache(unittest.TestCase):
    def setUp(self):
        self.db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.db.close()
        self.cache = PriceCache(self.db.name)

    def test_save_load_and_staleness(self):
        self.cache.save_all({"AAPL": fake_rows(200.0)})
        loaded = self.cache.load_all(min_rows=340)
        self.assertEqual(len(loaded["AAPL"]), 400)
        self.assertFalse(self.cache.is_stale("AAPL"))
        self.assertTrue(self.cache.is_stale("MSFT"))  # never fetched
        self.assertEqual(self.cache.count_symbols(), 1)

    def test_fresh_cache_skips_network_at_startup(self):
        self.cache.save_all({"AAPL": fake_rows(200.0)})
        calls = []

        def recording_fetcher(sc):
            calls.append(sc)
            return {}

        market = MarketEngine(mode="auto", fetcher=recording_fetcher, cache=self.cache)
        self.assertEqual(calls, [])  # served entirely from cache
        self.assertEqual(market.real_symbols, ["AAPL"])
        self.assertEqual(market.get("AAPL")["price"], fake_rows(200.0)[-1]["close"])

    def test_stale_cache_defers_fetch_to_background(self):
        import sqlite3
        import threading

        self.cache.save_all({"AAPL": fake_rows(200.0)})
        conn = sqlite3.connect(self.db.name)
        conn.execute("UPDATE price_cache_meta SET fetched_at = '2000-01-01T00:00:00'")
        conn.commit(); conn.close()
        gate = threading.Event()

        def slow_fetcher(sc, period="2y"):
            gate.wait(10)
            return {"AAPL": fake_rows(300.0)}

        market = MarketEngine(mode="auto", fetcher=slow_fetcher, cache=self.cache)
        # Startup returned immediately, serving the cached (stale) price
        # while the refresh is still blocked in the background.
        self.assertIsNotNone(market._defer_thread)
        self.assertTrue(market._defer_thread.is_alive())
        self.assertEqual(market.get("AAPL")["price"], fake_rows(200.0)[-1]["close"])
        gate.set()
        market._defer_thread.join(10)
        self.assertEqual(market.get("AAPL")["price"], fake_rows(300.0)[-1]["close"])

    def test_refresh_merges_short_window(self):
        full = fake_rows(200.0)
        last_date = date.fromisoformat(full[-1]["date"])
        tail = [{"date": (last_date + timedelta(days=i + 1)).isoformat(),
                 "open": 999.0, "high": 999.0, "low": 999.0, "close": 999.0,
                 "volume": 1} for i in range(3)]

        def fetcher(sc, period="2y"):
            return {"AAPL": full if period == "2y" else tail}

        market = MarketEngine(mode="auto", fetcher=fetcher)
        self.assertEqual(market.get("AAPL")["price"], full[-1]["close"])
        market._refresh_real()
        closes = market.closes("AAPL")
        self.assertEqual(len(closes), 403)
        self.assertEqual(closes[-1], 999.0)
        self.assertEqual(market.get("AAPL")["price"], 999.0)
        self.assertEqual(market.history("AAPL", "1M")[-1]["date"], tail[-1]["date"])


if __name__ == "__main__":
    unittest.main()
