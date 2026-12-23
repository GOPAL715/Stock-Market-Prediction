import tempfile
import unittest

from app import create_app
from fundamentals import FundamentalsCache
from market import UNIVERSE, MarketEngine


class TestDataQuality(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.db_path = f.name
        self.client = create_app(db_path=f.name, market=MarketEngine(),
                                 start_live=False, auth_required=False).test_client()

    def test_endpoint_shape(self):
        data = self.client.get("/api/data-quality").get_json()
        self.assertEqual(data["summary"]["symbols"], len(UNIVERSE))
        self.assertEqual(data["summary"]["simulated"], len(UNIVERSE))
        self.assertEqual(len(data["rows"]), len(UNIVERSE))
        row = data["rows"][0]
        for key in ("symbol", "data_source", "history_days", "last_date",
                    "fundamentals_cached", "earnings_cached", "source_age_hours",
                    "stale", "jump_pct", "absurd_jump", "missing_bhavcopy_days",
                    "quality_flags"):
            self.assertIn(key, row)
        for key in ("stale_prices", "absurd_jumps", "missing_bhavcopy_days"):
            self.assertIn(key, data["summary"])

    def test_cached_flags_reflect_cache(self):
        cache = FundamentalsCache(self.db_path)
        cache.save("AAPL", {"market_cap": 1.0, "pe_ratio": 10.0, "dividend_yield": 1.0})
        cache.save_earnings("AAPL", {"next_earnings_date": "2027-01-28",
                                     "eps_estimate": 2.0})
        # New app instance reloads caches at startup.
        client = create_app(db_path=self.db_path, market=MarketEngine(),
                            start_live=False, auth_required=False).test_client()
        data = client.get("/api/data-quality").get_json()
        aapl = next(r for r in data["rows"] if r["symbol"] == "AAPL")
        self.assertTrue(aapl["fundamentals_cached"])
        self.assertTrue(aapl["earnings_cached"])
        self.assertEqual(data["summary"]["with_fundamentals"], 1)
        self.assertEqual(client.get("/data-quality").status_code, 200)


    def test_stock_page_has_stale_banner(self):
        body = self.client.get("/stock/AAPL").get_data(as_text=True)
        self.assertIn('id="staleBanner"', body)
        js = self.client.get("/static/js/app.js").get_data(as_text=True)
        self.assertIn("stale", js)  # market rows show a stale chip when >24h
        quality_js = self.client.get("/static/js/data_quality.js").get_data(as_text=True)
        self.assertIn("quality-warning", quality_js)


if __name__ == "__main__":
    unittest.main()
