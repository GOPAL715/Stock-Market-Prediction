import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from db import Store
from nifty_feed import NIFTY_SPOT_INSTRUMENT, NiftyFeedError, validate_nifty_observation


class TestNiftyFeed(unittest.TestCase):
    def test_valid_observation_passes(self):
        now = datetime(2026, 12, 25, 4, 30, 10, tzinfo=timezone.utc)
        obs = validate_nifty_observation(
            instrument=NIFTY_SPOT_INSTRUMENT,
            price=25850.25,
            source_ts="2026-12-25T04:30:02Z",
            receive_ts="2026-12-25T04:30:03Z",
            source="upstox",
            now=now,
        )
        self.assertEqual(obs["instrument"], NIFTY_SPOT_INSTRUMENT)
        self.assertEqual(obs["price"], 25850.25)
        self.assertEqual(obs["is_simulated"], 0)

    def test_rejects_wrong_instrument(self):
        now = datetime(2026, 12, 25, 4, 30, 10, tzinfo=timezone.utc)
        with self.assertRaises(NiftyFeedError):
            validate_nifty_observation(
                instrument="NSE_EQ|RELIANCE",
                price=2500.0,
                source_ts="2026-12-25T04:30:05Z",
                receive_ts="2026-12-25T04:30:06Z",
                source="upstox",
                now=now,
            )

    def test_rejects_simulated_data(self):
        now = datetime(2026, 12, 25, 4, 30, 10, tzinfo=timezone.utc)
        with self.assertRaises(NiftyFeedError):
            validate_nifty_observation(
                instrument=NIFTY_SPOT_INSTRUMENT,
                price=25850.0,
                source_ts="2026-12-25T04:30:05Z",
                receive_ts="2026-12-25T04:30:06Z",
                source="simulated",
                is_simulated=True,
                now=now,
            )

    def test_rejects_stale_observation(self):
        now = datetime(2026, 12, 25, 4, 30, 30, tzinfo=timezone.utc)
        with self.assertRaises(NiftyFeedError):
            validate_nifty_observation(
                instrument=NIFTY_SPOT_INSTRUMENT,
                price=25850.0,
                source_ts="2026-12-25T04:30:00Z",
                receive_ts="2026-12-25T04:30:01Z",
                source="upstox",
                max_stale_seconds=15,
                now=now,
            )

    def test_db_creates_nifty_tables_idempotently(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "test.db"
            Store(str(db_path))
            Store(str(db_path))  # second init must be idempotent
            conn = sqlite3.connect(db_path)
            try:
                tables = {
                    row[0]
                    for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
            finally:
                conn.close()
            self.assertIn("nifty_market_observations", tables)
            self.assertIn("nifty_intraday_candles", tables)
            self.assertIn("nifty_options_observations", tables)


if __name__ == "__main__":
    unittest.main()
