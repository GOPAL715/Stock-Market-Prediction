import unittest
from datetime import date

from tax import (compute_capital_gains, fifo_lots, india_financial_year,
                 tax_report)


def _trade(sym, side, qty, price, when, tid=0):
    return {"id": tid, "symbol": sym, "side": side, "qty": qty,
            "price": price, "created_at": when}


class TaxReportingTests(unittest.TestCase):
    def test_in_and_us_stcg_ltcg(self):
        lots = [
            {"buy_date": "2024-01-01", "sell_date": "2024-06-01", "buy_price": 100, "sell_price": 120, "qty": 10, "holding_days": 152},
            {"buy_date": "2023-01-01", "sell_date": "2024-06-01", "buy_price": 100, "sell_price": 150, "qty": 5, "holding_days": 517},
        ]
        res_in = compute_capital_gains(lots, jurisdiction="IN")
        self.assertEqual((res_in["stcg"], res_in["ltcg"], res_in["total_gain"]), (200.0, 250.0, 450.0))
        self.assertEqual(list(res_in["by_period"]), ["2024-25"])
        res_us = compute_capital_gains(lots, jurisdiction="US")
        self.assertEqual(res_us["jurisdiction"], "US")
        self.assertEqual(res_us["by_period"]["2024"]["short_term"], 200.0)
        self.assertEqual(res_us["by_period"]["2024"]["long_term"], 250.0)
        with self.assertRaises(ValueError):
            compute_capital_gains(lots, jurisdiction="XX")

    def test_india_fy_boundary_and_leap_year(self):
        self.assertEqual(india_financial_year("2024-03-31"), "2023-24")
        self.assertEqual(india_financial_year("2024-04-01"), "2024-25")
        # 2024 is a leap year: Feb 29 is inside FY 2023-24.
        self.assertEqual(india_financial_year(date(2024, 2, 29)), "2023-24")
        lots = [
            {"buy_date": "2023-09-30", "sell_date": "2024-03-31", "buy_price": 100, "sell_price": 110, "qty": 1, "holding_days": 183},
            {"buy_date": "2023-09-30", "sell_date": "2024-04-01", "buy_price": 100, "sell_price": 110, "qty": 1, "holding_days": 184},
        ]
        res = compute_capital_gains(lots, jurisdiction="IN")
        self.assertEqual(res["by_period"]["2023-24"]["stcg"], 10.0)
        self.assertEqual(res["by_period"]["2024-25"]["stcg"], 10.0)

    def test_fifo_golden(self):
        trades = [
            _trade("AAPL", "buy", 10, 100, "2020-01-01", 1),
            _trade("AAPL", "buy", 10, 120, "2020-06-01", 2),
            _trade("AAPL", "sell", 15, 150, "2021-02-01", 3),
        ]
        fifo = fifo_lots(trades)
        self.assertEqual(len(fifo["closed_lots"]), 2)
        first, second = fifo["closed_lots"]
        # 10 from the first lot: (150-100)*10 = 500, held 397d -> LTCG
        self.assertEqual((first["qty"], first["pnl"], first["holding_days"]), (10.0, 500.0, 397))
        # 5 from the second lot: (150-120)*5 = 150, held 245d -> STCG
        self.assertEqual((second["qty"], second["pnl"], second["holding_days"]), (5.0, 150.0, 245))
        self.assertEqual(fifo["open_lots"], [{"symbol": "AAPL", "qty": 5.0,
                                              "price": 120.0, "buy_date": "2020-06-01"}])
        report = compute_capital_gains(fifo["closed_lots"], "IN")
        self.assertEqual((report["stcg"], report["ltcg"]), (150.0, 500.0))

    def test_wash_sale_flag_for_us(self):
        trades = [
            _trade("MSFT", "buy", 10, 100, "2024-01-01", 1),
            _trade("MSFT", "sell", 10, 90, "2024-03-01", 2),
            _trade("MSFT", "buy", 5, 92, "2024-03-20", 3),  # within 30 days
        ]
        report = tax_report(trades, "US")
        self.assertEqual(len(report["wash_sale_flagged"]), 1)
        self.assertIn("wash_sale_note", report["wash_sale_flagged"][0])
        self.assertEqual(tax_report(trades, "IN")["wash_sale_flagged"], [])


class TaxRouteTests(unittest.TestCase):
    def test_route_returns_report_and_validates(self):
        import tempfile
        from app import create_app
        from market import MarketEngine
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        app = create_app(db_path=tmp.name, market=MarketEngine(mode="simulated"),
                         start_live=False, auth_required=False)
        client = app.test_client()
        client.post("/api/paper-trades", json={"symbol": "AAPL", "side": "buy",
                                               "qty": 2, "price": 100})
        client.post("/api/paper-trades", json={"symbol": "AAPL", "side": "sell",
                                               "qty": 2, "price": 110})
        d = client.get("/api/paper-trades/tax?jurisdiction=IN").get_json()
        self.assertEqual(d["total_gain"], 20.0)
        self.assertIn("disclaimer", d)
        self.assertEqual(client.get("/api/paper-trades/tax?jurisdiction=XX").status_code, 400)


if __name__ == "__main__":
    unittest.main()
