"""Shared Flask helpers used by route modules."""

import functools
from collections.abc import Callable
from typing import Any

from flask import current_app, g, has_request_context, jsonify, request, session

from backend.workspaces import role_allows

from .extensions import get_extension


class WorkspaceAccessError(Exception):
    """Route-boundary workspace resolution failure (404 or 403)."""

    def __init__(self, status: int, message: str, code: str | None = None,
                 extra: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code
        self.extra = extra or {}

    def response(self) -> Any:
        payload: dict[str, Any] = {"error": self.message}
        if self.code:
            payload["code"] = self.code
        payload.update(self.extra)
        return jsonify(payload), self.status


def current_user_id() -> int:
    return getattr(g, "user_id", None) or session.get("user_id", 0)


def current_workspace_id() -> int | None:
    """Active workspace resolved at the request boundary (None outside HTTP)."""
    if not has_request_context():
        return None
    return getattr(g, "workspace_id", None)


def workspace_action_for_method(method: str | None = None) -> str:
    method = (method or request.method or "GET").upper()
    return "read" if method in {"GET", "HEAD", "OPTIONS", "TRACE"} else "edit_data"


def resolve_workspace(store: Any, user_id: int, *,
                      workspace_id: Any = None, action: str = "read") -> dict[str, Any]:
    """Resolve the active workspace and enforce membership/role.

    The explicit ``workspace_id`` (or request header/query/JSON/session value)
    wins; otherwise the caller's default personal workspace is used. Unknown
    or non-member workspaces raise 404 so tenant existence is not leaked.
    """
    requested = workspace_id
    if requested is None:
        requested = request.headers.get("X-Workspace-Id")
    if requested is None:
        requested = request.args.get("workspace_id")
    if requested is None and request.is_json:
        body = request.get_json(silent=True)
        if isinstance(body, dict):
            requested = body.get("workspace_id")
    if requested is None:
        requested = session.get("workspace_id")
    if isinstance(requested, str) and not requested.strip():
        requested = None
    if requested is None:
        ws = store.default_workspace_for(user_id)
    else:
        try:
            ws_id = int(requested)
        except (TypeError, ValueError):
            raise WorkspaceAccessError(404, "Workspace not found") from None
        ws = store.workspace(ws_id)
    if ws is None:
        raise WorkspaceAccessError(404, "Workspace not found")
    member = store.workspace_member(ws["id"], user_id)
    if member is None:
        raise WorkspaceAccessError(404, "Workspace not found")
    if not role_allows(member["role"], action):
        raise WorkspaceAccessError(
            403, "Insufficient workspace role", code="forbidden",
            extra={"role": member["role"], "required": action})
    return {"id": ws["id"], "workspace": ws, "role": member["role"],
            "member": member}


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
            from backend.billing import PLANS, get_user_plan

            store = get_extension("store") or current_app.config["STORE"]
            uid = current_user_id()
            plan = get_user_plan(store, uid)
            limits: dict[str, Any] = PLANS.get(plan, PLANS["free"])
            if kind == "alerts":
                ws_id = current_workspace_id()
                if ws_id is not None:
                    used = len(store.alerts(user_id=uid, workspace_id=ws_id))
                else:
                    used = len(store.alerts(user_id=uid))
                cap = int(limits["max_alerts"])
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

