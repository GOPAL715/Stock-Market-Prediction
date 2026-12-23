import tempfile
import unittest

from app import create_app
from market import MarketEngine


class TestApp(unittest.TestCase):
    def setUp(self):
        self.db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.db.close()
        app = create_app(db_path=self.db.name, market=MarketEngine(), start_live=False,
                         auth_required=False)
        app.config["TESTING"] = True
        self.client = app.test_client()

    def test_pages_load(self):
        for path in ("/", "/portfolio", "/predictions", "/learn", "/stock/AAPL"):
            self.assertEqual(self.client.get(path).status_code, 200, path)
        self.assertEqual(self.client.get("/stock/NOPE").status_code, 404)

    def test_health_and_stocks_api(self):
        data = self.client.get("/api/health").get_json()
        self.assertEqual(data["status"], "ok")
        self.assertTrue(data["readiness"]["ready"])
        self.assertEqual(set(data["readiness"]["checks"]),
                         {"db_writable", "migrations_applied", "disk_space"})
        rows = self.client.get("/api/stocks?q=apple").get_json()
        self.assertEqual([r["symbol"] for r in rows], ["AAPL"])
        self.assertEqual(self.client.get("/api/stocks/NOPE").status_code, 404)

    def test_market_filter(self):
        in_rows = self.client.get("/api/stocks?market=IN").get_json()
        self.assertTrue(in_rows)
        self.assertTrue(all(r["country"] == "IN" for r in in_rows))
        us_rows = self.client.get("/api/stocks?market=US").get_json()
        self.assertTrue(all(r["country"] == "US" for r in us_rows))
        all_rows = self.client.get("/api/stocks").get_json()
        other_rows = [r for r in all_rows if r["country"] not in ("IN", "US")]
        self.assertEqual(len(in_rows) + len(us_rows) + len(other_rows),
                         len(all_rows))
        # Non-US/IN rows are the non-USD/INR forex pairs only.
        self.assertEqual({r["currency"] for r in other_rows},
                         {"JPY", "CHF", "SEK", "NOK"})

    def test_prediction_api(self):
        data = self.client.get("/api/stocks/RELIANCE/prediction?horizon=7").get_json()
        self.assertEqual(data["symbol"], "RELIANCE")
        self.assertEqual(data["country"], "IN")
        self.assertEqual(data["selected_horizon_days"], 7)
        self.assertEqual(self.client.get("/api/stocks/NOPE/prediction").status_code, 404)
        self.assertEqual(self.client.get(
            "/api/stocks/AAPL/prediction?horizon=3").status_code, 400)

    def test_predictions_list_api(self):
        data = self.client.get("/api/predictions?market=US&horizon=30").get_json()
        self.assertEqual(data["horizon_days"], 30)
        self.assertTrue(data["predictions"])
        self.assertTrue(all(r["country"] == "US" for r in data["predictions"]))
        changes = [r["change_pct"] for r in data["predictions"]]
        self.assertEqual(changes, sorted(changes, reverse=True))
        self.assertEqual(self.client.get("/api/predictions?market=XX").status_code, 400)

    def test_ohlc_api(self):
        data = self.client.get("/api/stocks/AAPL/history?range=1M&format=ohlc").get_json()
        self.assertEqual(data["format"], "ohlc")
        self.assertEqual(len(data["series"]), 30)
        for bar in data["series"]:
            self.assertGreaterEqual(bar["high"], max(bar["open"], bar["close"]))
            self.assertLessEqual(bar["low"], min(bar["open"], bar["close"]))
            self.assertGreater(bar["volume"], 0)
        closes = self.client.get("/api/stocks/AAPL/history?range=1M").get_json()["series"]
        self.assertEqual([b["close"] for b in data["series"]],
                         [p["close"] for p in closes])
        self.assertEqual(self.client.get(
            "/api/stocks/AAPL/history?format=banana").status_code, 400)
        weekly = self.client.get(
            "/api/stocks/AAPL/history?range=1Y&format=ohlc&agg=week").get_json()
        self.assertEqual(weekly["agg"], "week")
        self.assertLess(len(weekly["series"]), 364)
        self.assertEqual(self.client.get(
            "/api/stocks/AAPL/history?format=ohlc&agg=hourly").status_code, 400)
        self.assertEqual(self.client.get(
            "/api/stocks/NOPE/history?format=ohlc").status_code, 404)

    def test_history_api(self):
        series = self.client.get("/api/stocks/AAPL/history?range=1W").get_json()["series"]
        self.assertEqual(len(series), 7)

    def test_watchlist_roundtrip(self):
        res = self.client.post("/api/watchlist", json={"symbol": "tsla"})
        self.assertEqual(res.status_code, 201)
        watched = self.client.get("/api/watchlist").get_json()
        self.assertEqual([w["symbol"] for w in watched], ["TSLA"])
        self.client.delete("/api/watchlist/TSLA")
        self.assertEqual(self.client.get("/api/watchlist").get_json(), [])
        self.assertEqual(self.client.post("/api/watchlist", json={"symbol": "NOPE"}).status_code, 400)

    def test_watchlist_digest(self):
        self.assertEqual(self.client.get("/api/watchlist/digest").get_json(), [])
        self.client.post("/api/watchlist", json={"symbol": "AAPL"})
        self.client.post("/api/watchlist", json={"symbol": "RELIANCE"})
        price = self.client.get("/api/stocks/AAPL").get_json()["price"]
        self.client.post("/api/alerts", json={
            "symbol": "AAPL", "condition": "above",
            "target_price": round(price * 1.1, 2)})
        rows = self.client.get("/api/watchlist/digest").get_json()
        self.assertEqual({r["symbol"] for r in rows}, {"AAPL", "RELIANCE"})
        aapl = next(r for r in rows if r["symbol"] == "AAPL")
        self.assertIsNotNone(aapl["predicted_price"])
        self.assertIn(aapl["signal"], {"Bullish", "Bearish", "Neutral"})
        self.assertEqual(aapl["nearest_alert"]["condition"], "above")
        self.assertLess(aapl["nearest_alert"]["distance_pct"], 0)  # below target
        rel = next(r for r in rows if r["symbol"] == "RELIANCE")
        self.assertIsNone(rel["nearest_alert"])
        for r in rows:
            self.assertIn("mtf_alignment", r)
            self.assertIn("mtf_score", r)
            self.assertIn("news_sentiment", r)
            self.assertIn("news_headlines", r)
            self.assertIn("atm_iv_pct", r)
            self.assertIn("iv_percentile_pct", r)
            self.assertIn("earnings_avg_abs_reaction_pct", r)
            self.assertIn("earnings_avg_drift5_pct", r)
            self.assertIn("last_eps_surprise_pct", r)
            self.assertIn("analyst_recommendation", r)
            self.assertIn("analyst_count", r)
            self.assertIn("target_upside_pct", r)
            self.assertIn("dividend_yield", r)
            self.assertIn("pe_ratio", r)
            self.assertIn("eps_surprise_streak", r)
            if r["atm_iv_pct"] is not None:
                self.assertGreater(r["atm_iv_pct"], 0)
            if r["mtf_alignment"] is not None:
                self.assertIn(r["mtf_alignment"],
                              {"Aligned bullish", "Aligned bearish", "Divergent", "Mixed"})
            if r["news_sentiment"] is not None:
                self.assertTrue(-1 <= r["news_sentiment"] <= 1)
            self.assertGreaterEqual(r["news_headlines"], 0)

    def test_digest_endpoint(self):
        # Pre-seed one symbol's backfill so digest doesn't seed the whole
        # (now 3,100+ symbol) universe synchronously in-test.
        seeded = self.client.post(
            "/api/prediction-accuracy/backfill?symbol=AAPL").get_json()
        self.assertGreater(seeded["inserted"], 0)
        self.client.post("/api/watchlist", json={"symbol": "AAPL"})
        self.client.post("/api/portfolio", json={"symbol": "RELIANCE", "qty": 2, "buy_price": 2000})
        data = self.client.get("/api/digest?horizon=7").get_json()
        self.assertEqual(data["horizon_days"], 7)
        self.assertEqual([r["symbol"] for r in data["watchlist"]], ["AAPL"])
        self.assertEqual([h["symbol"] for h in data["portfolio_forecast"]["holdings"]],
                         ["RELIANCE"])
        self.assertIn("matured", data["accuracy"])
        # Leaders: one per (sector, market) group with >=2 peers available.
        leaders = data["sector_leaders"]
        self.assertGreaterEqual(len(leaders), 5)
        self.assertTrue(all(l["relative_change_pct"] is not None for l in leaders))
        vals = [l["relative_change_pct"] for l in leaders]
        self.assertEqual(vals, sorted(vals, reverse=True))
        self.assertEqual(self.client.get("/api/digest?horizon=3").status_code, 400)
        self.assertEqual(self.client.get("/digest").status_code, 200)

    def test_portfolio_pnl_and_averaging(self):
        self.client.post("/api/portfolio", json={"symbol": "AAPL", "qty": 10, "buy_price": 100})
        self.client.post("/api/portfolio", json={"symbol": "AAPL", "qty": 10, "buy_price": 200})
        data = self.client.get("/api/portfolio").get_json()
        self.assertEqual(data["holdings"][0]["qty"], 20)
        self.assertEqual(data["holdings"][0]["avg_buy_price"], 150)
        self.assertEqual(data["total_cost"], 3000)

    def test_portfolio_forecast(self):
        self.client.post("/api/portfolio", json={"symbol": "AAPL", "qty": 10, "buy_price": 100})
        self.client.post("/api/portfolio", json={"symbol": "RELIANCE", "qty": 5, "buy_price": 2500})
        data = self.client.get("/api/portfolio/forecast?horizon=7").get_json()
        self.assertEqual(data["horizon_days"], 7)
        self.assertEqual({h["symbol"] for h in data["holdings"]}, {"AAPL", "RELIANCE"})
        # Currencies are never mixed: separate USD and INR buckets.
        self.assertEqual(set(data["by_currency"]), {"USD", "INR"})
        aapl = next(h for h in data["holdings"] if h["symbol"] == "AAPL")
        self.assertEqual(aapl["predicted_value"], round(aapl["predicted_price"] * 10, 2))
        self.assertEqual(aapl["value"], round(aapl["price"] * 10, 2))
        self.assertLess(aapl["low_value"], aapl["predicted_value"])
        self.assertEqual(data["by_currency"]["USD"]["predicted_value"],
                         aapl["predicted_value"])
        # Single USD holding: confidence-weighted change equals its own change%.
        self.assertAlmostEqual(
            data["by_currency"]["USD"]["confidence_weighted_change_pct"],
            aapl["change_pct"], places=1)
        self.assertEqual(self.client.get(
            "/api/portfolio/forecast?horizon=3").status_code, 400)

    def test_portfolio_forecast_empty(self):
        data = self.client.get("/api/portfolio/forecast").get_json()
        self.assertEqual(data["holdings"], [])
        self.assertEqual(data["by_currency"], {})

    def test_portfolio_drift(self):
        self.client.post("/api/portfolio", json={"symbol": "AAPL", "qty": 10, "buy_price": 100})
        self.client.post("/api/portfolio", json={"symbol": "MSFT", "qty": 1, "buy_price": 100})
        self.client.post("/api/portfolio", json={"symbol": "RELIANCE", "qty": 5, "buy_price": 100})
        data = self.client.get("/api/portfolio/drift").get_json()
        usd = data["by_currency"]["USD"]["holdings"]
        self.assertEqual(len(usd), 2)
        # Equal-weight targets: drifts and suggested trades net to ~zero.
        self.assertAlmostEqual(sum(h["drift_pct"] for h in usd), 0.0, delta=0.1)
        self.assertAlmostEqual(sum(h["suggested_trade"] for h in usd), 0.0, delta=0.1)
        self.assertEqual(usd[0]["target_value"], usd[1]["target_value"])
        # Single-holding currency group has zero drift.
        inr = data["by_currency"]["INR"]["holdings"][0]
        self.assertEqual(inr["drift_pct"], 0.0)

    def test_currency_conversion(self):
        f2 = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f2.close()
        def fake_idx():
            return [{"name": "USD/INR", "symbol": "USDINR=X",
                     "price": 88.0, "change_pct": 0.0}]
        client = create_app(db_path=f2.name, market=MarketEngine(), start_live=False,
                            auth_required=False, indices_fetcher=fake_idx).test_client()
        client.get("/api/indices")  # warm the FX cache
        client.post("/api/portfolio", json={"symbol": "AAPL", "qty": 1, "buy_price": 100})
        client.post("/api/portfolio", json={"symbol": "RELIANCE", "qty": 1, "buy_price": 100})
        data = client.get("/api/portfolio").get_json()
        self.assertEqual(data["fx_rate_usdinr"], 88.0)
        usd = next(h["value"] for h in data["holdings"] if h["currency"] == "USD")
        inr = next(h["value"] for h in data["holdings"] if h["currency"] == "INR")
        self.assertAlmostEqual(data["total_value_inr"], inr + usd * 88.0, delta=0.1)
        self.assertAlmostEqual(data["total_value_usd"], usd + inr / 88.0, delta=0.1)

    def test_sector_allocation(self):
        self.client.post("/api/portfolio", json={"symbol": "AAPL", "qty": 1, "buy_price": 100})
        self.client.post("/api/portfolio", json={"symbol": "MSFT", "qty": 1, "buy_price": 100})
        self.client.post("/api/portfolio", json={"symbol": "RELIANCE", "qty": 1, "buy_price": 100})
        data = self.client.get("/api/portfolio/sector-allocation").get_json()
        self.assertEqual(data["by_currency"]["USD"]["Technology"]["weight_pct"], 100.0)
        self.assertEqual(data["by_currency"]["INR"]["Energy"]["weight_pct"], 100.0)

    def test_portfolio_risk(self):
        self.client.post("/api/portfolio", json={"symbol": "AAPL", "qty": 2, "buy_price": 100})
        self.client.post("/api/portfolio", json={"symbol": "RELIANCE", "qty": 3, "buy_price": 100})
        data = self.client.get("/api/portfolio/risk").get_json()
        usd = data["by_currency"]["USD"]
        self.assertGreater(usd["ann_vol_pct"], 0)
        self.assertLessEqual(usd["max_drawdown_pct"], 0)
        self.assertGreater(len(usd["curve"]), 10)
        self.assertIn("INR", data["by_currency"])

    def test_tax_buckets(self):
        import sqlite3
        from datetime import date, timedelta

        self.client.post("/api/portfolio", json={"symbol": "AAPL", "qty": 2, "buy_price": 100})
        self.client.post("/api/portfolio", json={"symbol": "RELIANCE", "qty": 2, "buy_price": 100})
        # Backdate RELIANCE purchase by 800 days directly in the DB.
        conn = sqlite3.connect(self.client.application.config["STORE"].path)
        old = (date.today() - timedelta(days=800)).isoformat()
        conn.execute("UPDATE holdings SET bought_at = ? WHERE symbol = 'RELIANCE'", (old,))
        conn.commit(); conn.close()
        data = self.client.get("/api/portfolio/tax-buckets").get_json()
        by_sym = {r["symbol"]: r for r in data["holdings"]}
        self.assertEqual(by_sym["AAPL"]["bucket"], "short (≤365d)")
        self.assertEqual(by_sym["RELIANCE"]["bucket"], "long (>365d)")
        self.assertIn("long (>365d)", data["by_currency"]["INR"])

    def test_portfolio_health(self):
        from tracking import portfolio_health

        direct = portfolio_health([
            {"symbol": "AAPL", "value": 75.0, "currency": "USD", "sector": "Technology"},
            {"symbol": "MSFT", "value": 25.0, "currency": "USD", "sector": "Technology"},
        ])
        usd = direct["by_currency"]["USD"]
        self.assertAlmostEqual(usd["hhi"], 0.625, places=3)
        self.assertEqual(usd["label"], "Concentrated")
        self.assertEqual(usd["top_holding"]["symbol"], "AAPL")
        self.client.post("/api/portfolio", json={"symbol": "AAPL", "qty": 1, "buy_price": 100})
        data = self.client.get("/api/portfolio/health").get_json()
        self.assertIn("USD", data["by_currency"])

    def test_portfolio_diversification(self):
        from tracking import diversification_benefit

        direct = diversification_benefit(MarketEngine(), [
            {"symbol": "AAPL", "qty": 1, "value": 200.0, "currency": "USD"},
            {"symbol": "MSFT", "qty": 1, "value": 200.0, "currency": "USD"},
        ])
        usd = direct["by_currency"]["USD"]
        self.assertTrue(-1 <= usd["avg_pairwise_correlation"] <= 1)
        self.assertIsNotNone(usd["diversification_benefit_pct"])
        self.client.post("/api/portfolio", json={"symbol": "AAPL", "qty": 1, "buy_price": 100})
        data = self.client.get("/api/portfolio/diversification").get_json()
        self.assertIn("USD", data["by_currency"])

    def test_rebalance_csv(self):
        self.client.post("/api/portfolio", json={"symbol": "AAPL", "qty": 10, "buy_price": 100})
        self.client.post("/api/portfolio", json={"symbol": "MSFT", "qty": 1, "buy_price": 100})
        body = self.client.get("/api/portfolio/rebalance.csv").get_data(as_text=True)
        lines = body.strip().splitlines()
        self.assertIn("action", lines[0])
        self.assertEqual(len(lines), 3)
        actions = {ln.split(",")[4] for ln in lines[1:]}
        self.assertEqual(actions, {"BUY", "SELL"})

    def test_portfolio_optimize(self):
        from tracking import portfolio_mean_variance

        direct = portfolio_mean_variance(MarketEngine(), [
            {"symbol": "AAPL", "qty": 1, "value": 200.0, "currency": "USD"},
            {"symbol": "MSFT", "qty": 1, "value": 200.0, "currency": "USD"},
        ])
        usd = direct["by_currency"]["USD"]
        self.assertAlmostEqual(sum(usd["optimized"]["weights"].values()), 1.0, delta=0.01)
        self.assertGreaterEqual(usd["optimized"]["sharpe"], usd["current"]["sharpe"] - 0.01)
        self.client.post("/api/portfolio", json={"symbol": "AAPL", "qty": 1, "buy_price": 100})
        data = self.client.get("/api/portfolio/optimize").get_json()
        self.assertIn("USD", data["by_currency"])

    def test_portfolio_validation(self):
        self.assertEqual(self.client.post("/api/portfolio",
                         json={"symbol": "NOPE", "qty": 1}).status_code, 400)
        self.assertEqual(self.client.post("/api/portfolio",
                         json={"symbol": "AAPL", "qty": -1}).status_code, 400)
        self.assertEqual(self.client.post("/api/portfolio",
                         json={"symbol": "AAPL"}).status_code, 400)


if __name__ == "__main__":
    unittest.main()
