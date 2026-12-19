import unittest

from security import RateLimiter, verify_csrf


class SecurityHardeningTests(unittest.TestCase):
    def test_rate_limiter_and_csrf(self):
        rl = RateLimiter(limit=2, window_s=60)
        self.assertTrue(rl.allow("ip1", now=0))
        self.assertTrue(rl.allow("ip1", now=1))
        self.assertFalse(rl.allow("ip1", now=2))  # 429
        self.assertTrue(rl.allow("ip1", now=61))

        self.assertTrue(verify_csrf("tok123", "tok123"))
        self.assertFalse(verify_csrf("tok123", "bad"))  # 403


if __name__ == "__main__":
    unittest.main()
