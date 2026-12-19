"""Structured observability, metrics registry, and secrets redaction (5.1)."""

SECRET_KEYS = {"password", "password_hash", "token", "bot_token", "secret", "api_key", "authorization"}


def redact_secrets(obj):
    """Recursively redact sensitive keys from dicts/lists before logging."""
    if isinstance(obj, dict):
        return {
            k: ("***" if str(k).lower() in SECRET_KEYS else redact_secrets(v))
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [redact_secrets(v) for v in obj]
    return obj


class MetricsRegistry:
    def __init__(self):
        self.counters = {}

    def inc(self, name, by=1):
        self.counters[name] = self.counters.get(name, 0) + by

    def snapshot(self):
        return {"counters": dict(self.counters)}
