import unittest
from datetime import UTC, datetime

from nifty_stream_guard import evaluate_stream_health


class TestNiftyStreamGuard(unittest.TestCase):
    def test_live_feed_allows_prediction(self):
        now = datetime(2026, 12, 26, 5, 0, 10, tzinfo=UTC)
        res = evaluate_stream_health("2026-12-26T05:00:05Z", now=now)
        self.assertEqual(res["status"], "LIVE")
        self.assertTrue(res["allow_prediction"])

    def test_stale_feed_blocks_prediction(self):
        now = datetime(2026, 12, 26, 5, 0, 30, tzinfo=UTC)
        res = evaluate_stream_health("2026-12-26T05:00:00Z", max_stale_seconds=15.0, now=now)
        self.assertEqual(res["status"], "STALE")
        self.assertFalse(res["allow_prediction"])

    def test_disconnected_feed_blocks_prediction(self):
        res = evaluate_stream_health(None)
        self.assertEqual(res["status"], "DISCONNECTED")
        self.assertFalse(res["allow_prediction"])


if __name__ == "__main__":
    unittest.main()
