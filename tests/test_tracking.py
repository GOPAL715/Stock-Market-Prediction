import tempfile
import unittest

from app import create_app
from db import Store
from market import MarketEngine
from tracking import (
    backfill,
    evaluate,
    interval_calibration,
    paper_portfolio_risk,
    relative_accuracy,
)


class TestTracking(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.db_path = f.name
        self.store = Store(f.name)
        self.market = MarketEngine()

    def test_log_dedupes(self):
        row = {"symbol": "AAPL", "as_of_date": "2026-01-01", "horizon_days": 30,
               "base_price": 100.0, "predicted_price": 105.0,
               "signal": "Bullish", "confidence": "Medium", "source": "live"}
        self.store.log_predictions([row, row])
        self.assertEqual(self.store.prediction_log_count(), 1)

    def test_backfill_single_symbol_all_mature(self):
        attempted = backfill(self.market, self.store, ["AAPL"])
        self.assertGreater(attempted, 0)
        rows = self.store.prediction_log()
        self.assertTrue(rows)
        self.assertTrue(all(r["source"] == "backfill" for r in rows))
        dated = {"AAPL": self.market.dated_closes("AAPL")}
        meta = {"AAPL": self.market.get("AAPL")}
        result = evaluate(rows, dated, meta)
        self.assertEqual(result["matured"], len(rows))
        self.assertEqual(result["pending"], 0)
        self.assertTrue(0 <= result["directional_accuracy_pct"] <= 100)
        self.assertGreater(result["mape_pct"], 0)
        self.assertEqual(set(result["by_horizon"]), {"1", "7", "30", "90"})
        self.assertEqual(result["by_symbol"][0]["symbol"], "AAPL")

    def test_latest_live_forecast_is_pending(self):
        dated = self.market.dated_closes("AAPL")
        as_of, base = dated[-1]
        rows = [{"symbol": "AAPL", "as_of_date": as_of, "horizon_days": 30,
                 "base_price": base, "predicted_price": base * 1.05,
                 "signal": "Bullish", "confidence": "High", "source": "live"}]
        result = evaluate(rows, {"AAPL": dated}, {"AAPL": self.market.get("AAPL")})
        self.assertEqual(result["pending"], 1)
        self.assertEqual(result["matured"], 0)
        self.assertIsNone(result["directional_accuracy_pct"])


class TestAccuracyApi(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.db_path = f.name
        self.market = MarketEngine()
        # Seed one backfilled symbol so the lazy full backfill is skipped.
        backfill(self.market, Store(f.name), ["AAPL"])
        self.client = create_app(db_path=f.name, market=self.market,
                                 start_live=False, auth_required=False,
                                 earnings_history_fetcher=lambda sc: {}).test_client()

    def test_accuracy_endpoint(self):
        data = self.client.get("/api/prediction-accuracy?market=US").get_json()
        self.assertGreater(data["total"], 0)
        self.assertGreater(data["matured"], 0)
        self.assertIn("US", data["by_market"])
        self.assertTrue(all(s["symbol"] == "AAPL" for s in data["by_symbol"]))

    def test_accuracy_filters(self):
        data = self.client.get(
            "/api/prediction-accuracy?source=backfill&horizon=30").get_json()
        self.assertTrue(data["by_horizon"] == {} or "30" in data["by_horizon"])
        self.assertEqual(self.client.get(
            "/api/prediction-accuracy?market=XX").status_code, 400)
        self.assertEqual(self.client.get(
            "/api/prediction-accuracy?horizon=3").status_code, 400)
        self.assertEqual(self.client.get(
            "/api/prediction-accuracy?source=magic").status_code, 400)

    def test_live_prediction_is_logged(self):
        self.assertEqual(self.client.get("/api/stocks/TCS/prediction").status_code, 200)
        data = self.client.get("/api/prediction-accuracy?source=live").get_json()
        self.assertGreaterEqual(data["total"], 4)
        self.assertTrue(any(s["symbol"] == "TCS" for s in data["by_symbol"])
                        or data["pending"] >= 4)

    def test_backfill_endpoint(self):
        res = self.client.post("/api/prediction-accuracy/backfill?symbol=TCS")
        self.assertEqual(res.status_code, 200)
        self.assertGreater(res.get_json()["total"], 0)
        # Idempotent: a second run inserts nothing new.
        again = self.client.post("/api/prediction-accuracy/backfill?symbol=TCS").get_json()
        self.assertEqual(again["inserted"], 0)
        self.assertEqual(self.client.post(
            "/api/prediction-accuracy/backfill?symbol=NOPE").status_code, 400)

    def test_scheduled_live_logging(self):
        store = Store(self.db_path)
        before = store.prediction_log_count()
        fn = self.client.application.config["LOG_LIVE_PREDICTIONS"]
        self.assertTrue(fn(force=True))
        live = [r for r in store.prediction_log() if r["source"] == "live"]
        self.assertEqual(len(live), len(self.market.symbols()) * 4)  # every symbol x horizon
        # Throttled second call: no-op without force.
        self.assertFalse(fn())
        # Forced re-run dedupes by (user, symbol, date, horizon).
        fn(force=True)
        self.assertEqual(store.prediction_log_count(), before + len(live))

    def test_model_accuracy_endpoint(self):
        data = self.client.get("/api/model-accuracy?market=IN").get_json()
        self.assertEqual(set(data["models"]),
                         {"drift", "linear", "ar1", "momentum", "fastmom"})
        for md in data["models"].values():
            self.assertEqual(set(md["by_horizon"]), {"1", "7", "30", "90"})
            self.assertGreater(md["overall"]["matured"], 0)
        # Simulated history: 9 origins per sampled symbol per model/horizon
        self.assertGreaterEqual(
            data["models"]["momentum"]["by_horizon"]["30"]["matured"], 1800)
        self.assertEqual(self.client.get(
            "/api/model-accuracy?market=XX").status_code, 400)
        csv_body = self.client.get(
            "/api/reports/model-accuracy.csv?market=IN").get_data(as_text=True)
        self.assertIn("momentum", csv_body)
        # Per-symbol variant: same shape, single-symbol origins.
        one = self.client.get("/api/stocks/RELIANCE/model-accuracy").get_json()
        self.assertEqual(one["symbol"], "RELIANCE")
        self.assertEqual(set(one["models"]),
                         {"drift", "linear", "ar1", "momentum", "fastmom"})
        self.assertGreater(one["models"]["drift"]["overall"]["matured"], 0)
        self.assertEqual(self.client.get(
            "/api/stocks/NOPE/model-accuracy").status_code, 404)
        # Per-symbol interval calibration.
        cal = self.client.get("/api/stocks/AAPL/interval-calibration").get_json()
        self.assertEqual(cal["symbol"], "AAPL")
        self.assertEqual(set(cal["by_horizon"]), {"1", "7", "30", "90"})
        self.assertGreater(cal["by_horizon"]["30"]["n"], 0)
        self.assertIsNotNone(cal["by_horizon"]["30"]["coverage_pct"])
        self.assertEqual(self.client.get(
            "/api/stocks/NOPE/interval-calibration").status_code, 404)

    def test_sector_rotation(self):
        from tracking import sector_rotation

        out = sector_rotation(self.market, "IN")
        self.assertTrue(out["sectors"])
        for s in out["sectors"]:
            self.assertIn(s["quadrant"],
                          {"Leading", "Weakening", "Lagging", "Improving"})
            self.assertGreater(s["rs_ratio"], 0)
            self.assertGreater(s["rs_momentum"], 0)
        data = self.client.get("/api/sector-rotation?market=IN").get_json()
        self.assertEqual(len(data["sectors"]), len(out["sectors"]))
        self.assertEqual(self.client.get(
            "/api/sector-rotation?market=XX").status_code, 400)

    def test_target_revision_pct(self):
        from tracking import target_revision_pct

        series = [("2026-01-01T00:00:00", 100.0), ("2026-04-01T00:00:00", 110.0),
                  ("2026-07-01T00:00:00", 121.0)]
        # ~90d base is the 2026-04-01 value (110) -> +10%
        self.assertEqual(target_revision_pct(series), 10.0)
        self.assertIsNone(target_revision_pct(series[:1]))
        self.assertIsNone(target_revision_pct([]))
        self.assertIsNone(target_revision_pct([("bad-ts", 100.0), ("also-bad", 110.0)]))

    def test_relative_accuracy_direct(self):
        out = relative_accuracy(self.market, ["AAPL"])
        self.assertEqual(out["symbols_scored"], 1)
        for h in ("1", "7", "30", "90"):
            row = out["by_horizon"][h]
            self.assertGreater(row["matured"], 0)
            self.assertTrue(0 <= row["directional_accuracy_pct"] <= 100)
        # BHARTIARTL has only one Telecom peer (<2) -> no basket score.
        out2 = relative_accuracy(self.market, ["BHARTIARTL"])
        self.assertEqual(out2["symbols_scored"], 0)
        self.assertEqual(out2["overall"]["matured"], 0)

    def test_relative_accuracy_endpoint(self):
        data = self.client.get("/api/relative-accuracy?market=IN").get_json()
        # Most India symbols have >=2 same-sector peers in the expanded universe.
        self.assertGreaterEqual(data["symbols_scored"], 150)
        self.assertLessEqual(data["symbols_scored"], 300)
        self.assertEqual(self.client.get(
            "/api/relative-accuracy?market=XX").status_code, 400)
        body = self.client.get(
            "/api/reports/relative-accuracy.csv?market=IN").get_data(as_text=True)
        self.assertIn("mae_pp", body.splitlines()[0])

    def test_precompute_relative(self):
        fn = self.client.application.config["PRECOMPUTE_RELATIVE"]
        cache = self.client.application.config["REL_ACC_CACHE"]
        self.assertTrue(fn(force=True))  # synchronous when not threaded
        self.assertIn("US", cache)
        self.assertIn("IN", cache)
        self.assertFalse(fn())  # fresh + throttled

    def test_interval_calibration(self):
        out = interval_calibration(self.market, ["AAPL"])
        self.assertEqual(out["target_pct"], 80)
        for h in ("1", "30", "90"):
            row = out["by_horizon"][h]
            self.assertGreater(row["n"], 0, h)
            self.assertTrue(0 <= row["coverage_pct"] <= 100)
        data = self.client.get("/api/interval-calibration?market=IN").get_json()
        self.assertGreater(data["overall"]["n"], 0)
        self.assertEqual(self.client.get(
            "/api/interval-calibration?market=XX").status_code, 400)

    def test_relative_buckets(self):
        # Backfilled AAPL rows now carry relative signals (phase/07).
        rows = [r for r in Store(self.db_path).prediction_log()
                if r["symbol"] == "AAPL"]
        self.assertTrue(rows)
        self.assertTrue(any(r["relative_change_pct"] is not None for r in rows))
        data = self.client.get("/api/relative-buckets?market=US").get_json()
        self.assertIn("Outperform", data["buckets"])
        total_n = sum(b["n"] for b in data["buckets"].values())
        self.assertGreater(total_n, 0)
        self.assertEqual(self.client.get(
            "/api/relative-buckets?market=XX").status_code, 400)

    def test_prediction_history_endpoint(self):
        self.client.get("/api/stocks/AAPL/prediction")  # logs a live forecast
        data = self.client.get(
            "/api/stocks/AAPL/prediction-history?horizon=30").get_json()
        self.assertTrue(data["history"])
        entry = data["history"][-1]
        self.assertIn("change_pct", entry)
        self.assertEqual(self.client.get(
            "/api/stocks/AAPL/prediction-history?horizon=3").status_code, 400)
        self.assertEqual(self.client.get(
            "/api/stocks/NOPE/prediction-history").status_code, 404)

    def test_maturing_schedule(self):
        from tracking import maturing_schedule

        dated = self.market.dated_closes("AAPL")
        last_date = dated[-1][0]
        rows = [{"symbol": "AAPL", "as_of_date": last_date, "horizon_days": 30,
                 "source": "live"}]
        out = maturing_schedule(rows, {"AAPL": dated}, within_days=365)
        self.assertEqual(out["total_pending"], 1)
        self.assertEqual(out["by_date"][0]["symbols"], ["AAPL"])
        self.assertGreater(out["by_date"][0]["date"], last_date)
        # Endpoint surfaces the live row logged by a prediction call.
        self.client.get("/api/stocks/MSFT/prediction")
        data = self.client.get("/api/prediction-accuracy/maturing?days=365").get_json()
        self.assertGreaterEqual(data["total_pending"], 1)

    def test_accuracy_page_loads(self):
        self.assertEqual(self.client.get("/accuracy").status_code, 200)


class PortfolioRiskTests(unittest.TestCase):
    def test_empty_portfolio_graceful(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        store = Store(tmp.name)
        market = MarketEngine(mode="simulated")
        res = paper_portfolio_risk(market, store)
        self.assertEqual(res["positions"], [])
        self.assertIsNone(res["var_1d_hist_pct"])
        self.assertEqual(res["correlation_matrix"], {})

    def test_var_coverage_correlation_and_self_beta(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        app = create_app(db_path=tmp.name, market=MarketEngine(mode="simulated"),
                         start_live=False, auth_required=False)
        client = app.test_client()
        r1 = client.post("/api/paper-trades", json={"symbol": "SPY", "side": "buy", "qty": 10, "price": 100})
        self.assertIn(r1.status_code, (200, 201), r1.get_json())
        r2 = client.post("/api/paper-trades", json={"symbol": "AAPL", "side": "buy", "qty": 5, "price": 100})
        self.assertIn(r2.status_code, (200, 201), r2.get_json())
        legacy = client.get("/api/portfolio/risk")
        self.assertEqual(legacy.status_code, 200, legacy.data[:200])
        self.assertIn("by_currency", legacy.get_json())
        resp = client.get("/api/paper-trades/risk?confidence=0.95")
        self.assertEqual(resp.status_code, 200)
        res = resp.get_json()
        self.assertIn("SPY", res["betas"], res)
        self.assertAlmostEqual(res["betas"]["SPY"], 1.0, places=2)
        corr = res["correlation_matrix"]
        self.assertEqual(corr["AAPL"]["AAPL"], 1.0)
        self.assertEqual(corr["SPY"]["SPY"], 1.0)
        self.assertEqual(corr["AAPL"]["SPY"], corr["SPY"]["AAPL"])
        # VaR coverage within 5pts of 95%
        self.assertIsNotNone(res["var_coverage_pct"])
        self.assertLessEqual(abs(res["var_coverage_pct"] - 95.0), 5.0)


if __name__ == "__main__":
    unittest.main()
