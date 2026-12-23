import unittest
from pathlib import Path

from scripts.ab_common import (
    brier_score,
    calibration_curve,
    cost_adjusted_return,
    evaluation_contract,
)


class ABMetricsTests(unittest.TestCase):
    def test_all_experiments_use_shared_contract(self):
        root = Path(__file__).resolve().parent.parent
        scripts = sorted((root / "scripts").glob("ab_*.py"))
        scripts = [script for script in scripts if script.name != "ab_common.py"]
        self.assertGreater(len(scripts), 1)
        for script in scripts:
            source = script.read_text(encoding="utf-8")
            self.assertIn("from ab_common import evaluation_contract", source)
            self.assertIn("AB_EVALUATION = evaluation_contract()", source)

    def test_shared_contract_metrics(self):
        self.assertEqual(
            evaluation_contract()["baselines"], ("random_walk", "momentum"))
        self.assertAlmostEqual(brier_score([0.8, 0.2], [True, False]), 0.04)
        self.assertEqual(len(calibration_curve([0.1, 0.9], [False, True])), 2)
        self.assertAlmostEqual(
            cost_adjusted_return(2.0, 0.1, 0.05, 2), 1.7)


if __name__ == "__main__":
    unittest.main()
