import tempfile
import unittest

from i18n import (
    DEFAULT_FX_TO_USD,
    FXRateCache,
    catalogue,
    convert_fx,
    format_currency,
    translate,
)


class I18nTests(unittest.TestCase):
    def test_translation_falls_back_to_english_never_raw_keys(self):
        self.assertEqual(translate("portfolio.title", "es"), "Cartera")
        self.assertEqual(translate("portfolio.title", "xx"), "Portfolio")
        # a key missing from both catalogues is humanised, not shown raw
        out = translate("some.unknown_key", "hi")
        self.assertNotIn(".", out)
        self.assertNotIn("_", out)
        self.assertEqual(translate("portfolio.title", "hi"),
                         catalogue("hi")["portfolio.title"])
        self.assertEqual(set(catalogue("hi")), set(catalogue("en")))

    def test_fx_reconciliation_hand_calculated(self):
        # 1000 USD at 84 INR/USD = 84,000 INR; and back again.
        self.assertEqual(convert_fx(1000, "USD", "INR"), 84000.0)
        self.assertEqual(convert_fx(84000, "INR", "USD"), 1000.0)
        # Cross rate: EUR -> INR = 1.08 * 84 = 90.72 per EUR.
        self.assertEqual(convert_fx(100, "EUR", "INR"), 9072.0)
        with self.assertRaises(ValueError):
            convert_fx(1, "USD", "ABC")
        self.assertEqual(DEFAULT_FX_TO_USD["USD"], 1.0)

    def test_fx_cache_ttl_and_provider_failure(self):
        calls = []
        rates = {"EUR": 1.2}
        cache = FXRateCache(ttl_s=10, provider=lambda: calls.append(1) or rates)
        self.assertEqual(cache.convert(100, "EUR", "USD", now=0), 120.0)
        cache.rates(now=5)
        self.assertEqual(len(calls), 1)  # still cached
        cache.rates(now=11)
        self.assertEqual(len(calls), 2)  # TTL expired

        def boom():
            raise RuntimeError("provider down")

        fallback = FXRateCache(ttl_s=10, provider=boom)
        self.assertEqual(fallback.rates(now=0), DEFAULT_FX_TO_USD)

    def test_format_currency(self):
        self.assertEqual(format_currency(1234.5, "USD"), "$1,234.50")
        self.assertIn("1,234.50", format_currency(1234.5, "INR"))
        self.assertEqual(format_currency(None, "USD"), "$--")

    def test_selector_persists_per_user_and_route(self):
        from app import create_app
        from market import MarketEngine
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        app = create_app(db_path=tmp.name, market=MarketEngine(mode="simulated"),
                         start_live=False, auth_required=False)
        client = app.test_client()
        d = client.get("/api/i18n").get_json()
        self.assertEqual((d["locale"], d["currency"]), ("en", "USD"))
        client.put("/api/account/settings",
                   json={"locale": "es", "display_currency": "INR"})
        d = client.get("/api/i18n").get_json()
        self.assertEqual((d["locale"], d["currency"]), ("es", "INR"))
        self.assertEqual(d["strings"]["portfolio.title"], "Cartera")
        self.assertEqual(d["display_example"], "₹103,703.04")  # 1234.56 * 84
        self.assertEqual(client.put("/api/account/settings",
                                    json={"locale": "xx"}).status_code, 400)


if __name__ == "__main__":
    unittest.main()
