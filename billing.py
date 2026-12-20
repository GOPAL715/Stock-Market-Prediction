"""Plans and Stripe sandbox billing helpers (3.6).

No live Stripe keys are ever required: checkout is a local sandbox session and
the webhook only verifies HMAC signatures. Configure with
``STRIPE_WEBHOOK_SECRET`` (and optionally ``STRIPE_SECRET_KEY`` for a real
sandbox call made by your own transport).
"""
import hashlib
import hmac
import json
import secrets
import time

PLANS = {
    "free": {"name": "Free", "max_alerts": 5, "max_api_keys": 1, "price_usd": 0},
    "pro": {"name": "Pro", "max_alerts": 100, "max_api_keys": 10, "price_usd": 19},
}

DEFAULT_TOLERANCE_S = 300


def verify_stripe_signature(payload_bytes, sig_header, webhook_secret,
                            tolerance_s=DEFAULT_TOLERANCE_S, now=None):
    """Verify Stripe-Signature (`t=...,v1=...`) HMAC-SHA256 and timestamp age.

    Rejects unsigned payloads and stale/replayed timestamps outside
    ``tolerance_s`` (default 5 minutes).
    """
    if not sig_header or not webhook_secret:
        return False
    parts = {}
    for item in str(sig_header).split(","):
        if "=" in item:
            k, v = item.strip().split("=", 1)
            parts.setdefault(k, []).append(v)
    ts = (parts.get("t") or [None])[0]
    sigs = parts.get("v1") or []
    if not ts or not sigs:
        return False
    try:
        ts_val = int(ts)
    except (TypeError, ValueError):
        return False
    current = time.time() if now is None else float(now)
    if tolerance_s is not None and abs(current - ts_val) > float(tolerance_s):
        return False
    signed = f"{ts}.".encode("utf-8") + payload_bytes
    expected = hmac.new(webhook_secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()
    return any(hmac.compare_digest(s, expected) for s in sigs)


def create_checkout_session(plan, user_id, base_url="", price_usd=None):
    """Create a sandbox checkout session (no network, no live keys).

    Returns {id, url, plan, amount_usd, mode: "sandbox"}. The URL points at the
    local sandbox confirmation page so the flow is testable offline.
    """
    if plan not in PLANS:
        raise ValueError(f"Unknown plan: {plan}")
    amount = PLANS[plan]["price_usd"] if price_usd is None else float(price_usd)
    session_id = "cs_test_" + secrets.token_urlsafe(16)
    base = str(base_url or "").rstrip("/")
    return {
        "id": session_id,
        "url": f"{base}/account?checkout={session_id}&plan={plan}",
        "plan": plan,
        "user_id": int(user_id or 0),
        "amount_usd": amount,
        "mode": "sandbox",
    }


def parse_webhook_event(raw):
    try:
        return json.loads(raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw)
    except (TypeError, ValueError):
        return None


def get_user_plan(store, user_id):
    """Current plan from the subscriptions table (legacy setting fallback)."""
    if user_id is None:
        return "free"
    try:
        sub = store.get_subscription(user_id)
    except Exception:
        sub = None
    if sub and sub.get("plan_id") in PLANS and sub.get("status") == "active":
        return sub["plan_id"]
    raw = store.get_setting(user_id, "billing_plan")
    if raw and raw in PLANS:
        return raw
    return "free"


def set_user_plan(store, user_id, plan, status="active", **extra):
    if plan not in PLANS:
        raise ValueError(f"Unknown plan: {plan}")
    store.set_subscription(user_id, plan, status=status, **extra)
    store.set_setting(user_id, "billing_plan", plan)  # backwards compatibility
    return PLANS[plan]
