import unittest

from fundamentals import black_scholes_greeks, iv_rank


class OptionsGreeksTests(unittest.TestCase):
    def test_black_scholes_greeks_within_1e6(self):
        # Standard fixture: S=100, K=100, T=1.0, r=0.05, sigma=0.20
        # Call price = 10.45058357, delta = 0.63683065, gamma = 0.01876202, vega = 37.52403469
        g = black_scholes_greeks(100.0, 100.0, 1.0, 0.05, 0.20, kind="call")
        self.assertAlmostEqual(g["price"], 10.45058357, places=6)
        self.assertAlmostEqual(g["delta"], 0.63683065, places=6)
        self.assertAlmostEqual(g["gamma"], 0.01876202, places=6)
        self.assertAlmostEqual(g["vega"], 37.52403469, places=6)

        # Put-call parity: C - P = S - K * exp(-rT)
        p = black_scholes_greeks(100.0, 100.0, 1.0, 0.05, 0.20, kind="put")
        self.assertAlmostEqual(p["delta"], g["delta"] - 1.0, places=6)

    def test_iv_rank(self):
        self.assertEqual(iv_rank(30.0, [20.0, 40.0]), 50.0)
        self.assertIsNone(iv_rank(30.0, [30.0, 30.0]))
        self.assertIsNone(iv_rank(30.0, []))


if __name__ == "__main__":
    unittest.main()
