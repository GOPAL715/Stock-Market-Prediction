"""Background job helpers for automated NIFTY expiry evaluation (#205)."""

import sqlite3
from collections.abc import Callable
from datetime import datetime

from backend.nifty_evaluation import evaluate_prediction_outcome
from backend.nifty_workflow import IST


def evaluate_due_predictions(
    db_path: str,
    price_fetcher: Callable[[str, str], float | None],
    *,
    now_ist: datetime | None = None,
) -> dict:
    """Evaluate all pending NIFTY snapshots whose eval_ts <= now_ist."""
    ref_now = (now_ist or datetime.now(IST)).astimezone(IST)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        due = conn.execute(
            """
            SELECT s.id, s.instrument, s.eval_ts
            FROM nifty_prediction_snapshots s
            LEFT JOIN nifty_prediction_outcomes o ON o.snapshot_id = s.id
            WHERE o.snapshot_id IS NULL
              AND s.classification != 'NO_SIGNAL'
            """
        ).fetchall()
    finally:
        conn.close()

    evaluated = 0
    unevaluable = 0
    for row in due:
        eval_dt = datetime.fromisoformat(row["eval_ts"])
        if eval_dt > ref_now:
            continue
        actual_price = price_fetcher(row["instrument"], row["eval_ts"])
        out = evaluate_prediction_outcome(
            db_path,
            snapshot_id=row["id"],
            eval_ts=row["eval_ts"],
            actual_price=actual_price,
        )
        if out["outcome_status"] == "UNEVALUABLE":
            unevaluable += 1
        else:
            evaluated += 1

    return {"evaluated": evaluated, "unevaluable": unevaluable}

