"""External OAuth/OIDC login and account-linking routes (issue #156)."""

import re
import secrets
import time
from collections.abc import Callable
from typing import Any

from flask import Blueprint, current_app, jsonify, redirect, request, session

from backend.oidc import STATE_TTL_S, OIDCError, generate_pkce
from backend.web.helpers import audit, current_user_id

USERNAME_RE = re.compile(r"[A-Za-z0-9_]{3,32}")


def create_oauth_blueprint(*, store: Any, providers: dict[str, Any],
                           start_session: Callable[[Any], None],
                           safe_next: Callable[[Any], str]) -> Blueprint:
    """Create the OIDC blueprint from configured providers and app hooks.

    ``providers`` maps provider name -> ``OIDCClient``. ``start_session(user)``
    and ``safe_next(path)`` are the app factory's session/redirect helpers.
    """
    bp = Blueprint("oauth", __name__)

    def _client(provider: Any) -> Any:
        return providers.get(str(provider or "").lower())

    def _config(provider: Any) -> Any:
        client = _client(provider)
        return client.config if client else None

    @bp.get("/api/oauth/providers")
    def oauth_providers() -> Any:
        return jsonify(providers=[{
            "name": name,
            "url": f"/oauth/{name}/login",
            "auto_register": bool(client.config.auto_register),
        } for name, client in sorted(providers.items())])

    @bp.get("/oauth/<provider>/login")
    def oauth_login(provider: str) -> Any:
        client = _client(provider)
        if client is None:
            return jsonify(error="Unknown OAuth provider"), 404
        nxt = safe_next(request.args.get("next") or "/")
        state = secrets.token_urlsafe(24)
        nonce = secrets.token_urlsafe(24)
        verifier, challenge = generate_pkce()
        session["oauth_pending"] = {
            "provider": client.config.name, "state": state, "nonce": nonce,
            "verifier": verifier, "next": nxt, "at": time.time(),
        }
        try:
            url = client.authorization_url(state, nonce, code_challenge=challenge)
        except Exception as exc:
            session.pop("oauth_pending", None)
            current_app.logger.warning("OIDC discovery failed for %s: %s",
                                       client.config.name, type(exc).__name__)
            return jsonify(error="OAuth provider unavailable"), 502
        return redirect(url)

    @bp.get("/oauth/<provider>/callback")
    def oauth_callback(provider: str) -> Any:
        client = _client(provider)
        if client is None:
            return jsonify(error="Unknown OAuth provider"), 404
        pending = session.pop("oauth_pending", None)
        if not isinstance(pending, dict) or pending.get("provider") != client.config.name:
            return jsonify(error="Invalid OAuth state"), 400
        if time.time() - float(pending.get("at") or 0) > STATE_TTL_S:
            return jsonify(error="OAuth state expired"), 400
        state = str(pending.get("state") or "")
        nonce = str(pending.get("nonce") or "")
        if not state or not secrets.compare_digest(
                str(request.args.get("state") or ""), state):
            return jsonify(error="Invalid OAuth state"), 400
        if request.args.get("error"):
            return redirect("/login?error=oauth_denied")
        code = str(request.args.get("code") or "")
        if not code:
            return jsonify(error="Missing authorization code"), 400
        try:
            tokens = client.exchange_code(code, code_verifier=pending.get("verifier"))
            claims = client.verify_id_token(tokens.get("id_token"), nonce)
            info = client.userinfo(tokens.get("access_token") or "")
        except OIDCError as exc:
            current_app.logger.warning("OIDC callback failed for %s: %s",
                                       client.config.name, str(exc))
            return jsonify(error="OAuth verification failed"), 401
        except Exception as exc:
            current_app.logger.warning("OIDC transport failed for %s: %s",
                                       client.config.name, type(exc).__name__)
            return jsonify(error="OAuth provider unavailable"), 502

        sub = str(claims.get("sub") or "")
        if not sub:
            return jsonify(error="OAuth identity missing subject"), 401
        email = str(claims.get("email") or info.get("email") or "")[:200]
        name = client.config.name
        linked = store.oauth_account(name, sub)
        active_uid = current_user_id()
        if active_uid:
            if linked and int(linked["user_id"]) != int(active_uid):
                return jsonify(error="Identity already linked to another account"), 409
            if not linked:
                store.link_oauth_account(name, sub, active_uid, email)
                audit("oauth_link", f"{name}:{sub[:24]}")
            user = store.get_user(active_uid)
        elif linked:
            user = store.get_user(linked["user_id"])
            if user is None:
                return jsonify(error="Linked user not found"), 404
            audit("login", f"oauth:{name}")
        elif client.config.auto_register:
            uid = _create_linked_user(store, name, sub, email)
            user = store.get_user(uid)
            audit("register", f"oauth:{name}")
        else:
            return redirect("/login?error=account_not_linked")
        if user is None:
            return jsonify(error="Account unavailable"), 404
        start_session(user)
        return redirect(safe_next(pending.get("next")))

    @bp.get("/api/account/oauth-links")
    def oauth_links() -> Any:
        uid = current_user_id()
        return jsonify(links=store.oauth_accounts_for_user(uid))

    @bp.delete("/api/account/oauth-links/<provider>")
    def oauth_unlink(provider: str) -> Any:
        name = str(provider or "").lower()
        if name not in providers:
            return jsonify(error="Unknown OAuth provider"), 404
        uid = current_user_id()
        removed = store.unlink_oauth_account(name, uid)
        if removed:
            audit("oauth_unlink", name)
        return jsonify(removed=removed, provider=name)

    return bp


def _create_linked_user(store: Any, provider: str, sub: str,
                        email: str = "") -> int:
    """Create a local user for a new external identity with an unusable password."""
    from backend.auth import hash_password

    base = re.sub(r"[^A-Za-z0-9_]", "_", (email.split("@")[0] if email else ""))[:20]
    base = base.lstrip("_") or f"{provider}_user"
    if len(base) < 3:
        base = (base + "___")[:3]
    candidate = base
    suffix = 1
    while store.get_user_by_name(candidate):
        tail = f"_{suffix}"
        candidate = base[:32 - len(tail)] + tail
        suffix += 1
        if suffix > 1000:
            candidate = f"{base[:20]}_{secrets.token_hex(4)}"
            break
    uid = store.create_user(candidate, hash_password(secrets.token_urlsafe(48)))
    store.link_oauth_account(provider, sub, uid, email)
    return uid

