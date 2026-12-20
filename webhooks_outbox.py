"""Signed outbound webhooks with retry and dead-letter queue (issue #31 / 6.2).

Design overview
---------------
* Every outbound event is wrapped in a stable JSON envelope::

      {
        "id": "<unique event id>",
        "type": "<event type, e.g. price_alert>",
        "occurred_at": "<ISO-8601 UTC timestamp>",
        "payload": { ... original event payload ... },
        ... original payload keys mirrored at top level for backwards compatibility ...
      }

* The exact raw request body bytes are signed with HMAC-SHA256 using the
  user's ``webhook_secret``. Signatures are sent in
  ``X-Webhook-Signature`` (raw hex, legacy compatible) and
  ``X-Webhook-Signature-256`` (``sha256=<hex>``) together with
  ``X-Webhook-Timestamp``, ``X-Webhook-Id`` and ``X-Webhook-Event``.
  ``verify_webhook_signature`` checks either header in constant time.

* Deliveries are persisted in the additive ``webhook_deliveries`` table and
  attempted asynchronously. Failed attempts use exponential backoff
  (``base * 2 ** (attempt - 1)``, capped) and are dead-lettered once
  ``max_attempts`` is reached. ``WebhookDispatcher.process_due`` retries due
  rows; dead-lettered/failed rows can be manually replayed.

All configuration comes from environment variables with sane defaults so the
dispatcher can also be constructed with explicit values for tests.
"""
import hashlib
import hmac
import json
import os
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone


def _env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _env_float(name, default):
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


DEFAULT_MAX_ATTEMPTS = max(1, _env_int("WEBHOOK_MAX_ATTEMPTS", 5))
DEFAULT_BACKOFF_BASE = max(0.0, _env_float("WEBHOOK_BACKOFF_BASE", 30.0))
DEFAULT_BACKOFF_CAP = max(0.0, _env_float("WEBHOOK_BACKOFF_CAP", 3600.0))
DEFAULT_TIMEOUT = max(0.1, _env_float("WEBHOOK_TIMEOUT", 5.0))
SIGNATURE_HEADERS = ("X-Webhook-Signature", "X-Webhook-Signature-256")


def utcnow_iso():
    """ISO-8601 UTC timestamp (sortable, timezone aware)."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace(
        "+00:00", "Z")


def iso_from_epoch(ts):
    return datetime.fromtimestamp(float(ts), timezone.utc).isoformat()


def epoch_from_iso(value):
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, datetime):
        dt = value
    else:
        raw = str(value).strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        dt = datetime.fromisoformat(raw)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def canonical_body(payload):
    """Deterministic compact JSON bytes used as the request body."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def build_envelope(event_type, payload, event_id=None, occurred_at=None):
    """Build the stable event envelope.

    Original payload keys are mirrored at the top level in addition to living
    under ``payload`` so older receivers expecting ``kind``/``events`` at the
    root keep working.  Envelope metadata always wins on collision.
    """
    if not isinstance(payload, dict):
        payload = {"value": payload}
    env = {k: v for k, v in payload.items()
           if k not in ("id", "type", "occurred_at", "payload")}
    env["id"] = str(event_id or uuid.uuid4().hex)
    env["type"] = str(event_type or payload.get("kind") or "event")
    env["occurred_at"] = occurred_at or utcnow_iso()
    env["payload"] = payload
    return env


def sign_webhook_body(body, secret):
    """HMAC-SHA256 hex digest over the exact raw request body bytes."""
    if isinstance(body, str):
        body = body.encode("utf-8")
    return hmac.new(str(secret).encode("utf-8"), body,
                    hashlib.sha256).hexdigest()


def sign_webhook_payload(payload, secret):
    """Sign a JSON-serialisable payload using canonical envelope bytes."""
    return sign_webhook_body(canonical_body(payload), secret)


