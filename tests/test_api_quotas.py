import unittest

from api_quotas import QuotaTracker, generate_public_key


class ApiQuotasTests(unittest.TestCase):
    def test_boundary_quota_and_key_rotation(self):
        qt = QuotaTracker(daily_limit=2)
        k1 = generate_public_key()
        k2 = generate_public_key()
        self.assertNotEqual(k1, k2)
        self.assertTrue(qt.consume(k1, "2026-12-19"))
        self.assertTrue(qt.consume(k1, "2026-12-19"))
        self.assertFalse(qt.consume(k1, "2026-12-19"))  # boundary exceeded
        self.assertEqual(qt.remaining(k1, "2026-12-19"), 0)
        self.assertTrue(qt.consume(k2, "2026-12-19"))


if __name__ == "__main__":
    unittest.main()
