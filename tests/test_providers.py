import math
import os
import random
import sys
import tempfile
import types
import unittest
from datetime import date, timedelta
from unittest import mock

from providers import (BhavcopyProvider, DataProvider, ProviderError,
                       ProviderRegistry, YahooProvider, discover_providers,
                       get_registry, reset_registry, validate_provider)


def _rows(start_price, n=10):
    rng = random.Random(7)
    rows, price = [], start_price
    start = date(2024, 1, 1)
    for i in range(n):
        price *= math.exp(rng.gauss(0.0003, 0.015))
        rows.append({
            "date": (start + timedelta(days=i)).isoformat(),
            "open": round(price * 0.999, 2),
            "high": round(price * 1.01, 2),
            "low": round(price * 0.99, 2),
            "close": round(price, 2),
            "volume": 123456,
        })
    return rows


class _ContractMixin:
    """Shared contract checks run against every reference plugin."""

    def make_provider(self):
        raise NotImplementedError

    def setUp(self):
        self.provider = self.make_provider()

    def test_contract_metadata(self):
        self.assertTrue(validate_provider(self.provider))
        self.assertIsInstance(self.provider.name, str)
        self.assertTrue(self.provider.name)
        self.assertIsInstance(self.provider.priority, (int, float))
        caps = self.provider.capabilities()
        self.assertIsInstance(caps, dict)
        for key in ("daily", "history", "quote"):
            self.assertTrue(caps.get(key), f"{key} capability expected")

    def test_contract_fetch_daily(self):
        data = self.provider.fetch_daily({"AAPL": "USD", "RELIANCE": "INR"})
        self.assertIsInstance(data, dict)
        self.assertIn("AAPL", data)
        rows = data["AAPL"]
        self.assertGreaterEqual(len(rows), 1)
        for row in rows:
            for field in ("date", "open", "high", "low", "close", "volume"):
                self.assertIn(field, row)
            self.assertIsInstance(row["date"], str)
            self.assertTrue(row["date"])
            self.assertIsInstance(row["open"], float)
            self.assertIsInstance(row["high"], float)
            self.assertIsInstance(row["low"], float)
            self.assertIsInstance(row["close"], float)
            self.assertIsInstance(row["volume"], int)

    def test_contract_fetch_history(self):
        rows = self.provider.fetch_history("AAPL", days=3, currency="USD")
        self.assertGreaterEqual(len(rows), 1)
        self.assertLessEqual(len(rows), 3)
        dates = [r["date"] for r in rows]
        self.assertEqual(dates, sorted(dates))

    def test_contract_fetch_quote(self):
        quote = self.provider.fetch_quote("AAPL", currency="USD")
        self.assertEqual(quote["symbol"], "AAPL")
        self.assertEqual(quote["provider"], self.provider.name)
        self.assertIsInstance(quote["price"], float)
        self.assertGreater(quote["price"], 0)


class YahooProviderTests(_ContractMixin, unittest.TestCase):
    def make_provider(self):
        return YahooProvider(daily_fetcher=lambda sc, period="2y": {
            "AAPL": _rows(195.0, 10),
            "RELIANCE": _rows(2900.0, 10),
        })


class BhavcopyProviderTests(_ContractMixin, unittest.TestCase):
    def make_provider(self):
        return BhavcopyProvider(rows={
            "AAPL": _rows(50.0, 5),
            "RELIANCE": _rows(2900.0, 5),
        })


