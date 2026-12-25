import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from db import Store
from nifty_feed import NIFTY_SPOT_INSTRUMENT
from nifty_logic import NiftySignals
from nifty_workflow import IST, NiftyWorkflowError, generate_and_save_prediction


class TestNiftyWorkflow(unittest.TestCase):
    def _bullish_signals(self):
        return NiftySignals(
            spot_price=25850.0,
            ema_fast=25830.0,
            ema_slow=25790.0,
            rsi=62.0,
            atr_pct=0.6,
            higher_highs_lows=True,
            pcr_change=0.08,
            oi_bullish_score=2,
            structure_score=2,
        )

    def test_idempotency_prevents_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "test.db")
            Store(db_path)
            origin = datetime(2026, 12, 25, 10, 0, tzinfo=IST)
            first = generate_and_save_prediction(
                db_path,
                idempotency_key="req-1000-30m",
                instrument=NIFTY_SPOT_INSTRUMENT,
                origin_ist=origin,
                horizon="30m",
                signals=self._bullish_signals(),
            )
            second = generate_and_save_prediction(
                db_path,
                idempotency_key="req-1000-30m",
                instrument=NIFTY_SPOT_INSTRUMENT,
                origin_ist=origin,
                horizon="30m",
                signals=self._bullish_signals(),
            )
            self.assertEqual(first["id"], second["id"])
            self.assertEqual(first["classification"], "BULLISH")

            conn = sqlite3.connect(db_path)
            try:
                count = conn.execute(
                    "SELECT COUNT(*) FROM nifty_prediction_snapshots"
                ).fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(count, 1)

    def test_blocks_60m_near_market_close(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "test.db")
            Store(db_path)
            origin = datetime(2026, 12, 25, 14, 45, tzinfo=IST)
            with self.assertRaises(NiftyWorkflowError):
                generate_and_save_prediction(
                    db_path,
                    idempotency_key="req-1445-60m",
                    instrument=NIFTY_SPOT_INSTRUMENT,
                    origin_ist=origin,
                    horizon="60m",
                    signals=self._bullish_signals(),
                )

    def test_saves_no_signal_event(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "test.db")
            Store(db_path)
            origin = datetime(2026, 12, 25, 10, 0, tzinfo=IST)
            bad_signals = NiftySignals(
                spot_price=25850.0,
                ema_fast=25830.0,
                ema_slow=25790.0,
                rsi=62.0,
                atr_pct=0.6,
                data_valid=False,
            )
            snap = generate_and_save_prediction(
                db_path,
                idempotency_key="req-1000-nosig",
                instrument=NIFTY_SPOT_INSTRUMENT,
                origin_ist=origin,
                horizon="15m",
                signals=bad_signals,
            )
            self.assertEqual(snap["classification"], "NO_SIGNAL")
            self.assertIsNone(snap["expected_low"])


if __name__ == "__main__":
    unittest.main()
