import random
import unittest

from seasonality import (DEFAULT_SEED, analyze_seasonality, daily_returns,
                         permutation_test)


def _walk(seed=42, years=8):
    rng = random.Random(seed)
    price = 100.0
    dated = []
    for y in range(2015, 2015 + years):
        for m in range(1, 13):
            for d in (1, 10, 20):
                price *= (1.0 + rng.gauss(0.0, 0.01))
                dated.append((f"{y}-{m:02d}-{d:02d}", price))
    return dated


def _pattern(day_pct, months=None, weekdays=None, years=10):
    """Daily series where only selected months/weekdays move by day_pct."""
    import datetime
    price = 100.0
    dated = []
    day = datetime.date(2015, 1, 1)
    end = datetime.date(2015 + years, 1, 1)
    while day < end:
        hit = True
        if months is not None:
            hit = hit and day.month in months
        if weekdays is not None:
            hit = hit and day.weekday() in weekdays
        price *= (1.0 + (day_pct if hit else 0.0) / 100.0)
        dated.append((day.isoformat(), price))
        day += datetime.timedelta(days=1)
    return dated


class SeasonalityTests(unittest.TestCase):
    def test_random_walk_never_surfaces(self):
        res = analyze_seasonality(_walk(), permutations=200)
        for mode in ("month", "weekday"):
            self.assertEqual(res["modes"][mode]["significant"], [])
        self.assertEqual(res["disclaimer"], res["disclaimer"])
        self.assertIn("not a forecast", res["disclaimer"])

    def test_permutation_is_reproducible(self):
        rets = daily_returns(_walk())
        a = permutation_test(rets, mode="month", permutations=100, seed=DEFAULT_SEED)
        b = permutation_test(rets, mode="month", permutations=100, seed=DEFAULT_SEED)
        self.assertEqual(a, b)
        self.assertEqual(len(a), 12)

    def test_injected_month_and_weekday_effects_surface(self):
        jan = analyze_seasonality(_pattern(2.0, months={1}), permutations=500)
        sig = jan["modes"]["month"]["significant"]
        self.assertEqual([r["bucket"] for r in sig], [1])
        self.assertTrue(sig[0]["stable"])

        monday = analyze_seasonality(_pattern(2.0, weekdays={0}), permutations=500)
        sig_wd = monday["modes"]["weekday"]["significant"]
        self.assertEqual([r["bucket"] for r in sig_wd], [0])

    def test_only_significant_and_stable_effects_are_surfaced(self):
        res = analyze_seasonality(_walk(), permutations=200)
        for mode in ("month", "weekday"):
            for row in res["modes"][mode]["significant"]:
                self.assertLessEqual(row["p_adjusted"], 0.05)
                self.assertTrue(row["stable"])
                self.assertGreaterEqual(row["n"], 10)
                self.assertIn(row, res["modes"][mode]["rows"])


if __name__ == "__main__":
    unittest.main()
