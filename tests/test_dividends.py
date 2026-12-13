import tempfile
import unittest
from datetime import date, timedelta

from app import create_app
from market import MarketEngine


def fake_dividends(symbol_currency):
    out = {}
    for sym in symbol_currency:
        if sym == "AAPL":
            out[sym] = {"ex_date": (date.today() + timedelta(days=10)).isoformat(),
                        "payment_date": (date.today() + timedelta(days=24)).isoformat(),
                        "dividend_rate": 0.26}
        elif sym == "TCS":
            out[sym] = {"ex_date": (date.today() + timedelta(days=40)).isoformat(),
                        "payment_date": None, "dividend_rate": 30.0}
        elif sym == "RELIANCE":
            out[sym] = {"ex_date": (date.today() - timedelta(days=5)).isoformat(),
                        "payment_date": None, "dividend_rate": 5.0}
    return out


class TestDividends(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.app = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                              auth_required=False, dividends_fetcher=fake_dividends)
        self.client = self.app.test_client()

    def test_refresh_and_upcoming(self):
        res = self.client.post("/api/stocks/AAPL/dividend/refresh")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["days_to_ex"], 10)
        # Prediction payload carries the cached ex-dividend countdown.
        pred = self.client.get("/api/stocks/AAPL/prediction").get_json()
        self.assertEqual(pred["dividend"]["days_to_ex"], 10)
        self.assertEqual(pred["dividend"]["symbol"], "AAPL")
        self.client.post("/api/dividends/refresh?market=ALL")
        data = self.client.get("/api/dividends/upcoming?days=90").get_json()
        syms = [r["symbol"] for r in data["upcoming"]]
        self.assertEqual(syms, ["AAPL", "TCS"])  # RELIANCE ex-date already past
        self.assertEqual(self.client.get("/dividends").status_code, 200)
        self.assertEqual(self.client.get(
            "/api/dividends/upcoming?days=-1").status_code, 400)

    def test_scheduler_due(self):
        fn = self.app.config["REFRESH_DIVIDENDS"]
        self.assertTrue(fn())  # nothing cached -> refresh (sync here)
        data = self.app.config["DIVIDENDS"]
        from datetime import datetime
        for sym in MarketEngine().symbols():
            data.setdefault(sym, {"fetched_at": datetime.now().isoformat()})
        self.assertFalse(fn())  # all fresh now


    def test_screener_dividend_filters(self):
        def fake_fund(sc):
            yields = {"AAPL": 0.5, "TCS": 1.8, "RELIANCE": 0.4}
            return {s: {"market_cap": 1e11, "pe_ratio": 15.0,
                        "dividend_yield": yields[s]}
                    for s in sc if s in yields}

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        client = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                            auth_required=False, dividends_fetcher=fake_dividends,
                            fundamentals_fetcher=fake_fund).test_client()
        client.post("/api/dividends/refresh?market=ALL")
        client.post("/api/fundamentals/refresh?market=ALL")
        rows = client.get("/api/screener?min_dividend_yield=1").get_json()["results"]
        self.assertEqual([r["symbol"] for r in rows], ["TCS"])
        rows = client.get("/api/screener?ex_dividend_within_days=30").get_json()["results"]
        self.assertEqual([r["symbol"] for r in rows], ["AAPL"])
        self.assertEqual(client.get(
            "/api/screener?min_dividend_yield=-1").status_code, 400)


    def test_dividend_income_endpoint(self):
        self.client.post("/api/portfolio", json={"symbol": "AAPL", "qty": 10, "buy_price": 100})
        self.client.post("/api/dividends/refresh?market=ALL")
        data = self.client.get("/api/portfolio/dividend-income").get_json()
        usd = data["by_currency"]["USD"]
        self.assertEqual(usd["annual_income"], 2.6)  # 10 shares x $0.26 rate
        self.assertEqual(usd["upcoming"][0]["symbol"], "AAPL")
        self.assertEqual(usd["upcoming"][0]["next_income"], 2.6)


if __name__ == "__main__":
    unittest.main()
