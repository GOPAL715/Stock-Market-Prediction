import tempfile
import unittest

from app import create_app
from fundamentals import FundamentalsCache
from market import MarketEngine

FAKE = {
    "AAPL": {"market_cap": 3.0e12, "pe_ratio": 30.0, "dividend_yield": 0.5},
    "RELIANCE": {"market_cap": 1.7e13, "pe_ratio": 20.0, "dividend_yield": 0.4},
    "NVDA": {"market_cap": 2.0e12, "pe_ratio": None, "dividend_yield": 0.1},
}


def fake_fetcher(symbol_currency):
    return {s: FAKE[s] for s in symbol_currency if s in FAKE}


class TestFundamentals(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.db_path = f.name
        self.client = create_app(
            db_path=f.name, market=MarketEngine(), start_live=False,
            auth_required=False, fundamentals_fetcher=fake_fetcher).test_client()

    def test_cache_roundtrip(self):
        cache = FundamentalsCache(self.db_path)
        cache.save("AAPL", FAKE["AAPL"])
        self.assertEqual(cache.load("AAPL")["pe_ratio"], 30.0)
        self.assertEqual(cache.load_all()["AAPL"]["market_cap"], 3.0e12)

    def test_get_before_refresh_is_empty(self):
        data = self.client.get("/api/stocks/AAPL/fundamentals").get_json()
        self.assertFalse(data["cached"])
        self.assertIsNone(data["market_cap"])

    def test_refresh_single_then_cached(self):
        res = self.client.post("/api/stocks/AAPL/fundamentals/refresh")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["pe_ratio"], 30.0)
        again = self.client.get("/api/stocks/AAPL/fundamentals").get_json()
        self.assertTrue(again["cached"])
        self.assertEqual(self.client.post(
            "/api/stocks/NOPE/fundamentals/refresh").status_code, 404)
        self.assertEqual(self.client.get(
            "/api/stocks/NOPE/fundamentals").status_code, 404)

    def test_extended_fields_roundtrip(self):
        def fake_ext(sc):
            return {"RELIANCE": {"market_cap": 1.7e13, "pe_ratio": 20.0,
                                 "dividend_yield": 0.4,
                                 "return_on_equity_pct": 14.5,
                                 "debt_to_equity": 44.1,
                                 "revenue_growth_pct": 8.2,
                                 "profit_growth_pct": 11.0,
                                 "gross_margin_pct": 35.0,
                                 "operating_margin_pct": 12.0,
                                 "profit_margin_pct": 8.5,
                                 "industry": "Oil & Gas"}}

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        client = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                            auth_required=False,
                            fundamentals_fetcher=fake_ext).test_client()
        res = client.post("/api/stocks/RELIANCE/fundamentals/refresh")
        self.assertEqual(res.status_code, 200, res.get_json())
        self.assertEqual(res.get_json()["return_on_equity_pct"], 14.5)
        self.assertEqual(res.get_json()["debt_to_equity"], 44.1)
        self.assertEqual(res.get_json()["industry"], "Oil & Gas")
        again = client.get("/api/stocks/RELIANCE/fundamentals").get_json()
        self.assertEqual(again["revenue_growth_pct"], 8.2)
        self.assertEqual(again["gross_margin_pct"], 35.0)

    def test_nse_supplement_merges_industry(self):
        def fake_ext(sc):
            return {"RELIANCE": {"market_cap": 1.7e13, "pe_ratio": 20.0,
                                 "dividend_yield": 0.4}}

        def fake_sup(sc):
            return {"RELIANCE": {"industry": "Oil & Gas"}} if "RELIANCE" in sc else {}

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        client = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                            auth_required=False, fundamentals_fetcher=fake_ext,
                            fundamentals_supplement_fetcher=fake_sup).test_client()
        res = client.post("/api/stocks/RELIANCE/fundamentals/refresh")
        self.assertEqual(res.status_code, 200, res.get_json())
        self.assertEqual(res.get_json()["industry"], "Oil & Gas")

    def test_financials_and_shareholding(self):
        def fake_fin(sc):
            return {"RELIANCE": [
                {"date": "2024-03-31", "revenue": 1000.0, "net_income": 100.0,
                 "total_debt": 400.0, "cash": 50.0, "equity": 1000.0},
                {"date": "2025-03-31", "revenue": 1100.0, "net_income": 150.0,
                 "total_debt": 500.0, "cash": 80.0, "equity": 1000.0}]}

        def fake_sh(sc):
            return {"RELIANCE": [{"quarter": "2025-09-30", "promoter_pct": 50.0,
                                  "fii_pct": 20.0, "dii_pct": 15.0,
                                  "public_pct": 15.0}]}

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        client = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                            auth_required=False, financials_fetcher=fake_fin,
                            shareholding_fetcher=fake_sh).test_client()
        data = client.get("/api/stocks/RELIANCE/financials").get_json()
        self.assertEqual(len(data["financials"]), 2)
        self.assertEqual(data["ratios"]["return_on_equity_pct"], 15.0)
        self.assertEqual(data["ratios"]["debt_to_equity"], 50.0)
        self.assertEqual(data["ratios"]["revenue_growth_pct"], 10.0)
        self.assertEqual(data["shareholding"][0]["fii_pct"], 20.0)
        # Cached on second read; refresh endpoint also works.
        again = client.post("/api/stocks/RELIANCE/financials/refresh").get_json()
        self.assertEqual(len(again["financials"]), 2)
        self.assertEqual(client.get("/api/stocks/NOPE/financials").status_code, 404)

    def test_corporate_actions_history(self):
        def fake_corp(sc):
            return {"AAPL": {
                "dividends": [{"date": "2025-11-07", "amount": 0.26},
                              {"date": "2026-02-06", "amount": 0.26}],
                "splits": [{"date": "2020-08-28", "ratio": 4.0}]}}

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        client = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                            auth_required=False,
                            corp_actions_fetcher=fake_corp).test_client()
        data = client.get("/api/stocks/AAPL/corporate-actions").get_json()
        self.assertEqual(len(data["dividends"]), 2)
        self.assertEqual(data["dividends"][0]["amount"], 0.26)
        self.assertEqual(data["splits"][0]["ratio"], 4.0)
        self.assertIsNotNone(data["fetched_at"])
        # Cached on second read; refresh works; unknown symbol 404.
        again = client.post(
            "/api/stocks/AAPL/corporate-actions/refresh").get_json()
        self.assertEqual(len(again["dividends"]), 2)
        self.assertEqual(
            client.get("/api/stocks/NOPE/corporate-actions").status_code, 404)

    def test_quarterly_insider_holders(self):
        def fake_q(sc):
            return {"AAPL": [
                {"date": "2026-06-30", "revenue": 90000.0, "net_income": 20000.0,
                 "total_debt": 90000.0, "cash": 30000.0, "equity": 60000.0},
                {"date": "2026-09-30", "revenue": 95000.0, "net_income": 22000.0,
                 "total_debt": 88000.0, "cash": 32000.0, "equity": 64000.0}]}

        def fake_ins(sc):
            return {"AAPL": [{"date": "2026-11-01", "insider": "Cook Timothy D",
                              "shares": 1000.0, "value": 250000.0,
                              "transaction": "Sale"}]}

        def fake_hold(sc):
            return {"AAPL": [{"holder": "Vanguard Group", "shares": 1.3e9,
                              "pct_out": 8.5, "value": 3.0e11,
                              "date_reported": "2026-09-30"}]}

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        client = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                            auth_required=False, quarterly_fetcher=fake_q,
                            insider_fetcher=fake_ins, holders_fetcher=fake_hold).test_client()
        q = client.get("/api/stocks/AAPL/quarterly").get_json()
        self.assertEqual(len(q["quarterly"]), 2)
        self.assertEqual(q["quarterly"][1]["revenue"], 95000.0)
        ins = client.get("/api/stocks/AAPL/insider").get_json()
        self.assertEqual(ins["transactions"][0]["insider"], "Cook Timothy D")
        self.assertEqual(ins["transactions"][0]["shares"], 1000.0)
        hold = client.get("/api/stocks/AAPL/holders").get_json()
        self.assertEqual(hold["holders"][0]["holder"], "Vanguard Group")
        # Refresh endpoints + 404s.
        self.assertEqual(client.post(
            "/api/stocks/AAPL/quarterly/refresh").status_code, 200)
        self.assertEqual(client.post(
            "/api/stocks/AAPL/insider/refresh").status_code, 200)
        self.assertEqual(client.post(
            "/api/stocks/AAPL/holders/refresh").status_code, 200)
        for path in ("quarterly", "insider", "holders"):
            self.assertEqual(
                client.get(f"/api/stocks/NOPE/{path}").status_code, 404, path)

    def test_market_flows_endpoint(self):
        def fake_flows(days=90):
            return [{"date": "2026-12-10", "fii_net": 100.0, "dii_net": -40.0},
                    {"date": "2026-12-11", "fii_net": -150.0, "dii_net": 60.0},
                    {"date": "2026-12-12", "fii_net": 200.0, "dii_net": 10.0}]

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        client = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                            auth_required=False, flows_fetcher=fake_flows).test_client()
        data = client.get("/api/market-flows?days=2").get_json()
        self.assertEqual(len(data["flows"]), 2)
        self.assertEqual(data["fii_net_total"], 50.0)
        self.assertEqual(data["dii_net_total"], 70.0)
        self.assertEqual(client.get("/api/market-flows?days=0").status_code, 400)
        self.assertEqual(client.get("/api/market-flows?days=abc").status_code, 400)

    def test_bulk_refresh_and_screener_filters(self):
        res = self.client.post("/api/fundamentals/refresh?market=ALL").get_json()
        self.assertEqual(res["updated"], 3)
        # P/E >= 25 keeps AAPL (30) only; NVDA unknown P/E is excluded.
        data = self.client.get("/api/screener?market=US&min_pe=25").get_json()
        self.assertEqual([r["symbol"] for r in data["results"]], ["AAPL"])
        # Market-cap floor in listing currency: only RELIANCE (INR 1.7e13) >= 1e13.
        data = self.client.get("/api/screener?min_market_cap=1e13").get_json()
        self.assertEqual([r["symbol"] for r in data["results"]], ["RELIANCE"])
        # Sort by P/E descending puts known values first, unknowns last.
        data = self.client.get("/api/screener?sort=pe_ratio&order=desc").get_json()
        pes = [r["pe_ratio"] for r in data["results"]]
        self.assertEqual(pes[:2], [30.0, 20.0])
        self.assertIsNone(pes[-1])

    def test_scheduled_refresh_due_logic(self):
        from datetime import datetime

        from market import UNIVERSE

        app = self.client.application
        fn = app.config["REFRESH_FUNDAMENTALS"]
        data = app.config["FUNDAMENTALS"]
        # Nothing cached yet -> due, refresh runs (synchronously here).
        self.assertTrue(fn())
        self.assertTrue(data["AAPL"]["market_cap"] == FAKE["AAPL"]["market_cap"])
        # Mark every symbol freshly fetched -> not due.
        for sym in UNIVERSE:
            data[sym] = {"fetched_at": datetime.now().isoformat()}
        self.assertFalse(fn())
        # One stale entry makes it due again.
        data["AAPL"] = {"fetched_at": "2000-01-01T00:00:00"}
        self.assertTrue(fn())

    def test_screener_fundamentals_validation(self):
        for qs in ("min_pe=30&max_pe=10", "min_market_cap=9e12&max_market_cap=1e12",
                   "min_pe=abc"):
            self.assertEqual(self.client.get(f"/api/screener?{qs}").status_code, 400, qs)


    def test_analyst_consensus_and_upside_filter(self):
        def fake(sc):
            return {"AAPL": {"market_cap": 3e12, "pe_ratio": 30.0, "dividend_yield": 0.5,
                             "target_mean": 300.0, "target_high": 350.0, "target_low": 250.0,
                             "recommendation_mean": 1.8, "analyst_count": 40}} \
                if "AAPL" in sc else {}

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        market = MarketEngine()
        client = create_app(db_path=f.name, market=market, start_live=False,
                            auth_required=False, fundamentals_fetcher=fake).test_client()
        client.post("/api/fundamentals/refresh?market=ALL")
        payload = client.get("/api/stocks/AAPL/fundamentals").get_json()
        price = market.get("AAPL")["price"]
        self.assertEqual(payload["recommendation_mean"], 1.8)
        self.assertAlmostEqual(payload["target_upside_pct"],
                               (300.0 / price - 1) * 100, delta=0.1)
        rows = client.get("/api/screener?min_target_upside_pct=0").get_json()["results"]
        self.assertTrue(rows)
        self.assertTrue(all(r["target_upside_pct"] is not None and r["target_upside_pct"] >= 0
                            for r in rows))


    def test_pe_percentile_history(self):
        cache = FundamentalsCache(self.db_path)
        for pe in (10.0, 20.0, 30.0):
            cache.save("AAPL", {"pe_ratio": pe})
        self.assertEqual(cache.pe_percentile("AAPL"), 100.0)
        self.assertEqual(cache.pe_percentile("AAPL", 25.0), 66.7)
        self.assertIsNone(cache.pe_percentile("MSFT", 15.0))  # no history

    def test_oi_history_and_max_pain(self):
        cache = FundamentalsCache(self.db_path)
        # 0 snapshots -> clean empty response
        empty = cache.oi_history("AAPL", days=30)
        self.assertEqual(empty["snapshots"], [])
        self.assertIsNone(empty["expiry"])

        # Insert 3 snapshots with distinct timestamps
        with cache._connect() as conn:
            rows = [
                ("AAPL", "2026-01-16", 100.0, "call", 100, "2026-01-01T10:00:00"),
                ("AAPL", "2026-01-16", 100.0, "put", 200, "2026-01-01T10:00:00"),
                ("AAPL", "2026-01-16", 110.0, "call", 500, "2026-01-01T10:00:00"),
                ("AAPL", "2026-01-16", 110.0, "put", 50, "2026-01-01T10:00:00"),
                ("AAPL", "2026-01-16", 100.0, "call", 150, "2026-01-02T10:00:00"),
                ("AAPL", "2026-01-16", 100.0, "put", 250, "2026-01-02T10:00:00"),
                ("AAPL", "2026-01-16", 110.0, "call", 400, "2026-01-02T10:00:00"),
                ("AAPL", "2026-01-16", 110.0, "put", 100, "2026-01-02T10:00:00"),
                ("AAPL", "2026-01-16", 100.0, "call", 200, "2026-01-03T10:00:00"),
                ("AAPL", "2026-01-16", 100.0, "put", 300, "2026-01-03T10:00:00"),
                ("AAPL", "2026-01-16", 110.0, "call", 300, "2026-01-03T10:00:00"),
                ("AAPL", "2026-01-16", 110.0, "put", 150, "2026-01-03T10:00:00"),
            ]
            conn.executemany(
                "INSERT INTO oi_snapshots (symbol, expiry, strike, kind, open_interest, fetched_at) "
                "VALUES (?, ?, ?, ?, ?, ?)", rows)
        hist = cache.oi_history("AAPL", days=0)
        self.assertEqual(len(hist["snapshots"]), 3)
        self.assertEqual(hist["strikes"], [100.0, 110.0])
        # Snapshot 1: call=600, put=250 -> PCR = 250/600 = 0.417;
        # Max pain: at 100 -> put_pain=(110-100)*50=500; at 110 -> call_pain=(110-100)*100=1000 -> min is 100.0
        s0 = hist["snapshots"][0]
        self.assertEqual((s0["call_oi"], s0["put_oi"]), (600, 250))
        self.assertAlmostEqual(s0["pcr"], 0.417, places=3)
        self.assertEqual(s0["max_pain"], 100.0)


if __name__ == "__main__":
    unittest.main()
