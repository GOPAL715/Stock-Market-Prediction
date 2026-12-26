import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from db import Store
from nifty_evaluation import get_accuracy_ledger
from nifty_feed import NIFTY_SPOT_INSTRUMENT
from nifty_jobs import evaluate_due_predictions
from nifty_logic import NiftySignals
from nifty_workflow import IST, generate_and_save_prediction


class TestNiftyJobs(unittest.TestCase):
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

    def test_evaluates_due_and_skips_future(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "test.db")
            Store(db_path)
            t1 = datetime(2026, 12, 26, 10, 0, tzinfo=IST)
            t2 = datetime(2026, 12, 26, 11, 0, tzinfo=IST)
            generate_and_save_prediction(
                db_path,
                idempotency_key="due-1",
                instrument=NIFTY_SPOT_INSTRUMENT,
                origin_ist=t1,
                horizon="30m",
                signals=self._bullish_signals(),
            )
            generate_and_save_prediction(
                db_path,
                idempotency_key="future-1",
                instrument=NIFTY_SPOT_INSTRUMENT,
                origin_ist=t2,
                horizon="30m",
                signals=self._bullish_signals(),
            )

            now = datetime(2026, 12, 26, 10, 35, tzinfo=IST)
            res = evaluate_due_predictions(
                db_path,
                lambda _inst, _ts: 25900.0,
                now_ist=now,
            )
            self.assertEqual(res, {"evaluated": 1, "unevaluable": 0})
            ledger = get_accuracy_ledger(db_path)
            self.assertEqual(ledger["correct_directional"], 1)
            self.assertEqual(ledger["pending"], 1)


if __name__ == "__main__":
    unittest.main()
