import unittest

from market import MarketEngine
from tracking import market_breadth


class MarketBreadthTests(unittest.TestCase):
    def test_breadth_fixture(self):
        market = MarketEngine(mode="simulated")
        res = market_breadth(market, symbols=["AAPL", "MSFT", "GOOG"])
        self.assertEqual(res["total"], 3)
        self.assertEqual(res["advancers"] + res["decliners"] + res["unchanged"], 3)


if __name__ == "__main__":
    unittest.main()
