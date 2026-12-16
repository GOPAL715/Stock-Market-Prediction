import unittest

from market import RANGES, UNIVERSE, MarketEngine


class TestMarketEngine(unittest.TestCase):
    def setUp(self):
        self.market = MarketEngine()

    def test_get_known_symbol(self):
        q = self.market.get("AAPL")
        self.assertEqual(q["name"], "Apple Inc.")
        self.assertGreater(q["price"], 0)
        self.assertEqual(len(q["sparkline"]), 20)

    def test_get_unknown_symbol(self):
        self.assertIsNone(self.market.get("NOPE"))

    def test_history_is_deterministic_and_sized(self):
        a = self.market.history("TCS", "1M")
        b = self.market.history("tcs", "1M")
        self.assertEqual(a, b)
        self.assertEqual(len(a), RANGES["1M"])

    def test_history_ranges(self):
        for r, days in RANGES.items():
            if r == "1D":
                self.assertEqual(len(self.market.history("INFY", r)), 78)
            else:
                self.assertEqual(len(self.market.history("INFY", r)), days)

    def test_list_search_and_sort(self):
        rows = self.market.list_all(query="tata")
        self.assertEqual({r["symbol"] for r in rows},
                         {"TCS", "TATAMOTORS", "TMPV", "TMCV", "TATACHEM",
                          "TATACOMM", "TATACONSUM", "TATAELXSI", "TATAPOWER",
                          "TATASTEEL", "TATATECH", "TATAINVEST", "TATACAP", "TTML"})
        rows = self.market.list_all(sort="price", order="asc")
        prices = [r["price"] for r in rows]
        self.assertEqual(prices, sorted(prices))

    def test_tick_moves_prices(self):
        before = self.market.get("NVDA")["price"]
        for _ in range(50):
            self.market.tick()
        self.assertNotEqual(before, self.market.get("NVDA")["price"])

    def test_peer_basket(self):
        closes, peers = self.market.peer_basket_closes("AAPL")
        self.assertGreaterEqual(len(peers), 8)  # other US Technology names
        self.assertNotIn("AAPL", peers)
        for p in peers:
            q = self.market.get(p)
            self.assertEqual((q["country"], q["sector"]), ("US", "Technology"))
        self.assertEqual(len(closes), 1835)
        self.assertAlmostEqual(closes[0], 100.0, places=3)
        self.assertTrue(all(c > 0 for c in closes[:50]))
        # RELIANCE has many India Energy peers (NTPC, POWERGRID, ...).
        closes, peers = self.market.peer_basket_closes("RELIANCE")
        self.assertIn("NTPC", peers)
        self.assertIn("POWERGRID", peers)
        for p in peers:
            q = self.market.get(p)
            self.assertEqual((q["country"], q["sector"]), ("IN", "Energy"))
        self.assertIsNotNone(closes)
        # JSWSTEEL now has India Metals peers in the expanded universe.
        closes, peers = self.market.peer_basket_closes("JSWSTEEL")
        self.assertIsNotNone(closes)
        self.assertTrue(peers)
        for p in peers:
            q = self.market.get(p)
            self.assertEqual((q["country"], q["sector"]), ("IN", "Metals"))

    def test_ohlc_aggregation(self):
        daily = self.market.ohlc("AAPL", "1Y")
        weekly = self.market.ohlc("AAPL", "1Y", agg="week")
        monthly = self.market.ohlc("AAPL", "1Y", agg="month")
        self.assertLess(len(weekly), len(daily))
        self.assertTrue(12 <= len(monthly) <= 13)
        for bars in (weekly, monthly):
            for b in bars:
                self.assertGreaterEqual(b["high"], max(b["open"], b["close"]))
                self.assertLessEqual(b["low"], min(b["open"], b["close"]))
                self.assertGreater(b["volume"], 0)
            # Aggregated close of the last bar equals the last daily close;
            # its label is the group's first date (<= last daily date).
            self.assertEqual(bars[-1]["close"], daily[-1]["close"])
            self.assertLessEqual(bars[-1]["date"], daily[-1]["date"])

    def test_country_basket(self):
        dated = self.market.country_basket_dated("US")
        self.assertIsNotNone(dated)
        self.assertGreater(len(dated), 340)
        self.assertAlmostEqual(dated[0][1], 100.0, places=3)

    def test_asset_universe(self):
        for sym in ("BTCUSD", "ETHUSD", "EURUSD", "USDJPY", "ES1", "GC1",
                    "NIFTY", "BANKNIFTY", "SPX", "VIX",
                    "SPY", "QQQ", "GLD", "INDA", "LTCUSD", "AVAXUSD",
                    "NZDUSD", "EURJPY", "USDSEK", "USDNOK",
                    "MCXGOLD", "MCXCRUDE"):
            self.assertTrue(self.market.has(sym), sym)
            q = self.market.get(sym)
            self.assertIsNotNone(q, sym)
            self.assertGreater(q["price"], 0, sym)
        sectors = MarketEngine.sectors()
        for s in ("Crypto", "Forex", "Futures", "Indices", "ETF"):
            self.assertIn(s, sectors)
        self.assertEqual(UNIVERSE["BTCUSD"][1], "Crypto")
        self.assertEqual(UNIVERSE["NIFTY"][1], "Indices")
        # JPY/CHF quotes must not break list_all market filtering.
        rows = self.market.list_all(market="ALL", query="USDJPY")
        self.assertEqual([r["symbol"] for r in rows], ["USDJPY"])
        self.assertEqual(rows[0]["currency"], "JPY")

    def test_asset_yahoo_mapping(self):
        from realdata import yahoo_symbol
        self.assertEqual(yahoo_symbol("BTCUSD", "USD"), "BTC-USD")
        self.assertEqual(yahoo_symbol("EURUSD", "USD"), "EURUSD=X")
        self.assertEqual(yahoo_symbol("ES1", "USD"), "ES=F")
        self.assertEqual(yahoo_symbol("LTCUSD", "USD"), "LTC-USD")
        self.assertEqual(yahoo_symbol("USDSEK", "SEK"), "USDSEK=X")
        self.assertEqual(yahoo_symbol("SPY", "USD"), "SPY")
        self.assertEqual(yahoo_symbol("NIFTY", "INR"), "^NSEI")
        self.assertEqual(yahoo_symbol("VIX", "USD"), "^VIX")

    def test_universe_currencies(self):
        self.assertEqual(UNIVERSE["RELIANCE"][2], "INR")
        self.assertEqual(UNIVERSE["AAPL"][2], "USD")


if __name__ == "__main__":
    unittest.main()
