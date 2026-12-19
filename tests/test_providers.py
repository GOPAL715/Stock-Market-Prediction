import unittest

from providers import SimulatedProvider, StaticFixtureProvider


class ProviderPluginTests(unittest.TestCase):
    def test_two_reference_plugins_pass_contract(self):
        for p in (SimulatedProvider(), StaticFixtureProvider({"AAPL": 195.0})):
            q = p.fetch_quote("AAPL")
            self.assertEqual(q["symbol"], "AAPL")
            self.assertIsInstance(q["price"], float)
            hist = p.fetch_history("AAPL", days=5)
            self.assertGreaterEqual(len(hist), 1)


if __name__ == "__main__":
    unittest.main()
