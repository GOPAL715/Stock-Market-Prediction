"""Shared Flask helpers used by route modules."""

import functools
from collections.abc import Callable
from typing import Any

from flask import current_app, g, jsonify, session

from .extensions import get_extension


def current_user_id() -> int:
    return getattr(g, "user_id", None) or session.get("user_id", 0)


def audit(action: str, detail: str = "", target: str = "",
          before: Any = None, after: Any = None) -> None:
    """Record both the legacy audit event and the tamper-evident entry."""
    store = get_extension("store") or current_app.config["STORE"]
    try:
        store.log_action(current_user_id(), action, detail)
    except Exception:
        pass
    try:
        store.audit_append(
            current_user_id(),
            session.get("username") or "user",
            action,
            target=target,
            before=before,
            after=after,
            payload={"detail": str(detail)[:500]},
        )
    except Exception:
        # Auditing must never block the request it is recording.
        current_app.logger.warning("audit chain append failed for %s", action,
                                   exc_info=True)


def plan_limit(kind: str) -> Callable[[Callable], Callable]:
    """Server-side plan gate: over-limit alert/key creation -> 402."""
    def deco(fn: Callable) -> Callable:
        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            from billing import PLANS, get_user_plan

            store = get_extension("store") or current_app.config["STORE"]
            uid = current_user_id()
            plan = get_user_plan(store, uid)
            limits: dict[str, Any] = PLANS.get(plan, PLANS["free"])
            if kind == "alerts":
                used, cap = len(store.alerts(user_id=uid)), int(limits["max_alerts"])
            elif kind == "api_keys":
                used, cap = len(store.api_keys(uid)), int(limits["max_api_keys"])
            else:
                used, cap = 0, 0
            if used >= cap:
                return jsonify(
                    error=f"{plan} plan limit reached ({kind}: {cap})",
                    code="plan_limit",
                    plan=plan,
                    limit=cap,
                    used=used,
                    upgrade_url="/api/billing/checkout",
                ), 402
            return fn(*args, **kwargs)

        return wrapper

    return deco


def paper_prices(symbols: list[str] | set[str]) -> dict[str, dict[str, Any]]:
    """Return current prices for the supplied symbols from the app market."""
    market = get_extension("market") or current_app.config["MARKET"]
    out: dict[str, dict[str, Any]] = {}
    for symbol in symbols:
        quote = market.get(symbol)
        if quote:
            out[symbol] = {"price": quote["price"], "currency": quote["currency"]}
    return out
