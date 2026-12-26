"""Structured observability, metrics registry, slow-query logging and secrets
redaction (issue #22 / roadmap 5.1).

Design notes
------------
* Logs are structured JSON lines (one JSON object per line) emitted through the
  stdlib ``logging`` logger ``stock.observability``.  Configure a handler with
  ``STOCK_LOG_LEVEL`` (default ``INFO``); without configuration Python's
  ``lastResort`` handler writes WARNING+ to stderr and the app installs a stderr
  handler on first use, so logs go to stderr (captured by process managers /
  ``docker logs``).  We never write to the SQLite database or back to HTTP
  responses.
* Every dict/list/header passed through ``redact_secrets`` has values whose keys
  look sensitive replaced with ``***`` before serialization.  String values and
  log messages are additionally scrubbed for common secret shapes (API keys,
  bearer tokens, passwords in query/form text) via ``redact_text``.
* Slow-query logging emits the SQL *shape* (literals replaced by ``?``,
  whitespace collapsed) and parameter *shapes* (Python types only, never
  values).  SQLite parameter values are never logged.
* Metrics are process-local, in-memory, reset on restart, and bounded: request
  counters record the route rule (not user input), only 2xx/3xx/4xx/5xx status
  classes plus exact status codes are kept, and metric names are capped at
  ``MAX_METRICS`` distinct entries (extra names are counted under
  ``metrics_overflow_total``).  This is intentionally lightweight for a
  single-process deployment; sample/aggregate externally if you run multiple
  workers.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
from datetime import UTC, datetime

# Lower-cased key names (or key substrings) whose values must never be logged.
SECRET_KEYS = {
    "password", "password_hash", "passwd", "pwd", "token", "bot_token",
    "secret", "client_secret", "api_key", "apikey", "authorization", "auth",
    "cookie", "set-cookie", "key_hash", "private_key", "private", "p256dh",
    "credential", "credentials", "access_token", "refresh_token",
    "x-api-key", "session", "session_id", "csrf", "csrf_token",
}
SECRET_KEY_SUBSTRINGS = (
    "password", "passwd", "secret", "token", "api_key", "apikey",
    "authorization", "cookie", "credential", "private_key", "key_hash",
    "csrf",
)

_SECRET_PATTERNS = (
    # Stock Tracker API keys (stk_...) and public keys (pk_...)
    re.compile(r"\b(?:stk|pk)_[A-Za-z0-9_\-]{8,}\b"),
    # Common bearer / basic auth values in free text
    re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=\-]{6,}"),
    # password=..., token: ..., api_key=... in text/query strings
    re.compile(r"(?i)\b(password|passwd|token|secret|api[_-]?key)\s*[=:]\s*[^\s&,;\"']+"),
    # Telegram bot tokens like 123456:ABC...
    re.compile(r"\b\d{5,}:[A-Za-z0-9_\-]{10,}\b"),
    # JWT-ish three-part tokens
    re.compile(r"\beyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\b"),
)

_logger_lock = threading.Lock()
_logger_configured = False


def get_logger():
    """Return the configured structured logger (stderr handler, no duplicates)."""
    global _logger_configured
    logger = logging.getLogger("stock.observability")
    with _logger_lock:
        if not _logger_configured:
            level = os.environ.get("STOCK_LOG_LEVEL", "INFO").upper()
            logger.setLevel(getattr(logging, level, logging.INFO))
            if not logger.handlers:
                handler = logging.StreamHandler()  # defaults to stderr
                handler.setFormatter(logging.Formatter("%(message)s"))
                logger.addHandler(handler)
            logger.propagate = False
            _logger_configured = True
    return logger


def _is_secret_key(key):
    lowered = str(key).strip().lower().replace("-", "_")
    if lowered in SECRET_KEYS:
        return True
    return any(part in lowered for part in SECRET_KEY_SUBSTRINGS)


def redact_text(text):
    """Scrub common secret shapes from free-form text."""
    if not isinstance(text, str):
        text = str(text)
    out = text
    for pattern in _SECRET_PATTERNS:
        out = pattern.sub("***", out)
    return out


def redact_secrets(obj):
    """Recursively redact sensitive keys from dicts/lists/headers before logging."""
    if isinstance(obj, dict):
        return {
            k: ("***" if _is_secret_key(k) else redact_secrets(v))
            for k, v in obj.items()
        }
    if isinstance(obj, (list, tuple)):
        return [redact_secrets(v) for v in obj]
    if isinstance(obj, str):
        return redact_text(obj)
    return obj


def log_event(event, level="info", **fields):
    """Emit one structured JSON log line; fields are redacted recursively."""
    payload = {
        "ts": datetime.now(UTC).isoformat(timespec="milliseconds"),
        "level": str(level).upper(),
        "event": str(event),
        "fields": redact_secrets(fields),
    }
    line = json.dumps(payload, default=str, sort_keys=True)
    logger = get_logger()
    lvl = getattr(logging, str(level).upper(), logging.INFO)
    logger.log(lvl, line)
    return payload


def sql_shape(sql):
    """Return SQL text with literals replaced by '?' and whitespace collapsed.

    This is intentionally conservative and only used for logs; it never
    includes bound parameter values.
    """
    if sql is None:
        return ""
    s = str(sql)
    # Collapse whitespace so IN (?, ?, ...) lists don't blow up logs.
    s = re.sub(r"\s+", " ", s).strip()
    # Replace single/double quoted literals (naive but never logs contents).
    s = re.sub(r"'(?:''|[^'])*'", "?", s)
    s = re.sub(r'"(?:""|[^"])*"', "?", s)
    # Replace numeric literals (avoid identifiers like t1).
    s = re.sub(r"(?<![\w$])-?\d+(?:\.\d+)?", "?", s)
    # Collapse long IN lists.
    s = re.sub(r"(?:\?\s*,\s*){5,}\?", "?, ?, ?, ...", s)
    if len(s) > 500:
        s = s[:500] + "...[truncated]"
    return s


def params_shape(params):
    """Return only the *shape* (Python type names) of SQLite bind parameters."""
    if params is None:
        return []
    if isinstance(params, dict):
        return {"named": sorted(str(k) for k in params.keys())}
    if isinstance(params, (list, tuple)):
        return [type(p).__name__ for p in params]
    return [type(params).__name__]


def log_slow_query(duration_ms, sql, params=None, threshold_ms=None):
    """Log a slow query with SQL/parameter shapes, never values."""
    if threshold_ms is not None and duration_ms < threshold_ms:
        return None
    return log_event(
        "slow_query",
        level="warning",
        duration_ms=round(float(duration_ms), 2),
        sql=sql_shape(sql),
        params_shape=params_shape(params),
    )


class MetricsRegistry:
    """Thread-safe in-memory counters + timers with a stable JSON shape."""

    MAX_METRICS = 500

    def __init__(self, max_metrics=None):
        self.counters = {}
        self.timers = {}
        self._lock = threading.Lock()
        self.max_metrics = int(max_metrics or self.MAX_METRICS)

    def _bounded(self, name):
        return len(self.counters) < self.max_metrics or name in self.counters

    def inc(self, name, by=1):
        name = str(name)
        with self._lock:
            if not self._bounded(name):
                name = "metrics_overflow_total"
            self.counters[name] = self.counters.get(name, 0) + by

    def observe(self, name, value_ms):
        """Record a timing observation in milliseconds."""
        name = str(name)
        val = float(value_ms)
        with self._lock:
            if len(self.timers) >= self.max_metrics and name not in self.timers:
                name = "metrics_overflow_timer"
            t = self.timers.setdefault(name, {"count": 0, "sum_ms": 0.0, "max_ms": 0.0})
            t["count"] += 1
            t["sum_ms"] += val
            if val > t["max_ms"]:
                t["max_ms"] = val

    def snapshot(self):
        with self._lock:
            counters = dict(self.counters)
            timers = {
                k: {
                    "count": v["count"],
                    "sum_ms": round(v["sum_ms"], 3),
                    "max_ms": round(v["max_ms"], 3),
                    "avg_ms": round(v["sum_ms"] / v["count"], 3) if v["count"] else 0.0,
                }
                for k, v in self.timers.items()
            }
        return {"counters": counters, "timers": timers}


def _prometheus_name(name):
    """Map an internal metric name to a valid Prometheus metric name."""
    cleaned = re.sub(r"[^a-zA-Z0-9_:]", "_", str(name))
    if not re.match(r"[a-zA-Z_:]", cleaned):
        cleaned = "_" + cleaned
    return "stock_tracker_" + cleaned


def _prometheus_value(value):
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    return repr(float(value))


def prometheus_text(snapshot):
    """Render a MetricsRegistry.snapshot() dict as Prometheus text format.

    Counters become ``stock_tracker_<name>`` counters. Timer snapshots expose
    ``_count``, ``_sum_ms`` and ``_max_ms`` gauges so dashboards can compute
    averages without changing the JSON metrics contract. Keys are sorted so
    scrapes are deterministic.
    """
    snap = snapshot or {}
    lines = []
    counters = snap.get("counters") or {}
    for name in sorted(counters):
        metric = _prometheus_name(name)
        lines.append(f"# TYPE {metric} counter")
        lines.append(f"{metric} {_prometheus_value(counters[name])}")
    timers = snap.get("timers") or {}
    for name in sorted(timers):
        timer = timers[name] or {}
        base = _prometheus_name(name)
        count = int(timer.get("count", 0))
        sum_ms = float(timer.get("sum_ms", 0.0))
        max_ms = float(timer.get("max_ms", 0.0))
        lines.append(f"# TYPE {base}_count counter")
        lines.append(f"{base}_count {_prometheus_value(count)}")
        lines.append(f"# TYPE {base}_sum_ms gauge")
        lines.append(f"{base}_sum_ms {_prometheus_value(sum_ms)}")
        lines.append(f"# TYPE {base}_max_ms gauge")
        lines.append(f"{base}_max_ms {_prometheus_value(max_ms)}")
    if "uptime_seconds" in snap:
        lines.append("# TYPE stock_tracker_uptime_seconds gauge")
        lines.append(
            f"stock_tracker_uptime_seconds "
            f"{_prometheus_value(snap['uptime_seconds'])}")
    return "\n".join(lines) + ("\n" if lines else "")

