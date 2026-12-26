"""Plans, Stripe live checkout/portal, and verified webhooks (3.6 / #156).

With ``STRIPE_SECRET_KEY`` and ``STRIPE_PRICE_PRO`` configured, checkout and
the billing portal call the real Stripe API (with an injectable transport for
offline tests). Without them, checkout falls back to the local sandbox flow so
existing offline deployments and tests keep working.
"""
import hashlib
import hmac
import json
import os
import secrets
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlencode

PLANS = {
    "free": {"name": "Free", "max_alerts": 5, "max_api_keys": 1, "price_usd": 0},
    "pro": {"name": "Pro", "max_alerts": 100, "max_api_keys": 10, "price_usd": 19},
}

DEFAULT_TOLERANCE_S = 300
STRIPE_API_BASE = "https://api.stripe.com/v1"


class StripeAPIError(RuntimeError):
    """Stripe API failure; never contains secret key material."""


def verify_stripe_signature(payload_bytes: bytes, sig_header: str,
                            webhook_secret: str,
                            tolerance_s: float | None = DEFAULT_TOLERANCE_S,
                            now: float | None = None) -> bool:
    """Verify Stripe-Signature (`t=...,v1=...`) HMAC-SHA256 and timestamp age.

    Rejects unsigned payloads and stale/replayed timestamps outside
    ``tolerance_s`` (default 5 minutes).
    """
    if not sig_header or not webhook_secret:
        return False
    parts: dict[str, list[str]] = {}
    for item in str(sig_header).split(","):
        if "=" in item:
            k, v = item.strip().split("=", 1)
            parts.setdefault(k, []).append(v)
    ts = (parts.get("t") or [""])[0]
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
    signed = f"{ts}.".encode() + payload_bytes
    expected = hmac.new(webhook_secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()
    return any(hmac.compare_digest(s, expected) for s in sigs)


def sign_stripe_payload(payload_bytes: bytes, webhook_secret: str,
                        ts: float | None = None) -> str:
    """Build a Stripe-Signature header for tests / local webhook simulation."""
    ts = int(time.time() if ts is None else ts)
    sig = hmac.new(webhook_secret.encode("utf-8"),
                   f"{ts}.".encode() + payload_bytes, hashlib.sha256).hexdigest()
    return f"t={ts},v1={sig}"


class StripeClient:
    """Minimal Stripe REST client for Checkout Sessions and Billing Portal."""

    def __init__(self, secret_key: str, transport: Callable | None = None,
                 api_base: str = STRIPE_API_BASE, timeout_s: float = 10.0) -> None:
        self.secret_key = str(secret_key or "").strip()
        self.api_base = str(api_base or STRIPE_API_BASE).rstrip("/")
        self.timeout_s = float(timeout_s)
        self.transport = transport or self._default_transport

    def _default_transport(self, url: str, method: str, data: Any = None,
                           headers: dict[str, str] | None = None) -> dict[str, Any]:
        import requests

        resp = requests.request(method, url, data=data, headers=headers,
                                timeout=self.timeout_s)
        if resp.status_code >= 400:
            raise StripeAPIError(f"Stripe API returned {resp.status_code}")
        return resp.json()

    @property
    def configured(self) -> bool:
        return bool(self.secret_key)

    def request(self, method: str, path: str,
                data: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.configured:
            raise StripeAPIError("Stripe is not configured")
        body = urlencode(data or {}) if method.upper() == "POST" else None
        headers = {"Authorization": f"Bearer {self.secret_key}",
                   "Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        try:
            result = self.transport(f"{self.api_base}{path}", method.upper(), body, headers)
        except StripeAPIError:
            raise
        except Exception as exc:
            raise StripeAPIError("Stripe request failed") from exc
        if not isinstance(result, dict) or result.get("error"):
            raise StripeAPIError("Stripe returned an error")
        return result

    def create_checkout_session(self, plan: str, user_id: int, base_url: str = "",
                                price_id: str = "", success_url: str = "",
                                cancel_url: str = "", customer: str = "") \
                                -> dict[str, Any]:
        if plan not in PLANS or plan == "free":
            raise ValueError("Paid plan required")
        base = str(base_url or "").rstrip("/")
        payload = {
            "mode": "subscription",
            "success_url": success_url or f"{base}/account?checkout=success&plan={plan}",
            "cancel_url": cancel_url or f"{base}/account?checkout=cancel",
            "client_reference_id": str(int(user_id or 0)),
            "metadata[user_id]": str(int(user_id or 0)),
            "metadata[plan]": plan,
        }
        if customer:
            payload["customer"] = str(customer)
        if price_id:
            payload["line_items[0][price]"] = str(price_id)
            payload["line_items[0][quantity]"] = "1"
        else:
            raise StripeAPIError("Stripe price ID is not configured")
        session = self.request("POST", "/checkout/sessions", payload)
        if not session.get("url"):
            raise StripeAPIError("Stripe checkout session missing URL")
        return {"id": session.get("id", ""), "url": session["url"], "plan": plan,
                "user_id": int(user_id or 0), "mode": "live"}

    def create_portal_session(self, customer_id: str,
                              return_url: str = "") -> dict[str, Any]:
        if not customer_id:
            raise StripeAPIError("No Stripe customer for this account")
        payload = {"customer": str(customer_id)}
        if return_url:
            payload["return_url"] = str(return_url)
        portal = self.request("POST", "/billing_portal/sessions", payload)
        if not portal.get("url"):
            raise StripeAPIError("Stripe portal session missing URL")
        return {"id": portal.get("id", ""), "url": portal["url"], "mode": "live"}


def stripe_client_from_env(store: Any = None, env: dict[str, str] | None = None,
                           transport: Callable | None = None) -> StripeClient | None:
    """Build a live StripeClient when a real secret key is configured."""
    env = dict(env or os.environ)
    key = env.get("STRIPE_SECRET_KEY", "").strip()
    if not key or key.startswith(("sk_test_fake", "whsec_")):
        return None
    return StripeClient(key, transport=transport,
                        api_base=env.get("STRIPE_API_BASE", STRIPE_API_BASE))


def create_checkout_session(plan: str, user_id: int, base_url: str = "",
                            price_usd: float | None = None, *,
                            client: StripeClient | None = None, store: Any = None,
                            price_id: str | None = None,
                            success_url: str = "", cancel_url: str = "") \
                            -> dict[str, Any]:
    """Create a checkout session (live when Stripe is configured, else sandbox)."""
    if plan not in PLANS:
        raise ValueError(f"Unknown plan: {plan}")
    if client is not None and client.configured:
        pid = price_id or os.environ.get("STRIPE_PRICE_PRO", "")
        customer = ""
        if store is not None:
            customer = (store.get_subscription(user_id) or {}).get("stripe_customer_id") or ""
        return client.create_checkout_session(plan, user_id, base_url, pid,
                                              success_url, cancel_url, customer=customer)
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


def create_portal_session(store: Any, user_id: int, base_url: str = "", *,
                          client: StripeClient | None = None,
                          return_url: str = "") -> dict[str, Any]:
    """Create a Stripe Billing Portal session for the user's customer."""
    sub = store.get_subscription(user_id) or {}
    customer = sub.get("stripe_customer_id")
    if client is None or not client.configured:
        raise StripeAPIError("Stripe billing is not configured")
    return client.create_portal_session(str(customer or ""),
                                        return_url or f"{str(base_url).rstrip('/')}/account")


def parse_webhook_event(raw: Any) -> dict[str, Any] | None:
    try:
        return json.loads(raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw)
    except (TypeError, ValueError):
        return None


def get_user_plan(store: Any, user_id: Any) -> str:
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


def set_user_plan(store: Any, user_id: int, plan: str,
                  status: str = "active", **extra: Any) -> dict[str, Any]:
    if plan not in PLANS:
        raise ValueError(f"Unknown plan: {plan}")
    store.set_subscription(user_id, plan, status=status, **extra)
    store.set_setting(user_id, "billing_plan", plan)  # backwards compatibility
    return PLANS[plan]


def apply_webhook_event(store: Any, ev: Any) -> dict[str, Any]:
    """Apply a verified Stripe event idempotently; return a small result dict."""
    if not isinstance(ev, dict):
        return {"applied": False, "reason": "invalid_event"}
    event_id = str(ev.get("id") or "")
    etype = str(ev.get("type") or "")
    if event_id and not store.claim_stripe_event(event_id, etype):
        return {"applied": False, "duplicate": True}
    obj = ((ev.get("data") or {}).get("object") or {})
    if etype == "checkout.session.completed":
        meta = obj.get("metadata") or {}
        try:
            uid = int(meta.get("user_id") or 0)
        except (TypeError, ValueError):
            return {"applied": False, "reason": "invalid_user_id"}
        plan = meta.get("plan") or "pro"
        if plan not in PLANS:
            return {"applied": False, "reason": "invalid_plan"}
        set_user_plan(store, uid, plan,
                      stripe_customer_id=obj.get("customer"),
                      stripe_subscription_id=obj.get("subscription"))
        return {"applied": True, "user_id": uid, "plan": plan}
    if etype in {"customer.subscription.created", "customer.subscription.updated",
                 "customer.subscription.deleted"}:
        sub_id = obj.get("id")
        existing = store.get_subscription_by_stripe(sub_id) if sub_id else None
        status = str(obj.get("status") or "")
        if etype == "customer.subscription.deleted" or status in {
                "canceled", "unpaid", "incomplete_expired"}:
            if existing:
                set_user_plan(store, existing["user_id"], "free", status="canceled")
                return {"applied": True, "user_id": existing["user_id"], "plan": "free"}
            return {"applied": False, "reason": "unknown_subscription"}
        if status not in {"active", "trialing"}:
            return {"applied": False, "reason": "ignored_status"}
        meta = obj.get("metadata") or {}
        linked_uid: int | None = existing["user_id"] if existing else None
        if linked_uid is None:
            try:
                linked_uid = int(meta.get("user_id") or 0)
            except (TypeError, ValueError):
                linked_uid = 0
        plan = (str(meta["plan"]) if meta.get("plan") in PLANS
                and meta.get("plan") != "free" else "pro")
        if linked_uid is not None:
            set_user_plan(store, linked_uid, plan, status="active",
                          stripe_customer_id=obj.get("customer"),
                          stripe_subscription_id=sub_id)
            return {"applied": True, "user_id": linked_uid, "plan": plan}
        return {"applied": False, "reason": "unknown_user"}
    if etype == "invoice.payment_failed":
        customer = obj.get("customer")
        with store._connect() as conn:
            row = conn.execute("SELECT user_id FROM subscriptions "
                               "WHERE stripe_customer_id = ?", (customer,)).fetchone()
        if row:
            set_user_plan(store, row[0], "free", status="past_due")
            return {"applied": True, "user_id": row[0], "plan": "free"}
        return {"applied": False, "reason": "unknown_customer"}
    return {"applied": False, "reason": "unhandled_event"}

