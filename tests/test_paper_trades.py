import tempfile
import unittest

from app import create_app
from market import MarketEngine


class TestPaperTrades(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.app = create_app(db_path=f.name, market=MarketEngine(),
                              start_live=False, auth_required=False)
        self.client = self.app.test_client()

    def add(self, **kw):
        return self.client.post("/api/paper-trades", json=kw)

    def test_manual_journal_and_summary(self):
        self.assertEqual(self.add(symbol="AAPL", side="buy", qty=10, price=100).status_code, 201)
        self.add(symbol="AAPL", side="buy", qty=10, price=120)
        self.add(symbol="AAPL", side="sell", qty=5, price=150)
        # Short round-trip on MSFT.
        self.add(symbol="MSFT", side="sell", qty=4, price=200)
        self.add(symbol="MSFT", side="buy", qty=4, price=150)
        data = self.client.get("/api/paper-trades").get_json()
        self.assertEqual(len(data["trades"]), 5)
        pos = {p["symbol"]: p for p in data["positions"]}
        self.assertEqual(pos["AAPL"]["qty"], 15)
        self.assertEqual(pos["AAPL"]["avg_price"], 110.0)
        self.assertEqual(pos["AAPL"]["realized_pnl"], 200.0)
        self.assertEqual(pos["MSFT"]["qty"], 0)
        self.assertEqual(pos["MSFT"]["realized_pnl"], 200.0)
        self.assertEqual(data["realized_by_currency"]["USD"], 400.0)
        # FIFO: AAPL sell 5@150 closes the 100-lot first -> +250 (vs avg-cost 200).
        self.assertEqual(pos["AAPL"]["fifo_realized_pnl"], 250.0)
        self.assertEqual(data["fifo_realized_by_currency"]["USD"], 450.0)

    def test_split_adjusted_pnl(self):
        from tracking import paper_summary

        trades = [
            {"symbol": "AAPL", "side": "buy", "qty": 10, "price": 400,
             "created_at": "2020-01-01"},
            {"symbol": "AAPL", "side": "sell", "qty": 40, "price": 110,
             "created_at": "2020-09-01"}]
        ca = {"AAPL": {"splits": [{"date": "2020-08-28", "ratio": 4.0}],
                       "dividends": []}}
        s = paper_summary(trades, {"AAPL": {"price": 110, "currency": "USD"}},
                          corp_actions=ca)
        pos = s["positions"][0]
        # Pre-split lot restated to 40 @ 100 -> realized (110-100)*40.
        self.assertEqual(pos["realized_pnl"], 400.0)
        self.assertEqual(pos["qty"], 0)

    def test_dividend_cash_accrues(self):
        from tracking import paper_summary

        ca = {"AAPL": {"splits": [],
                       "dividends": [{"date": "2026-02-01", "amount": 0.5}]}}
        long_trades = [{"symbol": "AAPL", "side": "buy", "qty": 10, "price": 100,
                        "created_at": "2026-01-01"}]
        s = paper_summary(long_trades, {"AAPL": {"price": 100, "currency": "USD"}},
                          corp_actions=ca)
        self.assertEqual(s["positions"][0]["dividends_cash"], 5.0)
        self.assertEqual(s["dividends_by_currency"]["USD"], 5.0)
        short_trades = [{"symbol": "AAPL", "side": "sell", "qty": 10, "price": 100,
                         "created_at": "2026-01-01"}]
        s2 = paper_summary(short_trades, {"AAPL": {"price": 100, "currency": "USD"}},
                           corp_actions=ca)
        self.assertEqual(s2["positions"][0]["dividends_cash"], -5.0)

    def test_endpoint_dividends_cash(self):
        def fake_ca(sc):
            return {"AAPL": {"dividends": [{"date": "2999-01-01", "amount": 0.5}],
                             "splits": []}}

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        client = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                            auth_required=False,
                            corp_actions_fetcher=fake_ca).test_client()
        client.get("/api/stocks/AAPL/corporate-actions")  # cache actions
        self.assertEqual(client.post("/api/paper-trades", json={
            "symbol": "AAPL", "side": "buy", "qty": 10, "price": 100}).status_code, 201)
        data = client.get("/api/paper-trades").get_json()
        pos = {p["symbol"]: p for p in data["positions"]}
        self.assertEqual(pos["AAPL"]["dividends_cash"], 5.0)
        self.assertEqual(data["dividends_by_currency"]["USD"], 5.0)

    def test_validation_and_delete(self):
        self.assertEqual(self.add(symbol="NOPE", side="buy", qty=1).status_code, 400)
        self.assertEqual(self.add(symbol="AAPL", side="hold", qty=1).status_code, 400)
        self.assertEqual(self.add(symbol="AAPL", side="buy", qty=0).status_code, 400)
        self.assertEqual(self.add(symbol="AAPL", side="buy", qty=1, price=-5).status_code, 400)
        self.assertEqual(self.add(symbol="AAPL", side="buy").status_code, 400)
        row = self.add(symbol="AAPL", side="buy", qty=1, price=100).get_json()
        self.assertEqual(self.client.delete(
            "/api/paper-trades/9999").status_code, 404)
        self.assertEqual(self.client.delete(
            f"/api/paper-trades/{row['id']}").status_code, 200)
        self.assertEqual(self.client.get("/api/paper-trades").get_json()["trades"], [])

    def test_from_backtest_stance(self):
        res = self.client.post("/api/paper-trades/from-backtest", json={
            "symbol": "AAPL", "strategy": "sma", "fast": 5, "slow": 20})
        self.assertEqual(res.status_code, 200, res.get_json())
        out = res.get_json()
        self.assertIn(out["action"], {"buy", "sell", "none"})
        self.assertEqual(out["net_qty_before"], 0)
        if out["action"] == "buy":
            trades = self.client.get("/api/paper-trades").get_json()["trades"]
            self.assertEqual(trades[-1]["source"], "backtest:sma")
        self.assertEqual(self.client.post(
            "/api/paper-trades/from-backtest",
            json={"symbol": "NOPE"}).status_code, 404)

    def test_auto_paper_from_alert(self):
        res = self.client.put("/api/account/settings", json={
            "paper_auto_alerts": "1", "paper_qty": "2"})
        self.assertEqual(res.status_code, 200, res.get_json())
        self.assertEqual(self.client.put("/api/account/settings", json={
            "paper_qty": "0"}).status_code, 400)
        price = self.client.get("/api/stocks/AAPL").get_json()["price"]
        self.client.post("/api/alerts", json={
            "symbol": "AAPL", "condition": "below",
            "target_price": round(price * 1.5, 2)})
        self.app.config["EVALUATE_ALERTS"]()
        trades = self.client.get("/api/paper-trades").get_json()["trades"]
        self.assertEqual(len(trades), 1)
        self.assertEqual(trades[0]["source"], "alert")
        self.assertEqual(trades[0]["side"], "sell")  # 'below' alert -> sell
        self.assertEqual(trades[0]["qty"], 2.0)


if __name__ == "__main__":
    unittest.main()
