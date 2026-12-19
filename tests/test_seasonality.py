import random
import unittest

from tracking import monthly_seasonality


class SeasonalityTests(unittest.TestCase):
    def test_random_walk_never_surfaces(self):
        rng = random.Random(42)
        price = 100.0
        dated = []
        for y in range(2015, 2025):
            for m in range(1, 13):
                for d in (1, 10, 20):
                    price *= (1.0 + rng.gauss(0.0, 0.01))
                    dated.append((f"{y}-{m:02d}-{d:02d}", price))
        res = monthly_seasonality(dated)
        self.assertEqual(res["significant_months"], [])


if __name__ == "__main__":
    unittest.main()
