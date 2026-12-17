import math
import unittest

from market import MarketEngine
from prediction import HORIZONS, monte_carlo_fan, predict_symbol


class TestPrediction(unittest.TestCase):
    def setUp(self):
        self.market = MarketEngine()

    def predict(self, symbol):
        q = self.market.get(symbol)
        return predict_symbol(symbol, self.market.closes(symbol), q["price"], quote=q)

    def test_forecast_shape_and_intervals(self):
        p = self.predict("AAPL")
        self.assertEqual([x["horizon_days"] for x in p["predictions"]], list(HORIZONS))
        self.assertEqual(len(p["forecast_path"]), 90)
        for row in p["predictions"]:
            self.assertLess(row["low"], row["predicted_price"])
            self.assertLess(row["predicted_price"], row["high"])
            self.assertGreater(row["predicted_price"], 0)

    def test_signal_confidence_and_backtest_present(self):
        p = self.predict("RELIANCE")
        self.assertIn(p["signal"], {"Bullish", "Bearish", "Neutral"})
        self.assertIn(p["confidence"], {"High", "Medium", "Low"})
        self.assertEqual(set(p["signals"]), {str(h) for h in HORIZONS})
        ens = p["backtest"]["ensemble"]
        self.assertGreater(ens["rmse_pct"], 0)
        self.assertTrue(0 <= ens["directional_accuracy_pct"] <= 100)
        self.assertAlmostEqual(sum(p["backtest"]["weights"].values()), 1.0, places=2)

    def test_indicators(self):
        p = self.predict("TCS")
        ind = p["indicators"]
        self.assertTrue(0 <= ind["rsi_14"] <= 100)
        self.assertGreater(ind["sma_50"], 0)
        self.assertGreater(ind["sma_200"], 0)
        self.assertGreater(ind["volatility_30d_annualized_pct"], 0)

    def test_deterministic_for_same_history(self):
        a, b = self.predict("NVDA"), self.predict("NVDA")
        self.assertEqual(a["predictions"], b["predictions"])
        self.assertEqual(a["forecast_path"], b["forecast_path"])

    def test_horizon_weights_and_bias_correction(self):
        p = self.predict("AAPL")
        self.assertTrue(p["model_version"].startswith("v7"))
        wbh = p["backtest"]["weights_by_horizon"]
        self.assertEqual(set(wbh), {"1", "7", "30", "90"})
        for w in wbh.values():
            self.assertAlmostEqual(sum(w.values()), 1.0, places=2)
        self.assertEqual(set(p["backtest"]["ensemble_by_horizon"]),
                         {"1", "7", "30", "90"})
        self.assertEqual(set(p["backtest"]["bias_pct_by_horizon"]),
                         {"1", "7", "30", "90"})

    def test_volatility_regime(self):
        p = self.predict("AAPL")
        ind = p["indicators"]
        self.assertIn(ind["volatility_regime"], {"Low", "Normal", "Elevated", "High"})
        self.assertTrue(0 <= ind["volatility_percentile"] <= 100)

    def test_trend_strength(self):
        ind = self.predict("AAPL")["indicators"]
        self.assertTrue(0 <= ind["trend_strength"] <= 100)
        self.assertIn(ind["trend_strength_label"],
                      {"Strong bullish", "Bullish", "Neutral", "Bearish", "Strong bearish"})

    def test_monte_carlo_fan(self):
        closes = self.market.closes("AAPL")
        fan = monte_carlo_fan(closes)
        self.assertEqual(len(fan), 90)
        self.assertEqual(fan, monte_carlo_fan(closes))  # deterministic
        for row in fan:
            self.assertLessEqual(row["p10"], row["p50"])
            self.assertLessEqual(row["p50"], row["p90"])
        self.assertGreater(fan[-1]["p90"], fan[-1]["p10"])

    def test_52w_range_indicators(self):
        ind = self.predict("AAPL")["indicators"]
        self.assertGreaterEqual(ind["high_52w"], ind["low_52w"])
        self.assertLessEqual(ind["pct_from_52w_high"], 0)

    def test_conformal_intervals_present_and_sane(self):
        import random as _r

        from prediction import _backtest

        rng = _r.Random(11)
        price, closes = 100.0, []
        for _ in range(900):
            price *= math.exp(rng.gauss(0.0004, 0.015))
            closes.append(round(price, 2))
        _m, _w, _s, extra = _backtest(closes)
        q = extra["conformal_q_by_horizon"]
        for h in (1, 7, 30, 90):
            self.assertIsNotNone(q[h], h)
            self.assertGreater(q[h], 0, h)
        p = predict_symbol("AAPL", closes)
        for e in p["predictions"]:
            self.assertLess(e["low"], e["predicted_price"], e)
            self.assertGreater(e["high"], e["predicted_price"], e)

    def test_insufficient_history_rejected(self):
        with self.assertRaises(ValueError):
            predict_symbol("AAPL", [100.0] * 50)


if __name__ == "__main__":
    unittest.main()
