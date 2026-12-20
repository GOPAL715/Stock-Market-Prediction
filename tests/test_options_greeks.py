import math
import unittest

from fundamentals import (black_scholes_greeks, implied_volatility,
                          iv_percentile, iv_rank, options_analytics)


class OptionsGreeksTests(unittest.TestCase):
    def test_black_scholes_greeks_within_1e6(self):
        # Standard fixture: S=100, K=100, T=1.0, r=0.05, sigma=0.20
        g = black_scholes_greeks(100.0, 100.0, 1.0, 0.05, 0.20, kind="call")
        self.assertAlmostEqual(g["price"], 10.45058357, places=6)
        self.assertAlmostEqual(g["delta"], 0.63683065, places=6)
        self.assertAlmostEqual(g["gamma"], 0.01876202, places=6)
        self.assertAlmostEqual(g["vega"], 37.52403469, places=6)

        p = black_scholes_greeks(100.0, 100.0, 1.0, 0.05, 0.20, kind="put")
        self.assertAlmostEqual(p["delta"], g["delta"] - 1.0, places=6)
        self.assertAlmostEqual(g["price"] - p["price"],
                               100.0 - 100.0 * math.exp(-0.05), places=6)

    def test_iv_round_trip(self):
        for sigma in (0.08, 0.25, 0.8):
            for kind in ("call", "put"):
                price = black_scholes_greeks(
                    100.0, 105.0, 0.5, 0.03, sigma, kind)["price"]
                iv = implied_volatility(price, 100.0, 105.0, 0.5, 0.03, kind)
                self.assertIsNotNone(iv)
                self.assertAlmostEqual(iv, sigma, places=4)
                back = black_scholes_greeks(
                    100.0, 105.0, 0.5, 0.03, iv, kind)["price"]
                self.assertAlmostEqual(back, price, places=4)

    def test_iv_no_convergence_returns_none_not_nan(self):
        self.assertIsNone(implied_volatility(0.0, 100, 100, 0.5, 0.01))
        self.assertIsNone(implied_volatility(5.0, 100, 100, 0.0, 0.01))
        # below intrinsic (no time value left)
        self.assertIsNone(implied_volatility(1.0, 100, 50, 0.5, 0.0, "call"))
        # above the price at sigma=5.0 (outside the bounded bracket)
        self.assertIsNone(implied_volatility(1e9, 100, 100, 0.5, 0.01))

    def test_iv_rank_and_percentile(self):
        self.assertEqual(iv_rank(30.0, [20.0, 40.0]), 50.0)
        self.assertIsNone(iv_rank(30.0, [30.0, 30.0]))
        self.assertIsNone(iv_rank(30.0, []))
        self.assertEqual(iv_percentile(30.0, [20.0, 30.0, 40.0]), 66.67)
        self.assertIsNone(iv_percentile(30.0, []))

    def _chain(self, sigma_fn):
        S, T, r = 100.0, 0.25, 0.01
        rows = []
        for K in range(80, 121, 5):
            if K == 95:  # illiquid strike
                rows.append({"strike": float(K), "bid": 0, "ask": 0,
                             "last_price": None})
                continue
            price = black_scholes_greeks(S, float(K), T, r,
                                         sigma_fn(K), "call")["price"]
            rows.append({"strike": float(K), "bid": price - 0.01,
                         "ask": price + 0.01, "last_price": price})
        return rows, S, T, r

    def test_synthetic_chain_reconciles_end_to_end(self):
        rows, S, T, r = self._chain(lambda K: 0.25)
        res = options_analytics(rows, S, T, r=r, kind="call")
        self.assertEqual(res["liquid_strikes"], len(rows) - 1)
        illiquid = [o for o in res["rows"] if o["strike"] == 95.0][0]
        self.assertIsNone(illiquid["iv_pct"])
        self.assertIsNone(illiquid["delta"])
        for o in res["rows"]:
            for v in o.values():
                self.assertFalse(isinstance(v, float) and math.isnan(v))
        liquid = [o for o in res["rows"] if o["iv_pct"] is not None]
        for o in liquid:
            self.assertAlmostEqual(o["iv_pct"], 25.0, places=1)
        self.assertAlmostEqual(res["atm_iv_pct"], 25.0, places=1)
        self.assertAlmostEqual(res["skew_10pct"], 0.0, places=1)

    def test_skew_sign_follows_vol_smile(self):
        rows, S, T, r = self._chain(lambda K: 0.35 - 0.002 * (K - 100))
        res = options_analytics(rows, S, T, r=r, kind="call")
        self.assertLess(res["skew_10pct"], 0.0)


if __name__ == "__main__":
    unittest.main()
