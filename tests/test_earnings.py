import tempfile
import unittest
from datetime import date, timedelta

from app import create_app
from market import MarketEngine


def fake_earnings(symbol_currency):
    out = {}
    for sym in symbol_currency:
        if sym == "AAPL":
            out[sym] = {"next_earnings_date": (date.today() + timedelta(days=10)).isoformat(),
                        "eps_estimate": 1.5,
                        "last_earnings_date": (date.today() - timedelta(days=80)).isoformat(),
                        "last_surprise_pct": 4.0, "avg_abs_surprise_pct": 6.5}
        elif sym == "RELIANCE":
            out[sym] = {"next_earnings_date": (date.today() + timedelta(days=60)).isoformat(),
                        "eps_estimate": 30.0,
                        "last_earnings_date": (date.today() - timedelta(days=3)).isoformat(),
                        "last_surprise_pct": -2.0}
    return out


class TestEarnings(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.market = MarketEngine()
        self.app = create_app(db_path=f.name, market=self.market, start_live=False,
                              auth_required=False, earnings_fetcher=fake_earnings)
        self.client = self.app.test_client()

    def test_refresh_and_get(self):
        before = self.client.get("/api/stocks/AAPL/earnings").get_json()
        self.assertFalse(before["cached"])
        res = self.client.post("/api/stocks/AAPL/earnings/refresh")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["days_to"], 10)
        self.assertEqual(self.client.post(
            "/api/stocks/NOPE/earnings/refresh").status_code, 404)

    def test_prediction_payload_earnings(self):
        self.client.post("/api/stocks/AAPL/earnings/refresh")
        p = self.client.get("/api/stocks/AAPL/prediction").get_json()
        self.assertEqual(p["earnings"]["days_to"], 10)
        self.assertEqual(p["earnings"]["eps_estimate"], 1.5)
        self.assertEqual(p["earnings"]["avg_abs_surprise_pct"], 6.5)
        # 6.5% avg surprise -> widening factor 1 + 0.65 = 1.65
        self.assertEqual(p["earnings"]["widening_factor"], 1.65)
        e30 = next(e for e in p["predictions"] if e["horizon_days"] == 30)
        self.assertEqual(e30["earnings_widening_factor"], 1.65)
        self.assertTrue(p["earnings"]["crosses_horizon"]["30"])
        self.assertFalse(p["earnings"]["crosses_horizon"]["7"])

    def test_post_earnings_window_widens_intervals(self):
        from prediction import predict_symbol

        self.client.post("/api/stocks/RELIANCE/earnings/refresh")
        p = self.client.get("/api/stocks/RELIANCE/prediction").get_json()
        self.assertTrue(p["earnings"]["post_earnings_window"])
        self.assertEqual(p["earnings"]["days_since"], 3)
        self.assertEqual(p["earnings"]["last_surprise_pct"], -2.0)
        raw = predict_symbol("RELIANCE", self.market.closes("RELIANCE"))
        for got, base in zip(p["predictions"], raw["predictions"]):
            self.assertEqual(got["earnings_risk"], "post-earnings")
            self.assertLess(got["low"], base["low"])
            self.assertGreater(got["high"], base["high"])
        # AAPL: last earnings long ago, next in 10d -> crossing only.
        self.client.post("/api/stocks/AAPL/earnings/refresh")
        p = self.client.get("/api/stocks/AAPL/prediction").get_json()
        self.assertFalse(p["earnings"]["post_earnings_window"])
        by_h = {e["horizon_days"]: e["earnings_risk"] for e in p["predictions"]}
        self.assertEqual(by_h[30], "earnings in horizon")
        self.assertIsNone(by_h[1])

    def test_bulk_and_screener_filter(self):
        res = self.client.post("/api/earnings/refresh?market=ALL").get_json()
        self.assertEqual(res["updated"], 2)  # fake provider knows AAPL+RELIANCE only
        rows = self.client.get("/api/screener?earnings_within_days=30").get_json()["results"]
        self.assertEqual([r["symbol"] for r in rows], ["AAPL"])
        self.assertEqual(self.client.get(
            "/api/screener?earnings_within_days=-1").status_code, 400)

    def test_scheduler_due_logic(self):
        fn = self.app.config["REFRESH_EARNINGS"]
        self.assertTrue(fn())   # nothing cached -> due (refresh runs sync here)
        # Fake provider only covers 2 symbols; mark the rest fresh manually.
        data = self.app.config["EARNINGS"]
        from datetime import datetime
        for sym in MarketEngine().symbols():
            data.setdefault(sym, {"fetched_at": datetime.now().isoformat()})
        self.assertFalse(fn())  # all fresh -> not due


if __name__ == "__main__":
    unittest.main()
