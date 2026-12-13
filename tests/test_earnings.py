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

        def fake_history(symbol_currency):
            return {s: [d for d, _ in self.market.dated_closes(s)[::63]]
                    for s in symbol_currency}

        self.app = create_app(db_path=f.name, market=self.market, start_live=False,
                              auth_required=False, earnings_fetcher=fake_earnings,
                              earnings_history_fetcher=fake_history)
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
        # 6.5% avg surprise -> gentle factor 1 + 6.5/20 = 1.325 -> 1.32
        self.assertEqual(p["earnings"]["widening_factor"], 1.32)
        e30 = next(e for e in p["predictions"] if e["horizon_days"] == 30)
        self.assertEqual(e30["earnings_widening_factor"], 1.32)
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


    def test_earnings_coverage_direct_and_endpoint(self):
        from tracking import earnings_coverage

        hist = {s: [d for d, _ in self.market.dated_closes(s)[::63]]
                for s in ("AAPL", "TCS")}
        out = earnings_coverage(self.market, hist, {"AAPL": 6.5, "TCS": 2.0})
        for h in ("1", "7", "30", "90"):
            row = out["by_horizon"][h]
            if h in ("30", "90"):
                self.assertGreater(row["n"], 0, h)
            if row["n"]:
                self.assertTrue(0 <= row["coverage_raw_pct"] <= 100)
                # Widened intervals are supersets of raw ones.
                self.assertGreaterEqual(row["coverage_widened_pct"],
                                        row["coverage_raw_pct"])
        data = self.client.get("/api/earnings-coverage?market=US").get_json()
        self.assertGreater(data["overall"]["n"], 0)
        buckets = data["by_surprise_bucket"]
        self.assertEqual(set(buckets), {"low (<2%)", "mid (2-6%)", "high (>6%)", "unknown"})
        self.assertEqual(sum(b["n"] for b in buckets.values()), data["overall"]["n"])
        body = self.client.get(
            "/api/reports/earnings-coverage.csv?market=US").get_data(as_text=True)
        self.assertIn("coverage_widened_pct", body.splitlines()[0])


    def test_earnings_reactions(self):
        from tracking import earnings_reactions

        hist = {s: [d for d, _ in self.market.dated_closes(s)[::63]]
                for s in ("AAPL", "TCS")}
        out = earnings_reactions(self.market, hist)
        self.assertGreater(out["overall"]["n"], 0)
        self.assertGreaterEqual(out["overall"]["avg_abs_reaction_pct"], 0)
        data = self.client.get("/api/earnings-reactions?market=US").get_json()
        self.assertGreater(data["overall"]["n"], 0)
        self.assertEqual(self.client.get(
            "/api/earnings-reactions?market=XX").status_code, 400)


    def test_earnings_upcoming(self):
        self.client.post("/api/stocks/AAPL/earnings/refresh")
        self.client.post("/api/stocks/RELIANCE/earnings/refresh")
        rows = self.client.get("/api/earnings/upcoming?days=30").get_json()["upcoming"]
        self.assertEqual([r["symbol"] for r in rows], ["AAPL"])
        rows90 = self.client.get("/api/earnings/upcoming?days=90").get_json()["upcoming"]
        self.assertEqual([r["symbol"] for r in rows90], ["AAPL", "RELIANCE"])
        self.assertEqual(self.client.get(
            "/api/earnings/upcoming?days=-1").status_code, 400)


    def test_digest_page_has_earnings_section(self):
        body = self.client.get("/digest").get_data(as_text=True)
        self.assertIn("Upcoming earnings (30d)", body)
        self.assertIn("earnUpcomingRows", body)


    def test_earnings_move_estimate(self):
        from tracking import earnings_move

        hist = [d for d, _ in self.market.dated_closes("AAPL")[::63]]
        move = earnings_move(self.market, "AAPL", hist)
        self.assertIsNotNone(move)
        self.assertGreater(move["avg_abs_reaction_pct"], 0)
        self.assertLess(move["range_low"], move["range_high"])
        # Payload carries it once histories are cached (via coverage call).
        self.client.get("/api/earnings-coverage?market=US")
        p = self.client.get("/api/stocks/AAPL/prediction").get_json()
        self.assertIsNotNone(p["earnings_move"])
        self.assertGreater(p["earnings_move"]["expected_move"], 0)


    def test_earnings_calendar_page(self):
        body = self.client.get("/earnings-calendar").get_data(as_text=True)
        self.assertIn("Earnings Calendar", body)
        self.assertIn('id="daysInput"', body)


    def test_earnings_events_endpoint(self):
        self.client.get("/api/earnings-coverage?market=US")  # ensures histories cached
        data = self.client.get("/api/stocks/AAPL/earnings-events").get_json()
        self.assertTrue(data["events"])
        last = data["events"][-1]
        self.assertIn("reaction_pct", last)
        self.assertIn("trading_date", last)
        stats = data["stats"]
        self.assertEqual(stats["count"], len(data["events"]))
        self.assertIsNotNone(stats["avg_reaction_pct"])
        self.assertGreaterEqual(stats["avg_abs_reaction_pct"], 0)
        self.assertTrue(0 <= stats["positive_rate_pct"] <= 100)
        self.assertEqual(self.client.get(
            "/api/stocks/NOPE/earnings-events").status_code, 404)


    def test_earnings_surprises_cached(self):
        calls = {"n": 0}

        def fake_surprises(symbol_currency):
            calls["n"] += 1
            return {"AAPL": [
                {"date": "2026-10-29", "surprise_pct": 8.25,
                 "eps_actual": 1.62, "eps_estimate": 1.5},
                {"date": "2026-07-30", "surprise_pct": -3.1,
                 "eps_actual": 1.4, "eps_estimate": 1.44}]}

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        client = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                            auth_required=False, earnings_fetcher=fake_earnings,
                            earnings_surprise_fetcher=fake_surprises).test_client()
        client.post("/api/earnings/refresh?market=US")
        data = client.get("/api/stocks/AAPL/earnings-surprises").get_json()
        upcoming = client.get("/api/earnings/upcoming?days=365").get_json()["upcoming"]
        aapl_up = next(r for r in upcoming if r["symbol"] == "AAPL")
        self.assertEqual(aapl_up["eps_surprise_streak"], 1)  # last surprise was a beat
        self.assertEqual(len(data["surprises"]), 2)
        self.assertEqual(data["surprises"][0]["date"], "2026-07-30")  # ascending
        self.assertEqual(data["surprises"][1]["surprise_pct"], 8.25)
        client.get("/api/stocks/AAPL/earnings-surprises")  # cached: no refetch
        self.assertEqual(calls["n"], 1)
        self.assertEqual(client.get(
            "/api/stocks/NOPE/earnings-surprises").status_code, 404)


    def test_surprise_streak(self):
        from tracking import surprise_streak

        def rows(vals):
            return [{"date": f"2026-0{i + 1}-01", "surprise_pct": v}
                    for i, v in enumerate(vals)]

        self.assertEqual(surprise_streak(rows([5.0, -2.0, 3.0, 4.0])), 2)
        self.assertEqual(surprise_streak(rows([5.0, -2.0, -3.0])), -2)
        self.assertEqual(surprise_streak(rows([0.0, None, 1.0])), 1)
        self.assertEqual(surprise_streak(rows([])), 0)
        self.assertEqual(surprise_streak(rows([0.0, 0.0])), 0)


if __name__ == "__main__":
    unittest.main()
