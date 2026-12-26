"""NIFTY 50 intraday prediction workflow and immutable snapshot persistence."""

import sqlite3
from datetime import datetime, timedelta, timezone

from backend.nifty_logic import NiftySignals, score_nifty_intraday

IST = timezone(timedelta(hours=5, minutes=30))
HORIZON_MINUTES = {"15m": 15, "30m": 30, "60m": 60}
MODEL_VERSION = "nifty-intraday-v1.0-exp"


class NiftyWorkflowError(ValueError):
    """Raised when an intraday prediction request is invalid or outside market rules."""


def compute_eval_timestamp(origin_ist: datetime, horizon: str) -> datetime:
    """Compute evaluation timestamp in IST and enforce 15:30 market-close rule."""
    if origin_ist.tzinfo is None:
        origin_ist = origin_ist.replace(tzinfo=IST)
    else:
        origin_ist = origin_ist.astimezone(IST)

    market_close = origin_ist.replace(hour=15, minute=30, second=0, microsecond=0)
    if origin_ist >= market_close:
        raise NiftyWorkflowError("market is closed for same-session intraday predictions")

    if horizon == "close":
        return market_close

    if horizon not in HORIZON_MINUTES:
        raise NiftyWorkflowError(f"unsupported horizon {horizon!r}; expected 15m, 30m, 60m, or close")

    eval_dt = origin_ist + timedelta(minutes=HORIZON_MINUTES[horizon])
    if eval_dt > market_close:
        raise NiftyWorkflowError(
            f"horizon {horizon} would extend past 15:30 IST; use 'close' instead"
        )
    return eval_dt


def generate_and_save_prediction(
    db_path: str,
    *,
    idempotency_key: str,
    instrument: str,
    origin_ist: datetime,
    horizon: str,
    signals: NiftySignals,
) -> dict:
    """Generate an intraday prediction (or NO_SIGNAL) and save an immutable snapshot.

    Repeated calls with the same idempotency_key return the existing snapshot
    without creating duplicates.
    """
    if not idempotency_key or not idempotency_key.strip():
        raise NiftyWorkflowError("idempotency_key is required")

    eval_dt = compute_eval_timestamp(origin_ist, horizon)
    result = score_nifty_intraday(signals)

    band_pct = max(0.002, min(0.015, signals.atr_pct / 100.0))
    if result["classification"] == "NO_SIGNAL":
        exp_low = None
        exp_high = None
        invalidation = "NO_SIGNAL"
    elif result["classification"] == "BULLISH":
        exp_low = round(signals.spot_price, 2)
        exp_high = round(signals.spot_price * (1.0 + band_pct), 2)
        invalidation = f"confirmed break below {round(signals.spot_price * (1.0 - band_pct * 0.5), 2)}"
    elif result["classification"] == "BEARISH":
        exp_low = round(signals.spot_price * (1.0 - band_pct), 2)
        exp_high = round(signals.spot_price, 2)
        invalidation = f"confirmed break above {round(signals.spot_price * (1.0 + band_pct * 0.5), 2)}"
    else:  # SIDEWAYS
        exp_low = round(signals.spot_price * (1.0 - band_pct * 0.5), 2)
        exp_high = round(signals.spot_price * (1.0 + band_pct * 0.5), 2)
        invalidation = f"confirmed break outside {exp_low}-{exp_high}"

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        existing = conn.execute(
            "SELECT * FROM nifty_prediction_snapshots WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()
        if existing is not None:
            return dict(existing)

        conn.execute(
            """
            INSERT INTO nifty_prediction_snapshots (
                idempotency_key, instrument, origin_ts, eval_ts, horizon,
                origin_price, regime, score, classification, confidence,
                expected_low, expected_high, invalidation_rule, model_version
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                idempotency_key,
                instrument,
                origin_ist.astimezone(IST).isoformat(),
                eval_dt.isoformat(),
                horizon,
                float(signals.spot_price),
                result["regime"],
                int(result["score"]),
                result["classification"],
                result["confidence"],
                exp_low,
                exp_high,
                invalidation,
                MODEL_VERSION,
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM nifty_prediction_snapshots WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()
        return dict(row)
    finally:
        conn.close()

