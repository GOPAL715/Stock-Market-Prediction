import tempfile
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from app import create_app, market_status
from market import MarketEngine


class TestMarketStatus(unittest.TestCase):
    def test_saturday_weekend(self):
        # Sat 2026-12-12 15:00 UTC
        st = market_status(datetime(2026, 12, 12, 15, 0, tzinfo=ZoneInfo("UTC")))
        self.assertEqual(st["US"]["reason"], "weekend")
        self.assertEqual(st["IN"]["reason"], "weekend")
        self.assertFalse(st["US"]["open"])

    def test_monday_morning_us_open(self):
        # Mon 2027-01-04 15:00 UTC = 10:00 ET (open), 20:30 IST (after hours)
        st = market_status(datetime(2027, 1, 4, 15, 0, tzinfo=ZoneInfo("UTC")))
        self.assertTrue(st["US"]["open"])
        self.assertEqual(st["IN"]["reason"], "after-hours")

    def test_new_year_holiday(self):
        # Fri 2027-01-01 15:00 UTC: US holiday.
        st = market_status(datetime(2027, 1, 1, 15, 0, tzinfo=ZoneInfo("UTC")))
        self.assertEqual(st["US"]["reason"], "holiday")

    def test_endpoint_shape(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        c = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                       auth_required=False).test_client()
        d = c.get("/api/market-status").get_json()
        self.assertEqual(set(d["markets"]), {"US", "IN"})


if __name__ == "__main__":
    unittest.main()
