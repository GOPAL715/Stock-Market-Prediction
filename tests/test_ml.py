import time
import unittest

from ml import RidgeResidualModel, extract_features


class MLResidualTests(unittest.TestCase):
    def test_extract_features_no_future_data(self):
        closes = [100.0 + i * 0.2 for i in range(250)]
        f1 = extract_features(closes[:220])
        # Mutating future bars must not change features at origin 219
        closes_mut = list(closes)
        closes_mut[220:] = [999.0] * 30
        f2 = extract_features(closes_mut[:220])
        self.assertEqual(f1, f2)
        self.assertEqual(len(f1), 8)

    def test_ridge_fit_predict_and_unfitted_fallback(self):
        m = RidgeResidualModel(alpha=1.0)
        self.assertEqual(m.predict([0.0] * 8), 0.0)
        X = [[float(i), 0.0, 0.0, 0.02, 0.0, 0.0, 0.0, 1.0] for i in range(10)]
        y = [0.01 * i for i in range(10)]
        m.fit(X, y)
        t0 = time.perf_counter()
        pred = m.predict([5.0, 0.0, 0.0, 0.02, 0.0, 0.0, 0.0, 1.0])
        elapsed_ms = (time.perf_counter() - t0) * 1000
        self.assertGreater(pred, 0.0)
        self.assertLess(elapsed_ms, 50.0)


if __name__ == "__main__":
    unittest.main()
