"""Shared market-data provenance, freshness, and payload validation helpers.

The helpers are deliberately side-effect free so every provider (Yahoo,
bhavcopy, broker, or simulated mode) can expose the same contract.
"""

import math
from datetime import UTC, datetime

FRESHNESS_STATES = {"live", "delayed", "eod", "stale", "simulated", "unavailable"}


def _parse_timestamp(value):
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=UTC)
        return stamp.astimezone(UTC)
    except (TypeError, ValueError):
        return None


def freshness_state(source, source_timestamp=None, *, received_at=None,
                    stale_after_seconds=86400, now=None, unavailable=False):
    """Return a stable state for a value and its age in seconds."""
    source_text = str(source or "").strip().lower()
    if unavailable or not source:
        return "unavailable", None
    if source_text in {"simulated", "simulation", "paper"}:
        return "simulated", 0.0
    stamp = _parse_timestamp(source_timestamp or received_at)
    if stamp is None:
        return "unavailable", None
    current = _parse_timestamp(now) or datetime.now(UTC)
    age = max(0.0, (current - stamp).total_seconds())
    if age > float(stale_after_seconds):
        return "stale", age
    if "eod" in source_text or "bhav" in source_text:
        return "eod", age
    if "delay" in source_text or "yahoo" in source_text:
        return "delayed", age
    return "live", age


def provenance(source, source_timestamp=None, *, received_at=None,
               stale_after_seconds=86400, now=None, reason=None,
               unavailable=False):
    """Build the JSON-safe provenance object used by API responses."""
    received = received_at or source_timestamp
    state, age = freshness_state(
        source, source_timestamp, received_at=received_at,
        stale_after_seconds=stale_after_seconds, now=now,
        unavailable=unavailable,
    )
    return {
        "source": source or None,
        "source_timestamp": source_timestamp,
        "received_at": received,
        "freshness_state": state,
        "age_seconds": round(age, 1) if age is not None else None,
        "stale_after_seconds": int(stale_after_seconds),
        "reason": reason,
    }


def quote_provenance(quote, *, now=None):
    """Derive provenance from the existing quote fields."""
    quote = quote or {}
    source = quote.get("data_source")
    stamp = quote.get("source_timestamp") or quote.get("updated_at")
    received = quote.get("received_at") or quote.get("updated_at")
    return provenance(source, stamp, received_at=received, now=now,
                      stale_after_seconds=quote.get("stale_after_seconds", 86400))


def validate_ohlcv(rows):
    """Validate provider bars, returning ``(valid, errors)``.

    Bad rows are rejected before they can become a quote, chart series, or
    cache entry. The function accepts the existing provider row shape.
    """
    errors = []
    if not isinstance(rows, list) or not rows:
        return False, ["bars must be a non-empty list"]
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            errors.append(f"row {index}: object expected")
            continue
        if not row.get("date"):
            errors.append(f"row {index}: date is required")
        values = {}
        for field in ("open", "high", "low", "close"):
            try:
                value = float(row[field])
                if not math.isfinite(value) or value <= 0:
                    raise ValueError
                values[field] = value
            except (KeyError, TypeError, ValueError):
                errors.append(f"row {index}: {field} must be a positive finite number")
        if len(values) == 4:
            if values["high"] < max(values["open"], values["close"]):
                errors.append(f"row {index}: high is below open/close")
            if values["low"] > min(values["open"], values["close"]):
                errors.append(f"row {index}: low is above open/close")
        try:
            volume = float(row.get("volume", 0) or 0)
            if not math.isfinite(volume) or volume < 0:
                raise ValueError
        except (TypeError, ValueError):
            errors.append(f"row {index}: volume must be a non-negative finite number")
    return not errors, errors