class ProviderBehaviourTests(unittest.TestCase):
    def test_yahoo_default_reuses_realdata_fetch_all_daily(self):
        import realdata

        called = {}

        def fake(sc, period="2y"):
            called["sc"] = sc
            called["period"] = period
            return {"AAPL": _rows(100.0, 4)}

        with mock.patch.object(realdata, "fetch_all_daily", fake):
            p = YahooProvider()
            data = p.fetch_daily({"AAPL": "USD"}, period="1mo")
        self.assertEqual(called["period"], "1mo")
        self.assertEqual(called["sc"], {"AAPL": "USD"})
        self.assertEqual(len(data["AAPL"]), 4)

    def test_bhavcopy_uses_realdata_eod_helpers(self):
        import realdata

        nse = {"RELIANCE": {"date": None, "open": 1.0, "high": 2.0,
                            "low": 0.5, "close": 1.5, "volume": 10}}
        bse = {}
        with mock.patch.object(realdata, "fetch_bhavcopy_nse",
                               return_value=nse) as fnse, \
                mock.patch.object(realdata, "fetch_bhavcopy_bse",
                                  return_value=bse):
            p = BhavcopyProvider(date_iso="2026-12-16", opener=lambda url: b"")
            data = p.fetch_daily({"RELIANCE": "INR"})
        fnse.assert_called_once()
        self.assertEqual(data["RELIANCE"][0]["date"], "2026-12-16")
        self.assertEqual(data["RELIANCE"][0]["close"], 1.5)

    def test_empty_source_raises_provider_error_on_quote(self):
        p = YahooProvider(daily_fetcher=lambda sc, period="2y": {})
        with self.assertRaises(ProviderError):
            p.fetch_quote("AAPL")
        p2 = BhavcopyProvider(rows={})
        with self.assertRaises(ProviderError):
            p2.fetch_quote("AAPL")

    def test_priority_ordering(self):
        class P(DataProvider):
            def __init__(self, name, priority):
                self.name = name
                self.priority = priority

            def capabilities(self):
                return {"daily": True, "history": True, "quote": True}

            def fetch_daily(self, symbol_currency, period="2y"):
                return {}

            def fetch_history(self, symbol, days=30, currency=None):
                return []

            def fetch_quote(self, symbol, currency=None):
                return {}

        reg = ProviderRegistry()
        reg.register(P("late", 50))
        reg.register(P("early", 10))
        reg.register(P("mid", 30))
        self.assertEqual(reg.names(), ["early", "mid", "late"])
        self.assertEqual(reg.default().name, "early")
        self.assertEqual([p.name for p in reg.capable("daily")],
                         ["early", "mid", "late"])
        self.assertIs(reg.get("mid").name, "mid")

    def test_broken_plugin_skipped_and_logged(self):
        module = types.ModuleType("broken_provider_plugin")

        class Exploding(DataProvider):
            name = "exploding"
            priority = 1

            def __init__(self):
                raise RuntimeError("constructor boom")

            def capabilities(self):
                return {"daily": True}

            def fetch_daily(self, symbol_currency, period="2y"):
                return {}

            def fetch_history(self, symbol, days=30, currency=None):
                return []

            def fetch_quote(self, symbol, currency=None):
                return {}

        class MissingMethods:
            name = "incomplete"

        class Good(DataProvider):
            name = "good"
            priority = 5

            def capabilities(self):
                return {"daily": True, "history": True, "quote": True}

            def fetch_daily(self, symbol_currency, period="2y"):
                return {"AAPL": _rows(10.0, 2)}

            def fetch_history(self, symbol, days=30, currency=None):
                return _rows(10.0, 2)

            def fetch_quote(self, symbol, currency=None):
                return {"symbol": symbol, "price": 10.0, "provider": self.name}

        module.PROVIDERS = [Exploding, MissingMethods, Good]
        sys.modules[module.__name__] = module
        try:
            reg = ProviderRegistry()
            with self.assertLogs("providers", level="WARNING") as cm:
                reg.discover(entry_points=False,
                             extra_modules=[module.__name__,
                                            "definitely_missing_provider_xyz"])
            log = "\n".join(cm.output)
            self.assertIn("exploding", log)
            self.assertIn("incomplete", log)
            self.assertIn("definitely_missing_provider_xyz", log)
            self.assertEqual(reg.names(), ["good"])
            self.assertEqual(len(reg.errors), 3)
        finally:
            sys.modules.pop(module.__name__, None)

    def test_entry_point_discovery_isolated(self):
        class ViaEntry(DataProvider):
            name = "via_entry"
            priority = 15

            def capabilities(self):
                return {"daily": True, "history": True, "quote": True}

            def fetch_daily(self, symbol_currency, period="2y"):
                return {}

            def fetch_history(self, symbol, days=30, currency=None):
                return []

            def fetch_quote(self, symbol, currency=None):
                return {}

        class BadEP:
            name = "bad_ep"

            def load(self):
                raise ImportError("missing dependency")

        class GoodEP:
            name = "via_entry"

            def load(self):
                return ViaEntry

        with mock.patch("providers.metadata.entry_points",
                        return_value=[BadEP(), GoodEP()]):
            reg = ProviderRegistry()
            with self.assertLogs("providers", level="WARNING") as cm:
                reg.discover()
            self.assertIn("bad_ep", "\n".join(cm.output))
        self.assertIn("via_entry", reg.names())

    def test_builtin_registry_has_both_reference_plugins_ordered(self):
        reg = discover_providers(entry_points=False, extra_modules=[])
        names = reg.names()
        self.assertIn("yahoo", names)
        self.assertIn("bhavcopy", names)
        self.assertLess(names.index("yahoo"), names.index("bhavcopy"))
        self.assertEqual(reg.get("yahoo").priority, 10)
        self.assertEqual(reg.get("bhavcopy").priority, 20)
        self.assertIs(get_registry(refresh=True).get("yahoo").name, "yahoo")
        reset_registry()

    def test_broken_plugin_cannot_break_app_startup(self):
        from app import create_app

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            db = os.path.join(td, "t.db")
            env = {
                "STOCK_DATA_PROVIDER": "does-not-exist",
                "STOCK_PROVIDER_PLUGINS": "definitely_missing_provider_xyz",
                "STOCK_SECRET_KEY": "test-key",
            }
            with mock.patch.dict(os.environ, env, clear=False):
                app = create_app(db_path=db, market_mode="auto",
                                 fetcher=lambda sc, **kw: {},
                                 start_live=False, auth_required=False)
                client = app.test_client()
                res = client.get("/api/health")
                self.assertEqual(res.status_code, 200)
                self.assertEqual(res.get_json()["status"], "ok")

    def test_market_engine_accepts_provider(self):
        from market import MarketEngine

        class GoodProvider(DataProvider):
            name = "stub"
            priority = 1

            def capabilities(self):
                return {"daily": True, "history": True, "quote": True}

            def fetch_daily(self, symbol_currency, period="2y"):
                return {"AAPL": _rows(200.0, 400)}

            def fetch_history(self, symbol, days=30, currency=None):
                return _rows(200.0, 400)

            def fetch_quote(self, symbol, currency=None):
                return {"symbol": symbol, "price": 200.0, "provider": self.name}

        engine = MarketEngine(mode="auto", provider=GoodProvider())
        self.assertIn("AAPL", engine.real_symbols)

        class BadProvider(GoodProvider):
            name = "badstub"

            def fetch_daily(self, symbol_currency, period="2y"):
                raise ProviderError("upstream down")

        engine2 = MarketEngine(mode="auto", provider=BadProvider())
        self.assertEqual(engine2.real_symbols, [])

    def test_validate_provider_rejects_missing_methods(self):
        class Broken:
            name = "broken"
            priority = 1

        with self.assertRaises(ProviderError):
            validate_provider(Broken())


if __name__ == "__main__":
    unittest.main()
