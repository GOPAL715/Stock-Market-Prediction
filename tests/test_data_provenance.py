import os
import tempfile
import unittest
from datetime import UTC, datetime, timedelta

from app import create_app
from data_provenance import freshness_state, provenance, validate_ohlcv
from market import MarketEngine


class DataProvenanceTests(unittest.TestCase):
    def test_malformed_provider_is_not_presented_as_real(self):
        bad = {"AAPL": [{"date": "2026-12-25", "open": 100,
                         "high": 90, "low": 99, "close": 105, "volume": 1}]}
        market = MarketEngine(mode="auto", fetcher=lambda *_args, **_kwargs: bad)
        self.assertFalse(market.get("AAPL")["real"])
        self.assertEqual(market.get("AAPL")["data_source"], "Simulated")

    def test_quote_and_history_expose_provenance_without_breaking_series(self):
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(db_path=os.path.join(directory, "test.db"), start_live=False,
                             market_mode="simulated", auth_required=False)
            client = app.test_client()
            quote = client.get("/api/stocks/AAPL").get_json()
            self.assertEqual(quote["provenance"]["freshness_state"], "simulated")
            history = client.get("/api/stocks/AAPL/history?range=1M").get_json()
            self.assertTrue(history["series"])
            self.assertEqual(history["provenance"]["freshness_state"], "simulated")
            options = client.get("/api/stocks/AAPL/options").get_json()
            self.assertEqual(options["provenance"]["freshness_state"], "unavailable")

    def test_states_are_explicit(self):
        now = datetime.now(UTC)
        self.assertEqual(freshness_state("Simulated", now.isoformat())[0], "simulated")
        self.assertEqual(freshness_state("Yahoo Finance (delayed)", now.isoformat())[0], "delayed")
        old = (now - timedelta(days=2)).isoformat()
        self.assertEqual(freshness_state("Yahoo Finance (delayed)", old,
                                         stale_after_seconds=60)[0], "stale")
        self.assertEqual(freshness_state(None, None)[0], "unavailable")

    def test_provenance_contract(self):
        item = provenance("NSE bhavcopy EOD", "2026-12-25T10:00:00+00:00",
                          received_at="2026-12-25T10:00:05+00:00")
        self.assertEqual(item["freshness_state"], "eod")
        self.assertIn("source_timestamp", item)
        self.assertIn("received_at", item)
        self.assertIn("age_seconds", item)

    def test_ohlcv_validation_catches_bad_bars(self):
        good = [{"date": "2026-12-25", "open": 100, "high": 110,
                 "low": 99, "close": 105, "volume": 10}]
        self.assertEqual(validate_ohlcv(good), (True, []))
        bad = [{"date": "2026-12-25", "open": 100, "high": 90,
                "low": 99, "close": 105, "volume": -1}]
        valid, errors = validate_ohlcv(bad)
        self.assertFalse(valid)
        self.assertGreaterEqual(len(errors), 2)

