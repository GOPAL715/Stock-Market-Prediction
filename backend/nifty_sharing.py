"""Safe read-only chart & strategy sharing sanitizer (#195)."""

SENSITIVE_KEYS = frozenset(
    {
        "token",
        "access_token",
        "secret",
        "api_key",
        "password",
        "credentials",
        "holdings",
        "portfolio_value",
    }
)


def create_safe_share_payload(payload: dict) -> dict:
    """Return a sanitized, read-only shareable copy of chart/strategy state."""
    safe: dict[str, object] = {}
    for k, v in (payload or {}).items():
        if str(k).lower() in SENSITIVE_KEYS:
            continue
        if isinstance(v, dict):
            safe[k] = create_safe_share_payload(v)
        else:
            safe[k] = v
    safe["read_only"] = True
    return safe