def build_signature_headers(body, secret, event_id=None, timestamp=None,
                            event_type=None):
    """HTTP headers for one delivery attempt (signs exact body bytes)."""
    if isinstance(body, str):
        body = body.encode("utf-8")
    ts = int(timestamp if timestamp is not None else time.time())
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "StockTracker-Webhook/1.0",
        "X-Webhook-Timestamp": str(ts),
    }
    if event_id:
        headers["X-Webhook-Id"] = str(event_id)
    if event_type:
        headers["X-Webhook-Event"] = str(event_type)
    if secret:
        sig = sign_webhook_body(body, secret)
        # Raw hex stays for existing receivers/tests; the prefixed header is
        # the documented modern form.  Both sign the exact same body bytes.
        headers["X-Webhook-Signature"] = sig
        headers["X-Webhook-Signature-256"] = "sha256=" + sig
    return headers


def _header_get(headers, name):
    if headers is None:
        return None
    if hasattr(headers, "get"):
        # Plain dicts are case-sensitive; requests/email Message are not.
        val = headers.get(name)
        if val is not None:
            return val
        lowered = name.lower()
        for key in headers.keys() if hasattr(headers, "keys") else ():
            if str(key).lower() == lowered:
                return headers[key]
    return None


def verify_webhook_signature(body, secret, headers, timestamp=None,
                             tolerance=None):
    """Verify an incoming webhook request against either signature header.

    ``body`` must be the exact raw bytes received.  ``timestamp`` may be the
    ``X-Webhook-Timestamp`` header value (seconds); if ``tolerance`` is given
    the timestamp must be within that many seconds of now.  Returns a bool.
    """
    if isinstance(body, str):
        body = body.encode("utf-8")
    if not secret:
        return False
    provided = _header_get(headers, "X-Webhook-Signature-256")
    if provided:
        provided = str(provided).strip()
        if provided.lower().startswith("sha256="):
            provided = provided[len("sha256="):]
    if not provided:
        provided = _header_get(headers, "X-Webhook-Signature")
    if not provided:
        return False
    provided = str(provided).strip()
    if provided.lower().startswith("sha256="):
        provided = provided[len("sha256="):]
    expected = sign_webhook_body(body, secret)
    if not hmac.compare_digest(provided.lower(), expected.lower()):
        return False
    if tolerance is not None:
        raw_ts = timestamp
        if raw_ts is None:
            raw_ts = _header_get(headers, "X-Webhook-Timestamp")
        if raw_ts is None:
            return False
        try:
            ts = float(raw_ts)
        except (TypeError, ValueError):
            return False
        if abs(time.time() - ts) > float(tolerance):
            return False
    return True


