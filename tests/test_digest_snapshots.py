import sqlite3
import tempfile
import unittest

from app import create_app
from db import Store
from market import MarketEngine
from tracking import compare_snapshots


class TestCompareSnapshots(unittest.TestCase):
    def test_deltas_added_removed(self):
        prev = {
            "generated_at": "2026-01-01T00:00:00",
            "watchlist": [
                {"symbol": "AAPL", "change_pct_30d": 2.0, "signal": "Neutral",
                 "mtf_alignment": "Mixed", "mtf_score": 0, "news_sentiment": 0.1,
                 "iv_percentile_pct": 20.0, "analyst_recommendation": 3.2,
                 "target_upside_pct": -20.0},
                {"symbol": "TSLA", "change_pct_30d": -1.0, "signal": "Bearish"},
            ],
            "portfolio_forecast": {"by_currency": {"USD": {"predicted_value": 100.0}}},
            "sector_leaders": [
                {"sector": "Technology", "country": "US", "symbol": "MSFT",
                 "relative_change_pct": 3.0},
                {"sector": "Finance", "country": "IN", "symbol": "SBIN",
                 "relative_change_pct": 1.0},
            ],
            "accuracy": {"directional_accuracy_pct": 50.0, "mape_pct": 8.0},
        }
        cur = {
            "generated_at": "2026-01-08T00:00:00",
            "watchlist": [
                {"symbol": "AAPL", "change_pct_30d": 3.5, "signal": "Bullish",
                 "mtf_alignment": "Aligned bullish", "mtf_score": 2,
                 "news_sentiment": 0.8, "iv_percentile_pct": 85.0,
                 "analyst_recommendation": 1.9, "target_upside_pct": 35.0},
                {"symbol": "NVDA", "change_pct_30d": 1.0, "signal": "Bullish"},
            ],
            "portfolio_forecast": {"by_currency": {"USD": {"predicted_value": 110.0}}},
            "sector_leaders": [
                {"sector": "Technology", "country": "US", "symbol": "AAPL",
                 "relative_change_pct": 5.0},
            ],
            "accuracy": {"directional_accuracy_pct": 55.0, "mape_pct": 7.0},
        }
        out = compare_snapshots(prev, cur)
        self.assertEqual(out["added"], ["NVDA"])
        self.assertEqual(out["removed"], ["TSLA"])
        self.assertEqual(out["watchlist"][0]["delta_pct_points"], 1.5)
        self.assertEqual(out["watchlist"][0]["prev_iv_percentile_pct"], 20.0)
        self.assertEqual(out["watchlist"][0]["curr_iv_percentile_pct"], 85.0)
        self.assertEqual(out["watchlist"][0]["prev_news_sentiment"], 0.1)
        self.assertEqual(out["watchlist"][0]["curr_news_sentiment"], 0.8)
        self.assertEqual(out["portfolio_by_currency"]["USD"]["delta"], 10.0)
        self.assertEqual(out["accuracy"]["delta_pct_points"], 5.0)
        leaders = {(l["sector"], l["country"]): l for l in out["sector_leaders"]}
        self.assertEqual(leaders[("Technology", "US")]["delta_pct_points"], 2.0)
        self.assertEqual(leaders[("Technology", "US")]["curr_symbol"], "AAPL")
        self.assertIsNone(leaders[("Finance", "IN")]["curr_symbol"])
        self.assertIsNone(leaders[("Finance", "IN")]["delta_pct_points"])
        self.assertEqual(out["mtf_changes"], [{
            "symbol": "AAPL", "prev_alignment": "Mixed",
            "curr_alignment": "Aligned bullish", "prev_score": 0, "curr_score": 2}])
        self.assertEqual(out["sentiment_changes"], [{
            "symbol": "AAPL", "prev_sentiment": 0.1, "curr_sentiment": 0.8,
            "delta": 0.7}])
        self.assertEqual(out["iv_changes"], [{
            "symbol": "AAPL", "prev_percentile": 20.0, "curr_percentile": 85.0,
            "delta": 65.0}])
        self.assertEqual(out["rec_changes"], [{
            "symbol": "AAPL", "prev_recommendation": 3.2,
            "curr_recommendation": 1.9, "delta": -1.3}])
        self.assertEqual(out["upside_changes"], [{
            "symbol": "AAPL", "prev_upside_pct": -20.0, "curr_upside_pct": 35.0,
            "delta": 55.0}])


