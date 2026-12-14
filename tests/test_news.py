import tempfile
import unittest

from app import create_app
from fundamentals import sentiment_score
from market import MarketEngine


def fake_news(symbol_currency):
    return {s: [{"title": "Profits beat estimates as growth surges",
                 "publisher": "Wire", "link": "https://example.com/a",
                 "published_at": "2026-12-11T10:00:00", "summary": "Strong quarter",
                 "sentiment": sentiment_score("Profits beat estimates as growth surges")}]
            for s in symbol_currency}


class TestNews(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.app = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                              auth_required=False, news_fetcher=fake_news)
        self.client = self.app.test_client()

    def test_sentiment(self):
        self.assertGreater(sentiment_score("profits beat estimates growth"), 0)
        self.assertLess(sentiment_score("miss cuts plunge"), 0)
        self.assertEqual(sentiment_score("neutral headline here"), 0.0)

    def test_refresh_and_get(self):
        before = self.client.get("/api/stocks/AAPL/news").get_json()
        self.assertFalse(before["cached"])
        res = self.client.post("/api/stocks/AAPL/news/refresh")
        self.assertEqual(res.status_code, 200)
        items = res.get_json()["items"]
        self.assertEqual(len(items), 1)
        self.assertGreater(items[0]["sentiment"], 0)
        self.assertEqual(self.client.get("/api/stocks/NOPE/news").status_code, 404)


    def test_screener_news_sentiment_filter(self):
        self.client.post("/api/stocks/AAPL/news/refresh")
        rows = self.client.get("/api/screener?min_news_sentiment=0.3").get_json()["results"]
        self.assertEqual([r["symbol"] for r in rows], ["AAPL"])
        self.assertGreater(rows[0]["news_sentiment"], 0.3)
        self.assertEqual(self.client.get(
            "/api/screener?min_news_sentiment=2").status_code, 400)


    def test_trending_news(self):
        from datetime import date, timedelta

        from tracking import trending_news

        today = date.today().isoformat()
        fake_data = {"AAPL": {"items": [
            {"title": "Beat estimates", "published_at": today, "sentiment": 0.8},
            {"title": "Growth surges", "published_at": today, "sentiment": 0.6},
        ]}, "MSFT": {"items": [
            {"title": "Old story", "published_at": "2020-01-01", "sentiment": 0.1},
        ]}}
        out = trending_news(fake_data, self.market if hasattr(self, "market")
                            else MarketEngine(), days=7)
        self.assertEqual(out["trending"][0]["symbol"], "AAPL")
        self.assertEqual(out["trending"][0]["mentions"], 2)
        # Endpoint after a refresh surfaces the same symbol (+ atm_iv_pct key).
        self.client.post("/api/stocks/AAPL/news/refresh")
        data = self.client.get("/api/trending-news?days=30").get_json()
        self.assertTrue(any(r["symbol"] == "AAPL" for r in data["trending"]))
        self.assertTrue(all("atm_iv_pct" in r for r in data["trending"]))
        self.assertTrue(all("iv_percentile_pct" in r for r in data["trending"]))
        self.assertEqual(self.client.get("/api/trending-news?days=99").status_code, 400)


if __name__ == "__main__":
    unittest.main()
