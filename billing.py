"""Plans and Stripe sandbox billing helpers (3.6)."""
import hashlib
import hmac
import json

PLANS = {
    "free": {"name": "Free", "max_alerts": 5, "max_api_keys": 1, "price_usd": 0},
    "pro": {"name": "Pro", "max_alerts": 100, "max_api_keys": 10, "price_usd": 19},
}


def verify_stripe_signature(payload_bytes, sig_header, webhook_secret):
    """Verify Stripe-Signature header (`t=...,v1=...`) using HMAC-SHA256."""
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
    signed = f"{ts}.".encode("utf-8") + payload_bytes
    expected = hmac.new(webhook_secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()
    return any(hmac.compare_digest(s, expected) for s in sigs)


def get_user_plan(store, user_id):
    raw = store.get_setting(user_id, "billing_plan") if user_id is not None else None
    if raw and raw in PLANS:
        return raw
    return "free"


def set_user_plan(store, user_id, plan):
    if plan not in PLANS:
        raise ValueError(f"Unknown plan: {plan}")
    store.set_setting(user_id, "billing_plan", plan)
    return PLANS[plan]
