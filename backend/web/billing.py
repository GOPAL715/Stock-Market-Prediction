"""Billing routes: plan, live/sandbox checkout, portal, verified webhooks."""

import os
from collections.abc import Callable
from typing import Any

from flask import Blueprint, current_app, jsonify, request

from backend.billing import (
    PLANS,
    StripeAPIError,
    apply_webhook_event,
    create_checkout_session,
    create_portal_session,
    get_user_plan,
    parse_webhook_event,
    verify_stripe_signature,
)
from backend.web.helpers import audit, current_user_id


def create_billing_blueprint(*, store: Any, audit_fn: Callable[..., None] = audit,
                             stripe_client: Any = None,
                             webhook_secret: str = "") -> Blueprint:
    """Create the billing blueprint; ``stripe_client`` is injectable for tests."""
    bp = Blueprint("billing", __name__)

    def _client() -> Any:
        return stripe_client if stripe_client is not None else current_app.config.get("STRIPE_CLIENT")

    def _secret() -> str:
        return (current_app.config.get("STRIPE_WEBHOOK_SECRET")
                or webhook_secret or os.environ.get("STRIPE_WEBHOOK_SECRET", ""))

    @bp.get("/api/billing/plan")
    def api_billing_plan() -> Any:
        plan = get_user_plan(store, current_user_id())
        return jsonify(plan=plan, limits=PLANS[plan])

    @bp.post("/api/billing/checkout")
    def api_billing_checkout() -> Any:
        data = request.get_json(silent=True) or {}
        plan = str(data.get("plan") or "pro")
        if plan not in PLANS or plan == "free":
            return jsonify(error=f"plan must be one of {[p for p in PLANS if p != 'free']}"), 400
        if "success_url" in data or "cancel_url" in data:
            return jsonify(error="Checkout return URLs are set by the server"), 400
        try:
            checkout = create_checkout_session(
                plan, current_user_id(), request.host_url,
                client=_client(), store=store,
                price_id=current_app.config.get("STRIPE_PRICE_PRO"))
        except StripeAPIError:
            return jsonify(error="Stripe checkout unavailable"), 502
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        audit_fn("billing_checkout", f"{plan} {checkout['id']}")
        return jsonify(session=checkout), 201

    @bp.post("/api/billing/portal")
    def api_billing_portal() -> Any:
        try:
            portal = create_portal_session(store, current_user_id(),
                                           request.host_url, client=_client())
        except StripeAPIError as exc:
            msg = str(exc)
            if "not configured" in msg:
                return jsonify(error="Stripe billing is not configured"), 503
            return jsonify(error="Stripe portal unavailable"), 502
        audit_fn("billing_portal", portal["id"])
        return jsonify(portal=portal), 201

    @bp.post("/api/billing/webhook")
    def api_billing_webhook() -> Any:
        raw = request.get_data()
        sig = request.headers.get("Stripe-Signature", "")
        if not verify_stripe_signature(raw, sig, _secret()):
            return jsonify(error="Invalid Stripe signature"), 400
        ev = parse_webhook_event(raw)
        if ev is None:
            return jsonify(error="Invalid webhook payload"), 400
        result = apply_webhook_event(store, ev)
        return jsonify(received=True, **result)

    return bp