class TestDigestSnapshots(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.db_path = f.name
        self.app = create_app(db_path=f.name, market=MarketEngine(), start_live=False)
        self.client = self.app.test_client()
        self.client.post("/register", data={"username": "alice", "password": "password123"})
        self.client.post("/api/watchlist", json={"symbol": "AAPL"})

    def test_snapshot_and_compare_flow(self):
        self.assertEqual(self.client.get("/api/digests/compare").get_json()["current"], None)
        res = self.client.post("/api/digests/snapshot")
        self.assertEqual(res.status_code, 201)
        snaps = self.client.get("/api/digests/snapshots").get_json()
        self.assertEqual(len(snaps), 1)
        one = self.client.get("/api/digests/compare").get_json()
        self.assertIsNone(one["previous"])
        self.client.post("/api/digests/snapshot")
        data = self.client.get("/api/digests/compare").get_json()
        self.assertIsNotNone(data["previous"])
        row = data["comparison"]["watchlist"][0]
        self.assertEqual(row["symbol"], "AAPL")
        self.assertEqual(row["delta_pct_points"], 0.0)  # static simulated prices

    def test_leader_change_creates_notification(self):
        store = Store(self.db_path)
        uid = store.get_user_by_name("alice")["id"]
        fake_prev = {
            "generated_at": "2026-01-01T00:00:00", "horizon_days": 30,
            "watchlist": [], "portfolio_forecast": {"by_currency": {}},
            "sector_leaders": [{"sector": "Technology", "country": "US",
                                "symbol": "ZZZ", "relative_change_pct": 9.0}],
            "accuracy": {"total": 0, "matured": 0, "pending": 0,
                         "directional_accuracy_pct": None, "mape_pct": None},
        }
        store.save_digest_snapshot(uid, 30, fake_prev)
        self.client.post("/api/digests/snapshot")  # current leaders differ from ZZZ
        notes = store.notifications(uid)
        leader_notes = [n for n in notes if n["kind"] == "sector_leader"
                        and "Technology" in n["title"]]
        self.assertEqual(len(leader_notes), 1)
        self.assertIn("ZZZ", leader_notes[0]["body"])

    def test_mtf_change_creates_notification(self):
        store = Store(self.db_path)
        uid = store.get_user_by_name("alice")["id"]
        curr = self.client.get("/api/stocks/AAPL/prediction").get_json()[
            "multi_timeframe"]["alignment"]
        other = next(a for a in ("Aligned bullish", "Aligned bearish",
                                 "Divergent", "Mixed") if a != curr)
        fake_prev = {
            "generated_at": "2026-01-01T00:00:00", "horizon_days": 30,
            "watchlist": [{"symbol": "AAPL", "change_pct_30d": 1.0,
                           "signal": "Neutral", "mtf_alignment": other,
                           "mtf_score": 0}],
            "portfolio_forecast": {"by_currency": {}}, "sector_leaders": [],
            "accuracy": {"total": 0, "matured": 0, "pending": 0,
                         "directional_accuracy_pct": None, "mape_pct": None},
        }
        store.save_digest_snapshot(uid, 30, fake_prev)
        self.client.post("/api/digests/snapshot")
        notes = [n for n in store.notifications(uid) if n["kind"] == "mtf_change"]
        self.assertEqual(len(notes), 1)
        self.assertIn(other, notes[0]["body"])
        self.assertIn(curr, notes[0]["body"])

    def test_sentiment_swing_creates_notification(self):
        def fake_news(sc):
            return {s: [{"title": "story", "sentiment": -0.8,
                         "published_at": "2026-12-13"}] for s in sc}

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        app = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                         auth_required=False, news_fetcher=fake_news)
        client = app.test_client()
        client.post("/api/stocks/AAPL/news/refresh")  # sentiment -0.8 cached
        store = Store(f.name)
        client.post("/api/watchlist", json={"symbol": "AAPL"})
        fake_prev = {
            "generated_at": "2026-01-01T00:00:00", "horizon_days": 30,
            "watchlist": [{"symbol": "AAPL", "change_pct_30d": 1.0,
                           "signal": "Neutral", "news_sentiment": 0.8}],
            "portfolio_forecast": {"by_currency": {}}, "sector_leaders": [],
            "accuracy": {"total": 0, "matured": 0, "pending": 0,
                         "directional_accuracy_pct": None, "mape_pct": None},
        }
        store.save_digest_snapshot(0, 30, fake_prev)
        client.post("/api/digests/snapshot")
        notes = [n for n in store.notifications(0)
                 if n["kind"] == "sentiment_swing"]
        self.assertEqual(len(notes), 1)
        self.assertIn("AAPL", notes[0]["title"])

    def test_iv_jump_creates_notification(self):
        holder = {"iv": 30.0}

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
        for iv in (30.0, 35.0, 40.0, 45.0, 99.0):  # latest percentile = 100%
            holder["iv"] = iv
            client.post("/api/stocks/AAPL/options/refresh")
        client.post("/api/watchlist", json={"symbol": "AAPL"})
        store = Store(f.name)
        fake_prev = {
            "generated_at": "2026-01-01T00:00:00", "horizon_days": 30,
            "watchlist": [{"symbol": "AAPL", "change_pct_30d": 1.0,
                           "signal": "Neutral", "iv_percentile_pct": 20.0}],
            "portfolio_forecast": {"by_currency": {}}, "sector_leaders": [],
            "accuracy": {"total": 0, "matured": 0, "pending": 0,
                         "directional_accuracy_pct": None, "mape_pct": None},
        }
        store.save_digest_snapshot(0, 30, fake_prev)
        client.post("/api/digests/snapshot")
        notes = [n for n in store.notifications(0) if n["kind"] == "iv_jump"]
        self.assertEqual(len(notes), 1)
        self.assertIn("AAPL", notes[0]["title"])
        self.assertIn("100.0", notes[0]["body"])

    def test_rec_change_creates_notification(self):
        def fake_fund(sc):
            return {s: {"market_cap": 1e11, "pe_ratio": 20.0,
                        "dividend_yield": 0.5, "recommendation_mean": 1.9,
                        "analyst_count": 25} for s in sc}

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        app = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                         auth_required=False, fundamentals_fetcher=fake_fund)
        client = app.test_client()
        client.post("/api/fundamentals/refresh?market=US")  # rec 1.9 cached
        client.post("/api/watchlist", json={"symbol": "AAPL"})
        store = Store(f.name)
        fake_prev = {
            "generated_at": "2026-01-01T00:00:00", "horizon_days": 30,
            "watchlist": [{"symbol": "AAPL", "change_pct_30d": 1.0,
                           "signal": "Neutral", "analyst_recommendation": 3.2}],
            "portfolio_forecast": {"by_currency": {}}, "sector_leaders": [],
            "accuracy": {"total": 0, "matured": 0, "pending": 0,
                         "directional_accuracy_pct": None, "mape_pct": None},
        }
        store.save_digest_snapshot(0, 30, fake_prev)
        client.post("/api/digests/snapshot")
        notes = [n for n in store.notifications(0) if n["kind"] == "rec_change"]
        self.assertEqual(len(notes), 1)
        self.assertIn("AAPL", notes[0]["title"])
        self.assertIn("1.9", notes[0]["body"])

    def test_upside_change_creates_notification(self):
        price = MarketEngine().get("AAPL")["price"]

        def fake_fund(sc):
            return {s: {"market_cap": 1e11, "pe_ratio": 20.0,
                        "dividend_yield": 0.5, "target_mean": price * 1.5}
                    for s in sc}

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        app = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                         auth_required=False, fundamentals_fetcher=fake_fund)
        client = app.test_client()
        client.post("/api/fundamentals/refresh?market=US")  # upside +50% cached
        client.post("/api/watchlist", json={"symbol": "AAPL"})
        store = Store(f.name)
        fake_prev = {
            "generated_at": "2026-01-01T00:00:00", "horizon_days": 30,
            "watchlist": [{"symbol": "AAPL", "change_pct_30d": 1.0,
                           "signal": "Neutral", "target_upside_pct": -20.0}],
            "portfolio_forecast": {"by_currency": {}}, "sector_leaders": [],
            "accuracy": {"total": 0, "matured": 0, "pending": 0,
                         "directional_accuracy_pct": None, "mape_pct": None},
        }
        store.save_digest_snapshot(0, 30, fake_prev)
        client.post("/api/digests/snapshot")
        notes = [n for n in store.notifications(0) if n["kind"] == "upside_change"]
        self.assertEqual(len(notes), 1)
        self.assertIn("AAPL", notes[0]["title"])

    def test_scheduler_due_and_throttle(self):
        self.client.post("/api/digests/snapshot")
        conn = sqlite3.connect(self.db_path)
        conn.execute("UPDATE digest_snapshots SET created_at = '2000-01-01 00:00:00'")
        conn.commit(); conn.close()
        fn = self.app.config["SNAPSHOT_DIGEST"]
        self.assertTrue(fn())          # stale -> creates a fresh snapshot
        self.assertFalse(fn())         # throttled within the hour
        self.assertEqual(len(Store(self.db_path).digest_snapshots(1)), 2)


if __name__ == "__main__":
    unittest.main()
