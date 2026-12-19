import unittest

from tax import compute_capital_gains


class TaxReportingTests(unittest.TestCase):
    def test_in_and_us_stcg_ltcg(self):
        lots = [
            {"buy_date": "2024-01-01", "sell_date": "2024-06-01", "buy_price": 100, "sell_price": 120, "qty": 10},
            {"buy_date": "2023-01-01", "sell_date": "2024-06-01", "buy_price": 100, "sell_price": 150, "qty": 5},
        ]
        res_in = compute_capital_gains(lots, jurisdiction="IN")
        self.assertEqual((res_in["stcg"], res_in["ltcg"], res_in["total_gain"]), (200.0, 250.0, 450.0))
        res_us = compute_capital_gains(lots, jurisdiction="US")
        self.assertEqual(res_us["jurisdiction"], "US")


if __name__ == "__main__":
    unittest.main()
