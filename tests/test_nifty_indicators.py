import unittest

from nifty_indicators import compute_ema, compute_rsi, simulate_trade_with_costs


class TestNiftyIndicators(unittest.TestCase):
    def test_ema_hand_calculated(self):
        prices = [10.0, 12.0, 14.0, 16.0]
        ema = compute_ema(prices, period=3)
        # SMA(10,12,14) = 12.0; k = 2/(3+1) = 0.5; next = (16-12)*0.5 + 12 = 14.0
        self.assertEqual(ema, [None, None, 12.0, 14.0])

    def test_rsi_bounds(self):
        prices = [100.0, 102.0, 104.0, 103.0, 105.0, 107.0]
        rsi = compute_rsi(prices, period=3)
        self.assertIsNone(rsi[0])
        self.assertIsNotNone(rsi[-1])
        self.assertTrue(0.0 <= rsi[-1] <= 100.0)

    def test_trade_replay_includes_costs_and_slippage(self):
        res = simulate_trade_with_costs(
            100.0, 110.0, qty=10, commission_per_side=20.0, slippage_bps=10.0
        )
        self.assertLess(res["net_pnl"], res["gross_pnl"])
        self.assertEqual(res["assumptions"]["slippage_bps"], 10.0)


if __name__ == "__main__":
    unittest.main()
