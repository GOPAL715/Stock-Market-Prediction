"""Offline real-time feed reconnect/backoff and stale-detection tests."""

import tempfile
import time
import unittest

from app import create_app
from feed import FeedManager, RealtimeFeed, backoff_delay, feed_stale
from market import MarketEngine


def _temp_path():
    f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    f.close()
    return f.name


class FeedHelpersTests(unittest.TestCase):
    def test_backoff_is_exponential_and_capped(self):
        self.assertEqual(backoff_delay(1, 1.0, 8.0, 0.0), 1.0)
        self.assertEqual(backoff_delay(2, 1.0, 8.0, 0.0), 2.0)
        self.assertEqual(backoff_delay(3, 1.0, 8.0, 0.0), 4.0)
        self.assertEqual(backoff_delay(10, 1.0, 8.0, 0.0), 8.0)
        self.assertGreaterEqual(backoff_delay(1, 1.0, 8.0, 0.5), 1.0)

    def test_stale_detection(self):
        self.assertTrue(feed_stale(None, 30, now=1000))
        self.assertFalse(feed_stale(990, 30, now=1000))
        self.assertTrue(feed_stale(960, 30, now=1000))
        self.assertTrue(feed_stale("not-a-date", 30, now=1000))
        self.assertFalse(feed_stale("2026-01-01T00:00:00+00:00", 999999999, now=1000))


class RealtimeFeedTests(unittest.TestCase):
    def test_reconnect_backoff_and_quotes(self):
        opens = []

        def reader_factory(symbols):
            opens.append(time.monotonic())
            if len(opens) < 3:
                raise ConnectionError("provider down")

            def gen():
                yield {"symbol": "AAPL", "price": 195.0}
                yield {"symbol": "MSFT", "price": 420.0}
                time.sleep(0.05)

            return gen()

        quotes = []
        feed = RealtimeFeed("demo", ["AAPL", "MSFT"], reader_factory,
                            on_quote=quotes.append, base_backoff_s=0.02,
                            max_backoff_s=0.04, jitter=0.0,
                            max_attempts=5).start()
        try:
            deadline = time.monotonic() + 3
            while len(quotes) < 2 and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(len(quotes), 2)
            st = feed.status()
            self.assertTrue(st["connected"])
            self.assertEqual(st["attempts"], 3)
            self.assertEqual(st["messages_received"], 2)
            self.assertEqual(st["quotes"]["AAPL"]["price"], 195.0)
            self.assertFalse(st["stale"])
            self.assertEqual(len(opens), 3)
        finally:
            feed.stop()
        self.assertFalse(feed.status()["running"])

    def test_stale_after_silence_and_manual_reconnect(self):
        now = [1000.0]
        yield_now = []

        def reader_factory(_symbols):
            def gen():
                yield_now.append(1)
                yield {"symbol": "AAPL", "price": 1}
                while True:
                    time.sleep(0.02)
                    yield {"type": "heartbeat"}
            return gen()

        feed = RealtimeFeed("quiet", ["AAPL"], reader_factory,
                            stale_after_s=10.0, clock=lambda: now[0])
        feed.start()
        try:
            deadline = time.monotonic() + 2
            while not yield_now and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertFalse(feed.status()["stale"])
            now[0] += 20
            self.assertTrue(feed.status()["stale"])
            feed.reconnect()
            deadline = time.monotonic() + 2
            while len(yield_now) < 2 and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertGreaterEqual(len(yield_now), 2)
        finally:
            feed.stop()


class FeedApiTests(unittest.TestCase):
    def test_status_and_reconnect_routes(self):
        calls = []

        def reader_factory(_symbols):
            calls.append(1)
            return iter([{"symbol": "AAPL", "price": 100}])

        feed = RealtimeFeed("demo", ["AAPL"], reader_factory)
        app = create_app(db_path=_temp_path(), market=MarketEngine(mode="simulated"),
                         start_live=False, auth_required=False,
                         feed_manager=FeedManager().add(feed))
        c = app.test_client()
        st = c.get("/api/feed/status").get_json()
        self.assertIn("demo", st["feeds"])
        self.assertTrue(st["feeds"]["demo"]["stale"])
        res = c.post("/api/feed/reconnect", json={"provider": "demo"})
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.get_json()["reconnecting"])
        self.assertEqual(c.post("/api/feed/reconnect",
                                json={"provider": "missing"}).status_code, 404)
        app.config["FEED_MANAGER"].stop_all()


if __name__ == "__main__":
    unittest.main()
