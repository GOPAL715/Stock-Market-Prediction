import tempfile
import unittest
import urllib.parse as _up
from datetime import date, timedelta

from app import create_app
from market import MarketEngine


class TestScreenerApi(unittest.TestCase):
    # One shared app/engine for the class: screener tests are read-only
    # apart from preset CRUD (which cleans up after itself), and sharing
    # keeps the prediction/relative-accuracy caches warm across tests.
    @classmethod
    def setUpClass(cls):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        cls.client = create_app(db_path=f.name, market=MarketEngine(),
                                start_live=False, auth_required=False).test_client()

    def get(self, qs=""):
        return self.client.get(f"/api/screener?{qs}")

    def test_default_returns_all_sorted_by_predicted_change(self):
        data = self.get().get_json()
        self.assertEqual(data["count"], len(MarketEngine().symbols()))
        changes = [r["change_pct"] for r in data["results"]]
        self.assertEqual(changes, sorted(changes, reverse=True))

    def test_csv_export(self):
        res = self.get("format=csv")
        self.assertEqual(res.status_code, 200)
        self.assertIn("text/csv", res.content_type)
        lines = res.get_data(as_text=True).strip().splitlines()
        self.assertGreater(len(lines), 10)
        self.assertIn("symbol", lines[0])
        self.assertIn("change_pct", lines[0])
        self.assertIn("screener.csv", res.headers.get("Content-Disposition", ""))

    def test_fast_mode(self):
        data = self.get("fast=1&market=IN").get_json()
        self.assertTrue(data["fast"])
        self.assertGreater(data["count"], 0)
        self.assertTrue(all(r["country"] == "IN" for r in data["results"]))
        row = data["results"][0]
        self.assertIn("price", row)
        self.assertIn("change_pct", row)
        self.assertNotIn("predicted_price", row)
        self.assertEqual(self.get("fast=1&market=XX").status_code, 400)
        self.assertEqual(self.get("fast=1&sort=pe_ratio").status_code, 400)
        by_price = self.get("fast=1&sort=price&order=asc").get_json()["results"]
        prices = [r["price"] for r in by_price]
        self.assertEqual(prices, sorted(prices))

    def test_market_filter(self):
        data = self.get("market=IN").get_json()
        _m = MarketEngine()
        self.assertEqual(data["count"],
                         sum(1 for s in _m.symbols() if _m.get(s)["country"] == "IN"))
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
        self.assertEqual(data["count"], 39)
        self.assertTrue(all(r["sector"] == "Technology" for r in data["results"]))
        india_fin = self.get("sector=Finance&market=IN").get_json()
        self.assertTrue(all(r["country"] == "IN" and r["sector"] == "Finance"
                            for r in india_fin["results"]))
        self.assertEqual(self.get("sector=Wizardry").status_code, 400)

    def test_sector_relative(self):
        p = self.client.get("/api/stocks/AAPL/prediction").get_json()
        rel = p["sector_relative"]
        self.assertIsNotNone(rel)
        self.assertEqual(rel["sector"], "Technology")
        self.assertEqual(set(rel["by_horizon"]), {"1", "7", "30", "90"})
        self.assertIn(rel["signal_30d"],
                      {"Outperform", "Underperform", "Neutral", "Inconclusive"})
        # Suppression consistency: horizons measured <45% (enough origins)
        # must read Inconclusive, others must not.
        racc = self.client.get("/api/relative-accuracy?market=US").get_json()
        for h, entry in rel["by_horizon"].items():
            acc = racc["by_horizon"][h]["directional_accuracy_pct"]
            matured = racc["by_horizon"][h]["matured"]
            self.assertEqual(entry["backtest_directional_accuracy_pct"], acc)
            if acc is not None and acc < 45 and matured >= 30:
                self.assertEqual(entry["signal"], "Inconclusive", h)
                self.assertTrue(entry["suppressed"], h)
            else:
                self.assertNotEqual(entry["signal"], "Inconclusive", h)
        # BHARTIARTL has only one Telecom peer (<2) -> no relative signal.
        p2 = self.client.get("/api/stocks/BHARTIARTL/prediction").get_json()
        self.assertIsNone(p2["sector_relative"])
        # Filter consistency: outperform set from unfiltered == filtered set.
        all_rows = self.get().get_json()["results"]
        expected = {r["symbol"] for r in all_rows
                    if r["sector_relative_signal"] == "Outperform"}
        got = {r["symbol"] for r in
               self.get("relative_signal=outperform").get_json()["results"]}
        self.assertEqual(expected, got)
        self.assertEqual(self.get("relative_signal=hot").status_code, 400)
        # Predictions API carries the relative fields too.
        rows = self.client.get("/api/predictions?horizon=30").get_json()["predictions"]
        aapl = next(r for r in rows if r["symbol"] == "AAPL")
        self.assertIsNotNone(aapl["sector_relative_change_pct"])
        self.assertIn("sector_relative_change_pct", aapl)
        # Screener sort by vs-sector %: known values desc, unknowns last.
        sorted_rows = self.get("sort=sector_relative_change_pct&order=desc").get_json()["results"]
        vals = [r["sector_relative_change_pct"] for r in sorted_rows]
        known = [v for v in vals if v is not None]
        self.assertEqual(known, sorted(known, reverse=True))
        self.assertEqual(vals[len(known):], [None] * (len(vals) - len(known)))

    def test_presets_crud(self):
        res = self.client.post("/api/screener/presets", json={
            "name": "Cheap tech", "params": {"sector": "Technology", "max_pe": "20"}})
        self.assertEqual(res.status_code, 201)
        presets = self.client.get("/api/screener/presets").get_json()
        self.assertEqual(len(presets), 1)
        self.assertEqual(presets[0]["params"]["sector"], "Technology")
        # Same name overwrites instead of duplicating.
        self.client.post("/api/screener/presets", json={
            "name": "Cheap tech", "params": {"sector": "Finance"}})
        presets = self.client.get("/api/screener/presets").get_json()
        self.assertEqual(len(presets), 1)
        self.assertEqual(presets[0]["params"], {"sector": "Finance"})
        pid = presets[0]["id"]
        self.assertEqual(self.client.delete(f"/api/screener/presets/{pid}").status_code, 200)
        self.assertEqual(self.client.get("/api/screener/presets").get_json(), [])
        self.assertEqual(self.client.delete("/api/screener/presets/9999").status_code, 404)
        self.assertEqual(self.client.post("/api/screener/presets", json={
            "name": "", "params": {}}).status_code, 400)
        self.assertEqual(self.client.post("/api/screener/presets", json={
            "name": "x", "params": "nope"}).status_code, 400)

    def test_vol_regime_filter(self):
        data = self.get("vol_regime=low").get_json()
        self.assertTrue(all(r["volatility_regime"] == "Low" for r in data["results"]))
        self.assertEqual(self.get("vol_regime=extreme").status_code, 400)

    def test_trend_strength_sort(self):
        rows = self.get("sort=trend_strength&order=desc").get_json()["results"]
        vals = [r["trend_strength"] for r in rows]
        self.assertEqual(vals, sorted(vals, reverse=True))
        self.assertTrue(all(0 <= v <= 100 for v in vals))

    def test_beta_vs_country(self):
        p = self.client.get("/api/stocks/AAPL/prediction").get_json()
        self.assertIsNotNone(p["beta_vs_country"])
        self.assertIsInstance(p["beta_vs_country"]["beta"], (int, float))
        rows = self.get().get_json()["results"]
        self.assertTrue(any(r["beta_vs_country"] is not None for r in rows))

    def test_mtf_filter(self):
        p = self.client.get("/api/stocks/AAPL/prediction").get_json()
        self.assertIn(p["multi_timeframe"]["alignment"],
                      {"Aligned bullish", "Aligned bearish", "Divergent", "Mixed"})
        rows = self.get("mtf=aligned_bullish").get_json()["results"]
        self.assertTrue(all(r["mtf_alignment"] == "Aligned bullish" for r in rows))
        self.assertEqual(self.get("mtf=sideways").status_code, 400)

    def test_iv_fields_and_sort(self):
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
        client = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                            auth_required=False, options_fetcher=fake_options).test_client()
        for iv in (30.0, 35.0, 40.0, 50.0, 45.0):
            holder["iv"] = iv
            client.post("/api/stocks/AAPL/options/refresh")
        data = client.get("/api/screener?sort=iv_percentile_pct").get_json()
        aapl = next(r for r in data["results"] if r["symbol"] == "AAPL")
        self.assertEqual(aapl["atm_iv_pct"], 45.0)
        self.assertEqual(aapl["iv_percentile_pct"], 80.0)
        # Unknowns (no cached options) sort last; AAPL is the only known row.
        self.assertEqual(data["results"][0]["symbol"], "AAPL")
        self.assertIsNone(data["results"][1]["iv_percentile_pct"])
        self.assertEqual(client.get("/api/screener?sort=iv_rank").status_code, 400)
        filt = client.get("/api/screener?min_iv_percentile=50").get_json()
        self.assertEqual([r["symbol"] for r in filt["results"]], ["AAPL"])
        self.assertEqual(client.get("/api/screener?min_iv_percentile=101").status_code, 400)

    def test_earnings_reaction_field(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        client = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                            auth_required=False).test_client()
        client.get("/api/earnings-coverage?market=US")  # populate histories cache
        data = client.get("/api/screener?sort=earnings_avg_abs_reaction_pct").get_json()
        aapl = next(r for r in data["results"] if r["symbol"] == "AAPL")
        self.assertIsNotNone(aapl["earnings_avg_abs_reaction_pct"])
        self.assertGreaterEqual(aapl["earnings_avg_abs_reaction_pct"], 0)
        known = [r["earnings_avg_abs_reaction_pct"] for r in data["results"]
                 if r["earnings_avg_abs_reaction_pct"] is not None]
        self.assertEqual(known, sorted(known, reverse=True))  # unknowns last
        # Min-reaction filter drops unknowns and small movers.
        filt = client.get("/api/screener?min_earnings_reaction_pct=0").get_json()
        self.assertTrue(filt["results"])
        self.assertTrue(all(r["earnings_avg_abs_reaction_pct"] is not None
                            and r["earnings_avg_abs_reaction_pct"] >= 0
                            for r in filt["results"]))
        self.assertEqual(client.get(
            "/api/screener?min_earnings_reaction_pct=-1").status_code, 400)
        # 5d-drift field + sort (unknowns last).
        drift = client.get("/api/screener?sort=earnings_avg_drift5_pct").get_json()
        vals = [r["earnings_avg_drift5_pct"] for r in drift["results"]]
        known = [v for v in vals if v is not None]
        self.assertTrue(known)
        self.assertEqual(known, sorted(known, reverse=True))
        self.assertEqual(vals[:len(known)], known)

    def test_last_surprise_sort(self):
        def fake_earnings(sc):
            return {"AAPL": {"next_earnings_date": "2027-01-29",
                             "eps_estimate": 1.5, "last_earnings_date": "2026-10-29",
                             "last_surprise_pct": 8.25, "avg_abs_surprise_pct": 6.5},
                    "MSFT": {"next_earnings_date": "2027-01-28",
                             "eps_estimate": 3.0, "last_earnings_date": "2026-10-28",
                             "last_surprise_pct": -3.1,
                             "avg_abs_surprise_pct": 5.0}}

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        client = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                            auth_required=False,
                            earnings_fetcher=fake_earnings).test_client()
        client.post("/api/earnings/refresh?market=US")
        data = client.get("/api/screener?sort=last_eps_surprise_pct").get_json()
        by_sym = {r["symbol"]: r for r in data["results"]}
        self.assertEqual(by_sym["AAPL"]["last_eps_surprise_pct"], 8.25)
        self.assertEqual(by_sym["MSFT"]["last_eps_surprise_pct"], -3.1)
        known = [r["last_eps_surprise_pct"] for r in data["results"]
                 if r["last_eps_surprise_pct"] is not None]
        self.assertEqual(known, sorted(known, reverse=True))
        self.assertEqual(data["results"][0]["symbol"], "AAPL")
        filt = client.get("/api/screener?min_last_eps_surprise_pct=0").get_json()
        self.assertTrue(all(r["last_eps_surprise_pct"] is not None
                            and r["last_eps_surprise_pct"] >= 0
                            for r in filt["results"]))
        self.assertEqual([r["symbol"] for r in filt["results"]], ["AAPL"])
        self.assertEqual(client.get(
            "/api/screener?min_last_eps_surprise_pct=101").status_code, 400)

    def test_analyst_filters(self):
        recs = {"AAPL": (1.8, 30), "MSFT": (2.2, 25), "NVDA": (2.9, 40)}

        def fake_fund(sc):
            return {s: {"market_cap": 1e11, "pe_ratio": 20.0,
                        "dividend_yield": 0.5,
                        "recommendation_mean": recs[s][0],
                        "analyst_count": recs[s][1]}
                    for s in sc if s in recs}

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        client = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                            auth_required=False,
                            fundamentals_fetcher=fake_fund).test_client()
        client.post("/api/fundamentals/refresh?market=US")
        filt = client.get("/api/screener?max_recommendation_mean=2").get_json()
        self.assertEqual([r["symbol"] for r in filt["results"]], ["AAPL"])
        filt = client.get("/api/screener?min_analysts=35").get_json()
        self.assertEqual([r["symbol"] for r in filt["results"]], ["NVDA"])
        self.assertEqual(client.get(
            "/api/screener?max_recommendation_mean=9").status_code, 400)
        # Sort by recommendation ascending: best-rated (lowest) first.
        asc = client.get(
            "/api/screener?sort=recommendation_mean&order=asc").get_json()
        self.assertEqual(asc["results"][0]["symbol"], "AAPL")
        self.assertEqual(asc["results"][0]["recommendation_mean"], 1.8)
        self.assertEqual(client.get(
            "/api/screener?min_analysts=-1").status_code, 400)

    def test_surprise_streak_sort(self):
        def fake_surprises(sc):
            if "AAPL" not in sc:
                return {}
            return {"AAPL": [
                {"date": "2026-01-29", "surprise_pct": 4.0},
                {"date": "2026-04-30", "surprise_pct": 5.0},
                {"date": "2026-07-30", "surprise_pct": 8.25}]}

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        client = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                            auth_required=False,
                            earnings_surprise_fetcher=fake_surprises).test_client()
        client.get("/api/stocks/AAPL/earnings-surprises")  # populate cache
        data = client.get("/api/screener?sort=eps_surprise_streak").get_json()
        aapl = next(r for r in data["results"] if r["symbol"] == "AAPL")
        self.assertEqual(aapl["eps_surprise_streak"], 3)
        self.assertEqual(data["results"][0]["symbol"], "AAPL")
        filt = client.get("/api/screener?min_surprise_streak=2").get_json()
        self.assertEqual([r["symbol"] for r in filt["results"]], ["AAPL"])
        self.assertEqual(client.get(
            "/api/screener?min_surprise_streak=99").status_code, 400)

    def test_days_to_earnings_sort(self):
        def fake_earnings(sc):
            return {"AAPL": {"next_earnings_date": (date.today() + timedelta(days=10)).isoformat(),
                             "eps_estimate": 1.5},
                    "MSFT": {"next_earnings_date": (date.today() + timedelta(days=3)).isoformat(),
                             "eps_estimate": 3.0}}

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        client = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                            auth_required=False,
                            earnings_fetcher=fake_earnings).test_client()
        client.post("/api/earnings/refresh?market=US")
        data = client.get("/api/screener?sort=days_to_earnings&order=asc").get_json()
        self.assertEqual(data["results"][0]["symbol"], "MSFT")  # soonest first
        self.assertEqual(data["results"][0]["days_to_earnings"], 3)
        vals = [r["days_to_earnings"] for r in data["results"]]
        known = [v for v in vals if v is not None]
        self.assertEqual(known, sorted(known))
        self.assertEqual(vals[:len(known)], known)  # unknowns last

    def test_days_to_ex_dividend_sort(self):
        def fake_divs(sc):
            out = {}
            if "AAPL" in sc:
                out["AAPL"] = {"ex_date": (date.today() + timedelta(days=10)).isoformat(),
                               "payment_date": None, "dividend_rate": 0.26}
            if "MSFT" in sc:
                out["MSFT"] = {"ex_date": (date.today() + timedelta(days=2)).isoformat(),
                               "payment_date": None, "dividend_rate": 3.0}
            return out

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        client = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                            auth_required=False,
                            dividends_fetcher=fake_divs).test_client()
        client.post("/api/dividends/refresh?market=US")
        data = client.get(
            "/api/screener?sort=days_to_ex_dividend&order=asc").get_json()
        self.assertEqual(data["results"][0]["symbol"], "MSFT")
        vals = [r["days_to_ex_dividend"] for r in data["results"]]
        known = [v for v in vals if v is not None]
        self.assertEqual(known, sorted(known))
        self.assertEqual(vals[:len(known)], known)

    def test_dividend_yield_sort(self):
        def fake_fund(sc):
            yields = {"AAPL": 0.5, "MSFT": 2.0}
            return {s: {"market_cap": 1e11, "pe_ratio": 20.0,
                        "dividend_yield": yields[s]}
                    for s in sc if s in yields}

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        client = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                            auth_required=False,
                            fundamentals_fetcher=fake_fund).test_client()
        client.post("/api/fundamentals/refresh?market=US")
        data = client.get("/api/screener?sort=dividend_yield").get_json()
        self.assertEqual(data["results"][0]["symbol"], "MSFT")  # highest yield first
        self.assertEqual(data["results"][0]["dividend_yield"], 2.0)
        vals = [r["dividend_yield"] for r in data["results"]]
        known = [v for v in vals if v is not None]
        self.assertEqual(vals[:len(known)], known)

    def test_pe_percentile_sort(self):
        holder = {"pe": 30.0}

        def fake_fund(sc):
            out = {}
            if "AAPL" in sc:
                out["AAPL"] = {"market_cap": 1e11, "pe_ratio": holder["pe"],
                               "dividend_yield": 0.5}
            if "MSFT" in sc:
                out["MSFT"] = {"market_cap": 1e11, "pe_ratio": 15.0,
                               "dividend_yield": 0.5}
            return out

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        client = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                            auth_required=False,
                            fundamentals_fetcher=fake_fund).test_client()
        for pe in (30.0, 20.0, 10.0):  # build AAPL PE history (3 points)
            holder["pe"] = pe
            client.post("/api/fundamentals/refresh?market=US")
        data = client.get("/api/screener?sort=pe_percentile&order=asc").get_json()
        aapl = next(r for r in data["results"] if r["symbol"] == "AAPL")
        self.assertEqual(aapl["pe_percentile"], 33.3)  # 1 of 3 history values <= 10
        self.assertEqual(data["results"][0]["symbol"], "AAPL")  # only known first

    def test_beta_vol_analyst_sorts(self):
        for key in ("beta_vs_country", "volatility_percentile", "analyst_count",
                    "mtf_score", "volatility_30d_annualized_pct",
                    "target_revision_pct"):
            data = self.get(f"sort={key}").get_json()
            vals = [r[key] for r in data["results"]]
            known = [v for v in vals if v is not None]
            self.assertEqual(known, sorted(known, reverse=True), key)
            self.assertEqual(vals[:len(known)], known, key)  # unknowns last

    def test_extended_fundamental_filters(self):
        def fake_fund(sc):
            rows = {
                "AAPL": {"return_on_equity_pct": 150.0, "debt_to_equity": 180.0,
                         "revenue_growth_pct": 6.0},
                "MSFT": {"return_on_equity_pct": 35.0, "debt_to_equity": 30.0,
                         "revenue_growth_pct": 12.0},
                "NVDA": {"return_on_equity_pct": 90.0, "debt_to_equity": 15.0,
                         "revenue_growth_pct": 3.0},
            }
            return {s: {"market_cap": 1e11, "pe_ratio": 20.0,
                        "dividend_yield": 0.5, **rows[s]}
                    for s in sc if s in rows}

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        client = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                            auth_required=False,
                            fundamentals_fetcher=fake_fund).test_client()
        client.post("/api/fundamentals/refresh?market=US")
        data = client.get("/api/screener?market=US&min_roe_pct=50").get_json()
        self.assertEqual({r["symbol"] for r in data["results"]}, {"AAPL", "NVDA"})
        data = client.get("/api/screener?market=US&max_debt_to_equity=40").get_json()
        self.assertEqual({r["symbol"] for r in data["results"]}, {"MSFT", "NVDA"})
        data = client.get("/api/screener?market=US&min_revenue_growth_pct=10").get_json()
        self.assertEqual([r["symbol"] for r in data["results"]], ["MSFT"])
        self.assertEqual(client.get("/api/screener?min_roe_pct=600").status_code, 400)
        rep = next(r for r in client.get(
            "/api/screener?market=US&min_roe_pct=50").get_json()["results"]
            if r["symbol"] == "NVDA")
        self.assertIsNone(rep["industry"])  # absent fields stay None, no crash
        self.assertEqual(rep["return_on_equity_pct"], 90.0)

    def test_screener_dsl(self):
        from tracking import eval_screener_dsl, parse_screener_dsl

        # Precedence: AND binds tighter than OR; NOT tightest.
        ast = parse_screener_dsl("pe_ratio > 1 OR pe_ratio > 2 AND pe_ratio > 3")
        self.assertEqual(ast[0], "or")
        self.assertEqual(ast[2][0], "and")
        row = {"pe_ratio": 2.5, "return_on_equity_pct": 10.0}
        self.assertTrue(eval_screener_dsl(
            parse_screener_dsl("return_on_equity_pct > 5 AND NOT pe_ratio > 3"), row))
        self.assertFalse(eval_screener_dsl(
            parse_screener_dsl("return_on_equity_pct > 50 OR pe_ratio > 3"), row))

        def fake_fund(sc):
            rows = {
                "AAPL": {"return_on_equity_pct": 150.0, "debt_to_equity": 180.0,
                         "revenue_growth_pct": 6.0},
                "MSFT": {"return_on_equity_pct": 35.0, "debt_to_equity": 30.0,
                         "revenue_growth_pct": 12.0},
                "NVDA": {"return_on_equity_pct": 90.0, "debt_to_equity": 15.0,
                         "revenue_growth_pct": 3.0},
            }
            return {s: {"market_cap": 1e11, "pe_ratio": 20.0,
                        "dividend_yield": 0.5, **rows[s]}
                    for s in sc if s in rows}

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        client = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                            auth_required=False,
                            fundamentals_fetcher=fake_fund).test_client()
        client.post("/api/fundamentals/refresh?market=US")
        def q(dsl):
            return client.get(f"/api/screener?market=US&dsl={dsl}").get_json()
        got = q(_up.quote("return_on_equity_pct > 50"))
        self.assertEqual({r["symbol"] for r in got["results"]}, {"AAPL", "NVDA"})
        got = q(_up.quote("return_on_equity_pct > 50 AND debt_to_equity < 40"))
        self.assertEqual([r["symbol"] for r in got["results"]], ["NVDA"])
        got = q(_up.quote("return_on_equity_pct > 200 OR revenue_growth_pct > 10"))
        self.assertEqual([r["symbol"] for r in got["results"]], ["MSFT"])
        self.assertEqual(client.get(
            "/api/screener?dsl=bogus_field > 1").status_code, 400)
        self.assertEqual(client.get(
            "/api/screener?dsl=pe_ratio >>").status_code, 400)

    def test_screener_page_loads(self):
        self.assertEqual(self.client.get("/screener").status_code, 200)
        js = self.client.get("/static/js/screener.js").get_data(as_text=True)
        self.assertIn("location.search", js)   # deep-link init
        self.assertIn("replaceState", js)      # URL syncs with form state


if __name__ == "__main__":
    unittest.main()
