import tempfile
import unittest

from app import create_app
from db import Store
from market import MarketEngine


class TestFundamentalAlerts(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.db_path = f.name
        self.pe = {"value": 20.0}
        self.rec = {"value": 3.0}

        def fake_fund(sc):
            return {s: {"market_cap": 1e11, "pe_ratio": self.pe["value"],
                        "dividend_yield": 0.5, "target_mean": 9999.0,
                        "recommendation_mean": self.rec["value"],
                        "analyst_count": 25}
                    for s in sc}

        self.app = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                              auth_required=False, fundamentals_fetcher=fake_fund)
        self.client = self.app.test_client()

    def test_pe_crossing_fires_once(self):
        self.client.post("/api/fundamentals/refresh?market=ALL")  # pe=20 cached
        res = self.client.post("/api/fundamental-alerts", json={
            "symbol": "AAPL", "metric": "pe", "threshold": 25, "direction": "above"})
        self.assertEqual(res.status_code, 201, res.get_json())
        self.assertEqual(res.get_json()["last_value"], 20.0)
        fn = self.app.config["CHECK_FUNDAMENTAL_ALERTS"]
        self.pe["value"] = 30.0
        self.client.post("/api/fundamentals/refresh?market=ALL")  # pe=30 cached
        self.assertTrue(fn(force=True))
        notes = Store(self.db_path).notifications(0)
        self.assertEqual([n["kind"] for n in notes], ["fundamental_alert"])
        fn(force=True)  # inactive now -> no duplicate
        self.assertEqual(len(Store(self.db_path).notifications(0)), 1)

    def test_recommendation_crossing_fires(self):
        self.client.post("/api/fundamentals/refresh?market=ALL")  # rec=3.0 cached
        res = self.client.post("/api/fundamental-alerts", json={
            "symbol": "AAPL", "metric": "recommendation", "threshold": 2.5,
            "direction": "below"})
        self.assertEqual(res.status_code, 201, res.get_json())
        self.assertEqual(res.get_json()["last_value"], 3.0)
        self.assertEqual(self.client.post("/api/fundamental-alerts", json={
            "symbol": "AAPL", "metric": "recommendation", "threshold": 9,
            "direction": "below"}).status_code, 400)
        self.rec["value"] = 1.8  # upgrade crosses below 2.5
        self.client.post("/api/fundamentals/refresh?market=ALL")
        self.assertTrue(self.app.config["CHECK_FUNDAMENTAL_ALERTS"](force=True))
        notes = Store(self.db_path).notifications(0)
        self.assertEqual([n["kind"] for n in notes], ["fundamental_alert"])

    def test_validation_and_delete(self):
        self.assertEqual(self.client.post("/api/fundamental-alerts", json={
            "symbol": "NOPE", "metric": "pe", "threshold": 1,
            "direction": "above"}).status_code, 400)
        self.assertEqual(self.client.post("/api/fundamental-alerts", json={
            "symbol": "AAPL", "metric": "nope", "threshold": 1,
            "direction": "above"}).status_code, 400)
        row = self.client.post("/api/fundamental-alerts", json={
            "symbol": "AAPL", "metric": "pe", "threshold": 25,
            "direction": "above"}).get_json()
        self.assertEqual(self.client.delete(
            f"/api/fundamental-alerts/{row['id']}").status_code, 200)
        self.assertEqual(self.client.delete(
            "/api/fundamental-alerts/9999").status_code, 404)


    def test_new_metric_ranges_and_seeding(self):
        # Out-of-range thresholds are rejected per metric.
        for metric, thr in (("rsi", 150), ("mtf_score", 9), ("news_sentiment", 2),
                            ("iv_percentile", -5)):
            self.assertEqual(self.client.post("/api/fundamental-alerts", json={
                "symbol": "AAPL", "metric": metric, "threshold": thr,
                "direction": "above"}).status_code, 400, metric)
        # RSI alert creation seeds last_value from the live prediction.
        rsi_now = self.client.get("/api/stocks/AAPL/prediction").get_json()[
            "indicators"]["rsi_14"]
        res = self.client.post("/api/fundamental-alerts", json={
            "symbol": "AAPL", "metric": "rsi", "threshold": 30, "direction": "below"})
        self.assertEqual(res.status_code, 201, res.get_json())
        self.assertEqual(res.get_json()["last_value"], rsi_now)
        # IV percentile alert is allowed but unseeded until >=5 snapshots exist.
        res = self.client.post("/api/fundamental-alerts", json={
            "symbol": "AAPL", "metric": "iv_percentile", "threshold": 90,
            "direction": "above"})
        self.assertEqual(res.status_code, 201, res.get_json())
        self.assertIsNone(res.get_json()["last_value"])

    def test_news_sentiment_crossing_fires(self):
        holder = {"sentiment": 0.0}

        def fake_news(sc):
            return {s: [{"title": "story", "sentiment": holder["sentiment"],
                         "published_at": "2026-12-13"}] for s in sc}

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        app = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                         auth_required=False, news_fetcher=fake_news)
        client = app.test_client()
        client.post("/api/stocks/AAPL/news/refresh")
        res = client.post("/api/fundamental-alerts", json={
            "symbol": "AAPL", "metric": "news_sentiment", "threshold": 0.5,
            "direction": "above"})
        self.assertEqual(res.get_json()["last_value"], 0.0)
        holder["sentiment"] = 0.9
        client.post("/api/stocks/AAPL/news/refresh")
        self.assertTrue(app.config["CHECK_FUNDAMENTAL_ALERTS"](force=True))
        notes = Store(f.name).notifications(0)
        self.assertEqual([n["kind"] for n in notes], ["fundamental_alert"])


    def test_iv_percentile_crossing_fires(self):
        holder = {"iv": 50.0}

        def fake_options(sc):
            if "AAPL" not in sc:
                return {}
            return {"AAPL": {"expiry": "2026-12-18", "atm_strike": 340.0,
                             "straddle_mid": 12.5, "implied_move_pct": 3.7,
                             "atm_iv_pct": holder["iv"],
                             "put_call_oi_ratio": 0.8, "current_price": 338.0}}

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        app = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                         auth_required=False, options_fetcher=fake_options)
        client = app.test_client()
        for iv in (50.0, 45.0, 40.0, 35.0, 30.0):  # percentile of latest = 20%
            holder["iv"] = iv
            client.post("/api/stocks/AAPL/options/refresh")
        res = client.post("/api/fundamental-alerts", json={
            "symbol": "AAPL", "metric": "iv_percentile", "threshold": 50,
            "direction": "above"})
        self.assertEqual(res.get_json()["last_value"], 20.0)
        holder["iv"] = 99.0  # percentile jumps to 100%
        client.post("/api/stocks/AAPL/options/refresh")
        self.assertTrue(app.config["CHECK_FUNDAMENTAL_ALERTS"](force=True))
        notes = Store(f.name).notifications(0)
        self.assertEqual([n["kind"] for n in notes], ["fundamental_alert"])


if __name__ == "__main__":
    unittest.main()
