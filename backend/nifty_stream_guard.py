"""Live Upstox WebSocket stream health & stale-feed guard (#206)."""

from datetime import UTC, datetime

from backend.nifty_feed import DEFAULT_MAX_STALE_SECONDS, _parse_iso_utc


def evaluate_stream_health(
    last_tick_ts: str | None,
    *,
    max_stale_seconds: float = DEFAULT_MAX_STALE_SECONDS,
    now: datetime | None = None,
) -> dict:
    """Return stream health status and whether new NIFTY predictions are allowed."""
    if not last_tick_ts:
        return {
            "status": "DISCONNECTED",
            "age_seconds": None,
            "allow_prediction": False,
            "banner": "Upstox feed disconnected - predictions paused.",
        }

    tick_dt = _parse_iso_utc(last_tick_ts, "last_tick_ts")
    ref_now = (now or datetime.now(UTC)).astimezone(UTC)
    age = round((ref_now - tick_dt).total_seconds(), 2)

    if age > max_stale_seconds:
        return {
            "status": "STALE",
            "age_seconds": age,
            "allow_prediction": False,
            "banner": f"Stale feed ({age:.1f}s > {max_stale_seconds}s) - predictions paused.",
        }

    return {
        "status": "LIVE",
        "age_seconds": age,
        "allow_prediction": True,
        "banner": "Live Upstox feed connected.",
    }

