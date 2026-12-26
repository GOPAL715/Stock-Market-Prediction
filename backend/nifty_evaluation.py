"""NIFTY 50 live monitoring events, outcome evaluation (MFE/MAE), and accuracy ledger."""

import sqlite3
from collections.abc import Iterable


def log_monitoring_event(
    db_path: str,
    *,
    snapshot_id: int,
    event_ts: str,
    event_type: str,
    observed_price: float,
    details: str = "",
) -> int:
    """Record a monitoring/invalidation event without mutating the original snapshot."""
    conn = sqlite3.connect(db_path)
    try:
        cur = conn.execute(
            """
            INSERT INTO nifty_prediction_events (
                snapshot_id, event_ts, event_type, observed_price, details
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (snapshot_id, event_ts, event_type, float(observed_price), details),
        )
        conn.commit()
        lastrowid = cur.lastrowid
        if lastrowid is None:
            raise RuntimeError("Failed to insert nifty_prediction_events row")
        return int(lastrowid)
    finally:
        conn.close()


def evaluate_prediction_outcome(
    db_path: str,
    *,
    snapshot_id: int,
    eval_ts: str,
    actual_price: float | None,
    observed_prices: Iterable[float] = (),
) -> dict:
    """Evaluate a prediction snapshot at expiry and store its outcome.

    Never mutates nifty_prediction_snapshots.
    """
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        snap = conn.execute(
            "SELECT * FROM nifty_prediction_snapshots WHERE id = ?",
            (snapshot_id,),
        ).fetchone()
        if snap is None:
            raise ValueError(f"snapshot {snapshot_id} not found")

        classification = snap["classification"]
        origin_price = float(snap["origin_price"])
        exp_low = snap["expected_low"]
        exp_high = snap["expected_high"]

        if classification == "NO_SIGNAL":
            status = "NO_SIGNAL"
            range_hit = 0
            mfe = None
            mae = None
        elif actual_price is None:
            status = "UNEVALUABLE"
            range_hit = 0
            mfe = None
            mae = None
        else:
            actual = float(actual_price)
            prices = [float(p) for p in observed_prices] or [actual]
            max_p = max(prices)
            min_p = min(prices)

            if classification == "BULLISH":
                status = "CORRECT_DIRECTIONAL" if actual > origin_price else "INCORRECT_DIRECTIONAL"
                mfe = round(max(0.0, max_p - origin_price), 2)
                mae = round(min(0.0, min_p - origin_price), 2)
            elif classification == "BEARISH":
                status = "CORRECT_DIRECTIONAL" if actual < origin_price else "INCORRECT_DIRECTIONAL"
                mfe = round(max(0.0, origin_price - min_p), 2)
                mae = round(min(0.0, origin_price - max_p), 2)
            else:  # SIDEWAYS
                in_band = (
                    exp_low is not None
                    and exp_high is not None
                    and float(exp_low) <= actual <= float(exp_high)
                )
                status = "CORRECT_SIDEWAYS" if in_band else "INCORRECT_SIDEWAYS"
                mfe = round(max(abs(max_p - origin_price), abs(min_p - origin_price)), 2)
                mae = round(-mfe, 2)

            range_hit = (
                1
                if (exp_low is not None and exp_high is not None and float(exp_low) <= actual <= float(exp_high))
                else 0
            )

        conn.execute(
            """
            INSERT OR REPLACE INTO nifty_prediction_outcomes (
                snapshot_id, eval_ts, actual_price, outcome_status, range_hit, mfe_pts, mae_pts
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (snapshot_id, eval_ts, actual_price, status, range_hit, mfe, mae),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM nifty_prediction_outcomes WHERE snapshot_id = ?",
            (snapshot_id,),
        ).fetchone()
        return dict(row)
    finally:
        conn.close()


def get_accuracy_ledger(db_path: str) -> dict:
    """Return reconciled accuracy counts across all prediction snapshots."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """
            SELECT s.classification, o.outcome_status
            FROM nifty_prediction_snapshots s
            LEFT JOIN nifty_prediction_outcomes o ON o.snapshot_id = s.id
            """
        ).fetchall()
    finally:
        conn.close()

    total = len(rows)
    correct_dir = 0
    incorrect_dir = 0
    correct_side = 0
    incorrect_side = 0
    no_signal = 0
    unevaluable = 0
    pending = 0

    for r in rows:
        status = r["outcome_status"]
        if status is None:
            if r["classification"] == "NO_SIGNAL":
                no_signal += 1
            else:
                pending += 1
        elif status == "CORRECT_DIRECTIONAL":
            correct_dir += 1
        elif status == "INCORRECT_DIRECTIONAL":
            incorrect_dir += 1
        elif status == "CORRECT_SIDEWAYS":
            correct_side += 1
        elif status == "INCORRECT_SIDEWAYS":
            incorrect_side += 1
        elif status == "NO_SIGNAL":
            no_signal += 1
        elif status == "UNEVALUABLE":
            unevaluable += 1

    evaluated_dir = correct_dir + incorrect_dir
    evaluated_side = correct_side + incorrect_side
    dir_accuracy = round((correct_dir / evaluated_dir) * 100.0, 2) if evaluated_dir else 0.0

    return {
        "total_requests": total,
        "evaluated_directional": evaluated_dir,
        "correct_directional": correct_dir,
        "incorrect_directional": incorrect_dir,
        "evaluated_sideways": evaluated_side,
        "correct_sideways": correct_side,
        "incorrect_sideways": incorrect_side,
        "pending": pending,
        "no_signal": no_signal,
        "unevaluable": unevaluable,
        "directional_accuracy_pct": dir_accuracy,
    }


def get_daily_digest(db_path: str, ist_date: str) -> dict:
    """Return reconciled post-market digest for a given IST date (YYYY-MM-DD)."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """
            SELECT s.classification, o.outcome_status, o.mfe_pts, o.mae_pts
            FROM nifty_prediction_snapshots s
            LEFT JOIN nifty_prediction_outcomes o ON o.snapshot_id = s.id
            WHERE s.origin_ts LIKE ?
            """,
            (f"{ist_date}%",),
        ).fetchall()
    finally:
        conn.close()

    total = len(rows)
    correct_dir = sum(1 for r in rows if r["outcome_status"] == "CORRECT_DIRECTIONAL")
    incorrect_dir = sum(1 for r in rows if r["outcome_status"] == "INCORRECT_DIRECTIONAL")
    mfes = [r["mfe_pts"] for r in rows if r["mfe_pts"] is not None]
    maes = [r["mae_pts"] for r in rows if r["mae_pts"] is not None]

    return {
        "ist_date": ist_date,
        "total_requests": total,
        "correct_directional": correct_dir,
        "incorrect_directional": incorrect_dir,
        "avg_mfe_pts": round(sum(mfes) / len(mfes), 2) if mfes else 0.0,
        "avg_mae_pts": round(sum(maes) / len(maes), 2) if maes else 0.0,
    }


VALID_FAILURE_TAGS = frozenset(
    {"REGIME_FLIP", "RESISTANCE_REJECTION", "HIGH_VOLATILITY_WHIPSAW", "NEWS_SPIKE"}
)


def tag_prediction_failure(db_path: str, snapshot_id: int, failure_tag: str) -> None:
    """Tag an evaluated prediction outcome with a failure mode."""
    if failure_tag not in VALID_FAILURE_TAGS:
        raise ValueError(f"invalid failure_tag {failure_tag!r}")
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "UPDATE nifty_prediction_outcomes SET failure_tag = ? WHERE snapshot_id = ?",
            (failure_tag, snapshot_id),
        )
        conn.commit()
    finally:
        conn.close()


def get_failures_by_tag(db_path: str, failure_tag: str) -> list[dict]:
    """Return evaluated outcomes matching a failure_tag."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT * FROM nifty_prediction_outcomes WHERE failure_tag = ?",
            (failure_tag,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()

