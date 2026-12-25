"""NIFTY 50 intraday feed validation and timestamp freshness guards."""

from datetime import datetime, timezone

NIFTY_SPOT_INSTRUMENT = "NSE_INDEX|Nifty 50"
DEFAULT_MAX_STALE_SECONDS = 15.0


class NiftyFeedError(ValueError):
    """Raised when a NIFTY market observation fails validation or freshness checks."""


def _parse_iso_utc(ts_value: str, field_name: str) -> datetime:
    if not isinstance(ts_value, str) or not ts_value.strip():
        raise NiftyFeedError(f"{field_name} is required")
    raw = ts_value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise NiftyFeedError(f"{field_name} must be a valid ISO-8601 timestamp") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def validate_nifty_observation(
    instrument: str,
    price: float,
    source_ts: str,
    receive_ts: str,
    source: str,
    *,
    is_simulated: bool = False,
    max_stale_seconds: float = DEFAULT_MAX_STALE_SECONDS,
    now: datetime | None = None,
) -> dict:
    """Validate a NIFTY 50 observation before storing it for real predictions.

    Rejects:
    - Non-NIFTY 50 spot instruments
    - Simulated observations (is_simulated=True or source='simulated')
    - Non-positive prices
    - Missing/invalid timestamps or observations older than max_stale_seconds
    """
    if instrument != NIFTY_SPOT_INSTRUMENT:
        raise NiftyFeedError(
            f"invalid instrument {instrument!r}; expected {NIFTY_SPOT_INSTRUMENT!r}"
        )
    if is_simulated or str(source).strip().lower() == "simulated":
        raise NiftyFeedError("simulated data cannot enter real NIFTY prediction history")
    if not isinstance(price, (int, float)) or price <= 0:
        raise NiftyFeedError("price must be a positive number")

    src_dt = _parse_iso_utc(source_ts, "source_ts")
    rcv_dt = _parse_iso_utc(receive_ts, "receive_ts")
    ref_now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)

    age_seconds = (ref_now - src_dt).total_seconds()
    if age_seconds > max_stale_seconds:
        raise NiftyFeedError(
            f"stale observation: age {age_seconds:.1f}s exceeds {max_stale_seconds}s"
        )

    return {
        "instrument": instrument,
        "price": float(price),
        "source_ts": src_dt.isoformat(),
        "receive_ts": rcv_dt.isoformat(),
        "source": str(source).strip(),
        "is_simulated": 0,
    }
