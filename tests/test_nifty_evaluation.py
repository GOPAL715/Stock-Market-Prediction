import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from db import Store
from nifty_evaluation import (
    evaluate_prediction_outcome,
    get_accuracy_ledger,
    get_daily_digest,
    get_failures_by_tag,
    log_monitoring_event,
    tag_prediction_failure,
)
from nifty_feed import NIFTY_SPOT_INSTRUMENT
from nifty_logic import NiftySignals
from nifty_workflow import IST, generate_and_save_prediction


class TestNiftyEvaluation(unittest.TestCase):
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

    def test_invalidation_and_mfe_mae_example(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "test.db")
            Store(db_path)
            origin = datetime(2026, 12, 25, 10, 0, tzinfo=IST)
            snap = generate_and_save_prediction(
                db_path,
                idempotency_key="nifty-001",
                instrument=NIFTY_SPOT_INSTRUMENT,
                origin_ist=origin,
                horizon="60m",
                signals=self._bullish_signals(),
            )
            ev_id = log_monitoring_event(
                db_path,
                snapshot_id=snap["id"],
                event_ts="2026-12-25T10:40:00+05:30",
                event_type="INVALIDATED",
                observed_price=25805.0,
                details="broke below invalidation level",
            )
            self.assertGreater(ev_id, 0)

            out = evaluate_prediction_outcome(
                db_path,
                snapshot_id=snap["id"],
                eval_ts="2026-12-25T11:00:00+05:30",
                actual_price=25820.0,
                observed_prices=[25850.0, 25905.0, 25805.0, 25820.0],
            )
            self.assertEqual(out["outcome_status"], "INCORRECT_DIRECTIONAL")
            self.assertEqual(out["mfe_pts"], 55.0)
            self.assertEqual(out["mae_pts"], -45.0)
            tag_prediction_failure(db_path, snap["id"], "REGIME_FLIP")
            tagged = get_failures_by_tag(db_path, "REGIME_FLIP")
            self.assertEqual(len(tagged), 1)

    def test_unevaluable_and_ledger_reconciliation(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "test.db")
            Store(db_path)
            origin = datetime(2026, 12, 25, 10, 0, tzinfo=IST)
            s1 = generate_and_save_prediction(
                db_path,
                idempotency_key="k1",
                instrument=NIFTY_SPOT_INSTRUMENT,
                origin_ist=origin,
                horizon="30m",
                signals=self._bullish_signals(),
            )
            s2 = generate_and_save_prediction(
                db_path,
                idempotency_key="k2",
                instrument=NIFTY_SPOT_INSTRUMENT,
                origin_ist=origin,
                horizon="30m",
                signals=self._bullish_signals(),
            )
            evaluate_prediction_outcome(
                db_path,
                snapshot_id=s1["id"],
                eval_ts="2026-12-25T10:30:00+05:30",
                actual_price=25900.0,
                observed_prices=[25850.0, 25900.0],
            )
            evaluate_prediction_outcome(
                db_path,
                snapshot_id=s2["id"],
                eval_ts="2026-12-25T10:30:00+05:30",
                actual_price=None,
            )
            ledger = get_accuracy_ledger(db_path)
            self.assertEqual(ledger["total_requests"], 2)
            self.assertEqual(ledger["correct_directional"], 1)
            self.assertEqual(ledger["unevaluable"], 1)
            self.assertEqual(
                ledger["evaluated_directional"]
                + ledger["evaluated_sideways"]
                + ledger["pending"]
                + ledger["no_signal"]
                + ledger["unevaluable"],
                ledger["total_requests"],
            )
            digest = get_daily_digest(db_path, "2026-12-25")
            self.assertEqual(digest["total_requests"], 2)
            self.assertEqual(digest["correct_directional"], 1)


if __name__ == "__main__":
    unittest.main()
