import tempfile
import unittest

from app import create_app
from market import MarketEngine


class TestScreenerApi(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.client = create_app(db_path=f.name, market=MarketEngine(),
                                 start_live=False, auth_required=False).test_client()

    def get(self, qs=""):
        return self.client.get(f"/api/screener?{qs}")

    def test_default_returns_all_sorted_by_predicted_change(self):
        data = self.get().get_json()
        self.assertEqual(data["count"], 30)
        changes = [r["change_pct"] for r in data["results"]]
        self.assertEqual(changes, sorted(changes, reverse=True))

    def test_market_filter(self):
        data = self.get("market=IN").get_json()
        self.assertEqual(data["count"], 14)
        self.assertTrue(all(r["country"] == "IN" for r in data["results"]))

    def test_signal_filter(self):
        data = self.get("signal=bullish").get_json()
        self.assertTrue(all(r["signal"] == "Bullish" for r in data["results"]))

    def test_rsi_range_filter(self):
        data = self.get("min_rsi=40&max_rsi=60").get_json()
        self.assertTrue(all(40 <= r["rsi_14"] <= 60 for r in data["results"]))

    def test_change_filter_and_sort_asc(self):
        data = self.get("min_change_pct=0&sort=change_pct&order=asc").get_json()
        self.assertTrue(all(r["change_pct"] >= 0 for r in data["results"]))
        changes = [r["change_pct"] for r in data["results"]]
        self.assertEqual(changes, sorted(changes))

    def test_trend_and_confidence_filters(self):
        data = self.get("trend=uptrend").get_json()
        self.assertTrue(all(r["trend"] == "Uptrend" for r in data["results"]))

    def test_validation(self):
        for qs in ("horizon=3", "market=XX", "signal=hot", "confidence=highh",
                   "sort=name", "min_rsi=70&max_rsi=30", "min_rsi=101",
                   "min_change_pct=5&max_change_pct=-5", "min_rsi=abc"):
            self.assertEqual(self.get(qs).status_code, 400, qs)

    def test_sector_filter(self):
        data = self.get("sector=Technology").get_json()
        self.assertEqual(data["count"], 11)
        self.assertTrue(all(r["sector"] == "Technology" for r in data["results"]))
        india_fin = self.get("sector=Finance&market=IN").get_json()
        self.assertTrue(all(r["country"] == "IN" and r["sector"] == "Finance"
                            for r in india_fin["results"]))
        self.assertEqual(self.get("sector=Wizardry").status_code, 400)

    def test_screener_page_loads(self):
        self.assertEqual(self.client.get("/screener").status_code, 200)


if __name__ == "__main__":
    unittest.main()