class WebhookDeliveryError(Exception):
    """Non-2xx response or transport failure (never includes secrets)."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def urllib_transport(url, body, headers, timeout=DEFAULT_TIMEOUT, opener=None):
    """POST raw body bytes.  Raises WebhookDeliveryError on non-2xx/network."""
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        if opener is not None:
            resp = opener.open(req, timeout=timeout)
        else:
            resp = urllib.request.urlopen(req, timeout=timeout)
        try:
            status = getattr(resp, "status", None)
            if status is None and hasattr(resp, "getcode"):
                status = resp.getcode()
            try:
                resp.read(1024)
            except Exception:
                pass
        finally:
            close = getattr(resp, "close", None)
            if close is not None:
                try:
                    close()
                except Exception:
                    pass
    except urllib.error.HTTPError as exc:
        try:
            exc.read(512)
        except Exception:
            pass
        raise WebhookDeliveryError(f"HTTP {exc.code}", status=exc.code)
    except WebhookDeliveryError:
        raise
    except Exception as exc:  # noqa: BLE001 - network failures are retried
        raise WebhookDeliveryError(str(exc)[:300] or type(exc).__name__)
    if status is None:
        status = 200
    try:
        status = int(status)
    except (TypeError, ValueError):
        raise WebhookDeliveryError(f"Invalid HTTP status: {status!r}")
    if not 200 <= status < 300:
        raise WebhookDeliveryError(f"HTTP {status}", status=status)
    return status


class WebhookDispatcher:
    """Persistent delivery worker with injectable transport and clock."""

    def __init__(self, store, transport=None, opener=None, clock=None,
                 secret_getter=None, max_attempts=None, backoff_base=None,
                 backoff_cap=None, timeout=None):
        self.store = store
        self.transport = transport
        self.opener = opener
        self.clock = clock or time.time
        self.secret_getter = secret_getter or (
            lambda uid: store.get_setting(uid, "webhook_secret", "") or "")
        self.max_attempts = max(
            1, int(max_attempts if max_attempts is not None
                   else DEFAULT_MAX_ATTEMPTS))
        self.backoff_base = float(
            backoff_base if backoff_base is not None else DEFAULT_BACKOFF_BASE)
        self.backoff_cap = float(
            backoff_cap if backoff_cap is not None else DEFAULT_BACKOFF_CAP)
        self.timeout = float(timeout if timeout is not None else DEFAULT_TIMEOUT)
        self._locks_guard = threading.Lock()
        self._locks = {}

    def _delivery_lock(self, delivery_id):
        with self._locks_guard:
            lock = self._locks.get(delivery_id)
            if lock is None:
                lock = threading.Lock()
                self._locks[delivery_id] = lock
            return lock

    def _now(self, now=None):
        if now is None:
            return float(self.clock())
        if isinstance(now, datetime):
            return now.timestamp()
        if isinstance(now, str):
            parsed = epoch_from_iso(now)
            return parsed if parsed is not None else float(self.clock())
        return float(now)

    def backoff_delay(self, attempt):
        """Delay in seconds after the ``attempt``-th failed attempt (1-based)."""
        attempt = max(1, int(attempt))
        delay = self.backoff_base * (2 ** (attempt - 1))
        if self.backoff_cap and self.backoff_cap > 0:
            delay = min(delay, self.backoff_cap)
        return delay

    def next_attempt_iso(self, attempt, now=None):
        return iso_from_epoch(self._now(now) + self.backoff_delay(attempt))

    def enqueue(self, user_id, url, event_type, payload, event_id=None,
                occurred_at=None, max_attempts=None):
        """Persist a pending delivery with a new stable envelope.  No I/O."""
        envelope = build_envelope(event_type, payload, event_id=event_id,
                                  occurred_at=occurred_at)
        return self.store.create_webhook_delivery(
            user_id=user_id, event_id=envelope["id"],
            event_type=envelope["type"], url=url, envelope=envelope,
            payload=payload if isinstance(payload, dict) else {"value": payload},
            max_attempts=max_attempts or self.max_attempts)

    def _send(self, url, body, headers):
        if self.transport is not None:
            result = self.transport(url, body, headers, self.timeout)
            if isinstance(result, tuple):
                status, err = result[0], result[1] if len(result) > 1 else None
                if err:
                    raise WebhookDeliveryError(str(err), status=status)
                if status is not None and not 200 <= int(status) < 300:
                    raise WebhookDeliveryError(f"HTTP {status}", status=status)
                return int(status) if status is not None else 200
            if result is None:
                return 200
            if isinstance(result, int):
                if not 200 <= result < 300:
                    raise WebhookDeliveryError(f"HTTP {result}", status=result)
                return result
            return 200
        # Support simple fake openers that only implement .open(req, timeout=)
        if self.opener is not None and not hasattr(self.opener, "open"):
            result = self.opener(url, body, headers, self.timeout)
            if isinstance(result, int) and 200 <= result < 300:
                return result
            raise WebhookDeliveryError(f"HTTP {result}", status=result)
        return urllib_transport(url, body, headers, timeout=self.timeout,
                                opener=self.opener)

    def attempt(self, delivery_id, now=None):
        """Attempt one delivery now; schedule retry or dead-letter on failure."""
        lock = self._delivery_lock(int(delivery_id))
        with lock:
            row = self.store.webhook_delivery(int(delivery_id))
            if row is None:
                return None
            if row["status"] == "delivered":
                return row
            if row["status"] == "dead_letter":
                return row
            current = self._now(now)
            secret = self.secret_getter(row["user_id"]) or ""
            body = canonical_body(row["envelope"])
            headers = build_signature_headers(
                body, secret, event_id=row["event_id"], timestamp=current,
                event_type=row["event_type"])
            attempts = int(row["attempts"] or 0) + 1
            max_attempts = int(row["max_attempts"] or self.max_attempts or 1)
            try:
                status = self._send(row["url"], body, headers)
            except Exception as exc:  # noqa: BLE001 - all failures are retried
                last_status = getattr(exc, "status", None)
                error = str(exc)[:500] or type(exc).__name__
                if attempts >= max_attempts:
                    self.store.update_webhook_delivery(
                        row["id"], status="dead_letter", attempts=attempts,
                        next_attempt_at=None, last_status=last_status,
                        last_error=error, updated_at=iso_from_epoch(current),
                        delivered_at=None)
                else:
                    next_at = self.next_attempt_iso(attempts, current)
                    self.store.update_webhook_delivery(
                        row["id"], status="pending", attempts=attempts,
                        next_attempt_at=next_at, last_status=last_status,
                        last_error=error, updated_at=iso_from_epoch(current),
                        delivered_at=None)
            else:
                self.store.update_webhook_delivery(
                    row["id"], status="delivered", attempts=attempts,
                    next_attempt_at=None, last_status=status, last_error="",
                    updated_at=iso_from_epoch(current),
                    delivered_at=iso_from_epoch(current))
            return self.store.webhook_delivery(row["id"])

    def process_due(self, now=None, limit=100, delivery_ids=None):
        """Attempt all pending deliveries whose ``next_attempt_at`` is due."""
        current = self._now(now)
        due = self.store.due_webhook_deliveries(
            iso_from_epoch(current), limit=limit)
        if delivery_ids is not None:
            wanted = {int(i) for i in delivery_ids}
            due = [r for r in due if r["id"] in wanted]
        summary = {"processed": 0, "delivered": 0, "pending": 0,
                   "dead_letter": 0, "delivery_ids": []}
        for row in due:
            updated = self.attempt(row["id"], now=current)
            if updated is None:
                continue
            summary["processed"] += 1
            summary["delivery_ids"].append(updated["id"])
            status = updated["status"]
            if status in summary:
                summary[status] += 1
        return summary

    def replay(self, delivery_id, user_id=None, now=None):
        """Reset a dead-letter/failed delivery and attempt it immediately."""
        row = self.store.webhook_delivery(int(delivery_id))
        if row is None or (user_id is not None and row["user_id"] != user_id):
            return None
        current = self._now(now)
        self.store.reset_webhook_delivery(
            row["id"], next_attempt_at=iso_from_epoch(current))
        return self.attempt(row["id"], now=current)


# -- legacy helpers kept for backwards compatibility -------------------------
def deliver_with_retry(url, payload, secret, transport, max_retries=3,
                       dead_letter=None):
    """Simple synchronous retry loop (kept for callers/tests of the original
    helper).  Production delivery goes through :class:`WebhookDispatcher`."""
    sig = sign_webhook_payload(payload, secret)
    last_err = None
    for attempt in range(1, max_retries + 1):
        try:
            transport(url, payload, {"X-Webhook-Signature": sig})
            return {"delivered": True, "attempts": attempt, "signature": sig}
        except Exception as exc:  # noqa: BLE001
            last_err = str(exc)
    if dead_letter is not None:
        dead_letter.append({"url": url, "payload": payload, "error": last_err})
    return {"delivered": False, "attempts": max_retries, "error": last_err}
