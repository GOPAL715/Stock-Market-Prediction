import unittest

from market import MarketEngine
from prediction import (DRIVER_NAMES, compute_driver_attributions,
                        explain_forecast, predict_symbol)


class ForecastExplainabilityTests(unittest.TestCase):
    def setUp(self):
        self.market = MarketEngine(mode="simulated")
        self.closes = [c for _, c in self.market.dated_closes("AAPL")]

    def test_attribution_sums_to_predicted_delta(self):
        exp = explain_forecast("AAPL", self.closes, horizon_days=30)
        total = sum(exp["contributions_pct"].values())
        self.assertAlmostEqual(total, exp["predicted_change_pct"], places=3)
        drivers = exp["drivers"]
        self.assertEqual(set(drivers["contributions_pct"]), set(DRIVER_NAMES))
        self.assertAlmostEqual(
            sum(drivers["contributions_pct"].values()),
            exp["predicted_change_pct"], places=3)
        self.assertEqual(len(drivers["items"]), len(DRIVER_NAMES))

    def test_prediction_payload_carries_drivers_additively(self):
        payload = predict_symbol("AAPL", self.closes)
        # Existing output contract preserved.
        for key in ("predictions", "signals", "indicators", "backtest",
                    "forecast_path", "model_version"):
            self.assertIn(key, payload)
        drivers = payload["drivers"]
        self.assertEqual(set(drivers["contributions_pct"]), set(DRIVER_NAMES))
        p30 = next(p for p in payload["predictions"]
                   if p["horizon_days"] == 30)
        self.assertAlmostEqual(
            sum(drivers["contributions_pct"].values()),
            p30["change_pct"], places=2)

    def test_deterministic_and_missing_inputs_graceful(self):
        a = compute_driver_attributions(self.closes, 3.25, horizon_days=30)
        b = compute_driver_attributions(self.closes, 3.25, horizon_days=30)
        self.assertEqual(a, b)
        # No volume input -> volume value None and zero-ish score, no error.
        self.assertIsNone(a["contributions_pct"].get("missing"))
        self.assertIsNone(a["features"]["volume"]["value"])
        # Very short / malformed histories never raise or return NaN.
        short = compute_driver_attributions([100.0], 1.5)
        self.assertAlmostEqual(sum(short["contributions_pct"].values()), 1.5, places=3)
        empty = compute_driver_attributions([], -2.0)
        self.assertAlmostEqual(sum(empty["contributions_pct"].values()), -2.0, places=3)
        for item in empty["items"]:
            self.assertNotEqual(item["contribution_pct"], item["contribution_pct"] * 1e300)

    def test_volume_driver_uses_supplied_volumes(self):
        volumes = [1000.0] * (len(self.closes) - 5) + [3000.0] * 5
        res = compute_driver_attributions(
            self.closes, 2.0, volumes=volumes)
        self.assertIsNotNone(res["features"]["volume"]["value"])
        self.assertGreater(res["features"]["volume"]["score"], 0)


if __name__ == "__main__":
    unittest.main()
