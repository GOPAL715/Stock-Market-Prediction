import unittest

from nifty_sharing import create_safe_share_payload


class TestNiftySharing(unittest.TestCase):
    def test_strips_sensitive_fields_and_sets_read_only(self):
        raw = {
            "symbol": "NIFTY",
            "timeframe": "30m",
            "indicators": ["EMA20", "RSI14"],
            "access_token": "secret-token",
            "api_key": "my-key",
            "holdings": [{"symbol": "RELIANCE", "qty": 10}],
        }
        safe = create_safe_share_payload(raw)
        self.assertTrue(safe["read_only"])
        self.assertEqual(safe["symbol"], "NIFTY")
        self.assertNotIn("access_token", safe)
        self.assertNotIn("api_key", safe)
        self.assertNotIn("holdings", safe)


if __name__ == "__main__":
    unittest.main()
