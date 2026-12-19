"""Signed outbound webhooks with retry and dead-letter queue (6.2)."""
import hashlib
import hmac
import json


def sign_webhook_payload(payload, secret):
    body = json.dumps(payload, sort_keys=True).encode("utf-8")
    return hmac.new(str(secret).encode("utf-8"), body, hashlib.sha256).hexdigest()


def deliver_with_retry(url, payload, secret, transport, max_retries=3, dead_letter=None):
    sig = sign_webhook_payload(payload, secret)
    last_err = None
    for attempt in range(1, max_retries + 1):
        try:
            transport(url, payload, {"X-Webhook-Signature": sig})
            return {"delivered": True, "attempts": attempt, "signature": sig}
        except Exception as exc:
            last_err = str(exc)
    if dead_letter is not None:
        dead_letter.append({"url": url, "payload": payload, "error": last_err})
    return {"delivered": False, "attempts": max_retries, "error": last_err}
