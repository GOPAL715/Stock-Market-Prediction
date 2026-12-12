import tempfile
import unittest

from app import create_app
from db import Store
from market import MarketEngine
from tracking import backfill


class TestReports(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.market = MarketEngine()
        backfill(self.market, Store(f.name), ["AAPL"])
        self.client = create_app(db_path=f.name, market=self.market,
                                 start_live=False, auth_required=False).test_client()
        self.client.post("/api/portfolio", json={"symbol": "AAPL", "qty": 3, "buy_price": 100})
        price = self.market.get("NVDA")["price"]
        self.client.post("/api/alerts", json={
            "symbol": "NVDA", "condition": "above", "target_price": round(price * 1.5, 2)})

    def check_csv(self, url, needle):
        res = self.client.get(url)
        self.assertEqual(res.status_code, 200, url)
        self.assertIn("text/csv", res.headers["Content-Type"])
        self.assertIn("attachment", res.headers["Content-Disposition"])
        body = res.get_data(as_text=True)
        self.assertIn("symbol", body.splitlines()[0])
        self.assertIn(needle, body)
        return body

    def test_portfolio_csv(self):
        self.check_csv("/api/reports/portfolio.csv", "AAPL")

    def test_predictions_csv(self):
        self.check_csv("/api/reports/predictions.csv?horizon=7&market=US", "AAPL")
        self.assertEqual(self.client.get(
            "/api/reports/predictions.csv?horizon=3").status_code, 400)

    def test_alerts_csv(self):
        self.check_csv("/api/reports/alerts.csv", "NVDA")

    def test_accuracy_csv(self):
        self.check_csv("/api/reports/accuracy.csv?source=backfill", "AAPL")
        self.assertEqual(self.client.get(
            "/api/reports/accuracy.csv?market=XX").status_code, 400)


if __name__ == "__main__":
    unittest.main()
