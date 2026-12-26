"""Indian market context builder for NIFTY/BANKNIFTY charts (#191)."""

from datetime import UTC, datetime


def build_indian_market_context(
    symbol: str,
    expiry: str,
    timeframe: str,
    *,
    option_chain: dict | None = None,
    india_vix: float | None = None,
    advance_decline_ratio: float | None = None,
    events: list[dict] | None = None,
    portfolio_risk: dict | None = None,
    source: str = "upstox",
    source_ts: str | None = None,
    is_stale: bool = False,
) -> dict:
    """Build normalized Indian market context aligned to symbol, expiry, and timeframe.

    Explicitly marks unavailable or stale states and never presents signals as guaranteed.
    """
    ts = source_ts or datetime.now(UTC).isoformat()
    if is_stale:
        status = "STALE"
    elif option_chain is None and india_vix is None and advance_decline_ratio is None:
        status = "UNAVAILABLE"
    else:
        status = "OK"

    return {
        "symbol": symbol,
        "expiry": expiry,
        "timeframe": timeframe,
        "status": status,
        "source": source,
        "source_ts": ts,
        "option_chain": {
            "status": "OK" if option_chain else "UNAVAILABLE",
            "units": "contracts / % IV",
            "data": option_chain or {},
        },
        "india_vix": {
            "status": "OK" if india_vix is not None else "UNAVAILABLE",
            "units": "index",
            "value": india_vix,
        },
        "breadth": {
            "status": "OK" if advance_decline_ratio is not None else "UNAVAILABLE",
            "units": "adv/dec ratio",
            "value": advance_decline_ratio,
        },
        "events": {
            "status": "OK" if events else "UNAVAILABLE",
            "source": source,
            "source_ts": ts,
            "items": events or [],
        },
        "portfolio_risk": {
            "status": "OK" if portfolio_risk else "UNAVAILABLE",
            "units": "INR / %",
            "data": portfolio_risk or {},
        },
        "disclaimer": "Probabilistic market context only; not a guaranteed direction.",
    }

