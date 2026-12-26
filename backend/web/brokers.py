"""BYOK broker credential, quote, and Upstox routes."""

import hmac
import os
import secrets
import threading
import time
from datetime import UTC, datetime

from flask import Blueprint, current_app, g, jsonify, redirect, request, session, url_for

from backend.web.helpers import current_user_id


def create_brokers_blueprint(*, store, market, broker_fetcher, broker_creds,
                             broker_list, stop_stream, stream_states,
                             publish_event):
    """Build the broker API blueprint with app-owned storage and transports."""
    bp = Blueprint("brokers", __name__)

    def _oauth_config():
        return (
            current_app.config.get("UPSTOX_CLIENT_ID") or os.environ.get("UPSTOX_CLIENT_ID"),
            current_app.config.get("UPSTOX_CLIENT_SECRET") or os.environ.get("UPSTOX_CLIENT_SECRET"),
            current_app.config.get("UPSTOX_REDIRECT_URI") or os.environ.get("UPSTOX_REDIRECT_URI")
            or url_for("brokers.api_upstox_callback", _external=True),
        )

    def _upstox_error(exc):
        from backend.brokerdata import BrokerAuthError, BrokerInputError

        status = 400 if isinstance(exc, BrokerInputError) else (
            401 if isinstance(exc, BrokerAuthError) else 502)
        return jsonify(error=str(exc)), status

    def _upstox_call_json(fn):
        from backend.brokerdata import BrokerError

        try:
            creds = broker_creds(current_user_id(), "upstox")
            return jsonify(**fn(creds))
        except BrokerError as exc:
            return _upstox_error(exc)
        except Exception:
            return jsonify(error="Upstox request failed"), 502

    @bp.get("/api/broker-credentials")
    def api_broker_credentials():
        return jsonify(broker_list(current_user_id()))

    @bp.put("/api/broker-credentials")
    def api_broker_credential_save():
        from backend.brokerdata import PROVIDERS, encrypt_secret

        data = request.get_json(silent=True) or {}
        provider = str(data.get("provider", "")).lower()
        if provider not in PROVIDERS:
            return jsonify(error="provider must be one of " + ", ".join(PROVIDERS)), 400
        sec_ids = data.get("security_ids")
        if sec_ids is not None and not isinstance(sec_ids, dict):
            return jsonify(error="security_ids must be an object map"), 400
        if provider == "upstox":
            if not isinstance(data.get("access_token"), str) or not data["access_token"].strip():
                return jsonify(error="Upstox access token is required"), 400
            stop_stream(current_user_id())
        row = store.save_broker_cred(
            current_user_id(), provider,
            encrypt_secret(data.get("api_key") or "", current_app.secret_key),
            encrypt_secret(data.get("access_token") or "", current_app.secret_key),
            client_id=str(data.get("client_id") or ""),
            extra={"security_ids": sec_ids or {}})
        return jsonify(provider=row["provider"], configured=True)

    @bp.delete("/api/broker-credentials/<provider>")
    def api_broker_credential_delete(provider):
        if provider.lower() == "upstox":
            stop_stream(current_user_id())
        store.delete_broker_cred(current_user_id(), provider.lower())
        return jsonify(provider=provider.lower(), removed=True)

    @bp.get("/api/broker-quote")
    def api_broker_quote():
        from backend.brokerdata import DEFAULT_TEST_SYMBOL, BrokerError, fetch_quote

        provider = (request.args.get("provider") or "").lower()
        symbol = (request.args.get("symbol") or "").upper()
        if not provider:
            configured = [r["provider"] for r in broker_list(current_user_id())
                          if r["configured"]]
            if not configured:
                return jsonify(configured=False)
            provider = configured[0]
        if not symbol:
            symbol = DEFAULT_TEST_SYMBOL.get(provider, "AAPL")
        if not market.has(symbol):
            return jsonify(error="Unknown symbol"), 404
        try:
            creds = broker_creds(current_user_id(), provider)
            fetcher = broker_fetcher or fetch_quote
            q = fetcher(provider, symbol, creds,
                        currency=market.get(symbol)["currency"])
        except BrokerError as exc:
            return jsonify(error=str(exc)), 502
        except Exception:
            return jsonify(error="Broker quote request failed"), 502
        return jsonify(configured=True, **q)

    @bp.post("/api/broker-credentials/test")
    def api_broker_credential_test():
        from backend.brokerdata import DEFAULT_TEST_SYMBOL, BrokerError, fetch_quote

        data = request.get_json(silent=True) or {}
        provider = str(data.get("provider", "")).lower()
        symbol = str(data.get("symbol", "")).upper() or DEFAULT_TEST_SYMBOL.get(provider, "AAPL")
        if not market.has(symbol):
            return jsonify(error="Unknown symbol"), 400
        try:
            creds = broker_creds(current_user_id(), provider)
            fetcher = broker_fetcher or fetch_quote
            q = fetcher(provider, symbol, creds,
                        currency=market.get(symbol)["currency"])
        except BrokerError as exc:
            return jsonify(error=str(exc)), 502
        except Exception:
            return jsonify(error="Broker quote request failed"), 502
        return jsonify(ok=True, **q)

    @bp.get("/api/brokers/upstox/connect")
    def api_upstox_connect():
        from backend.brokerdata import BrokerError, upstox_authorization_url

        client_id, client_secret, redirect_uri = _oauth_config()
        if not client_id or not client_secret:
            return jsonify(error="Upstox OAuth is not configured on the server"), 503
        if getattr(g, "api_key_id", None):
            return jsonify(error="Use a signed-in browser session for OAuth"), 400
        state = secrets.token_urlsafe(24)
        session["upstox_oauth_state"] = {"nonce": state, "uid": current_user_id(),
                                         "created": time.time(), "redirect_uri": redirect_uri}
        try:
            return jsonify(url=upstox_authorization_url(client_id, redirect_uri, state))
        except BrokerError as exc:
            return jsonify(error=str(exc)), 503

    @bp.get("/api/brokers/upstox/callback")
    def api_upstox_callback():
        from backend.brokerdata import BrokerError, encrypt_secret, exchange_upstox_code, upstox_token_expiry

        state = request.args.get("state")
        saved = session.pop("upstox_oauth_state", None)
        if (not isinstance(saved, dict) or not state
                or not hmac.compare_digest(state, saved["nonce"])
                or saved["uid"] != current_user_id()
                or not 0 <= time.time() - saved["created"] <= 600):
            return jsonify(error="invalid or expired OAuth state; reconnect in Settings"), 400
        if request.args.get("error") or not request.args.get("code"):
            return redirect(url_for("account.settings_page", upstox="cancelled"))
        client_id, client_secret, _ = _oauth_config()
        try:
            token = exchange_upstox_code(request.args["code"], client_id, client_secret,
                                         saved["redirect_uri"])
            stop_stream(current_user_id())
            store.save_broker_cred(current_user_id(), "upstox", "",
                                   encrypt_secret(token["access_token"], current_app.secret_key),
                                   extra={"expires_at": upstox_token_expiry()})
        except BrokerError:
            return redirect(url_for("account.settings_page", upstox="failed"))
        return redirect(url_for("account.settings_page", upstox="connected"))

    @bp.get("/api/brokers/upstox/status")
    def api_upstox_status():
        from backend.brokerdata import decrypt_secret

        row = store.broker_cred(current_user_id(), "upstox")
        expires = ((row or {}).get("extra") or {}).get("expires_at")
        expired = False
        if expires:
            try:
                from zoneinfo import ZoneInfo
                expired = datetime.fromisoformat(expires) <= datetime.now(ZoneInfo("Asia/Kolkata"))
            except (TypeError, ValueError):
                expires = None
        connected = bool(row and decrypt_secret(row.get("access_token_enc"), current_app.secret_key)
                         and not expired)
        client_id, client_secret, _ = _oauth_config()
        return jsonify(provider="upstox", connected=connected, configured=bool(row),
                       oauth_available=bool(client_id and client_secret), expired=expired,
                       updated_at=(row or {}).get("updated_at"), expires_at=expires)

    @bp.post("/api/brokers/upstox/disconnect")
    def api_upstox_disconnect():
        stop_stream(current_user_id())
        session.pop("upstox_oauth_state", None)
        store.delete_broker_cred(current_user_id(), "upstox")
        return jsonify(provider="upstox", connected=False)

    @bp.get("/api/brokers/upstox/profile")
    def api_upstox_profile():
        from backend.brokerdata import fetch_upstox_profile
        return _upstox_call_json(fetch_upstox_profile)

    @bp.get("/api/brokers/upstox/holdings")
    def api_upstox_holdings():
        from backend.brokerdata import fetch_upstox_holdings
        return _upstox_call_json(fetch_upstox_holdings)

    @bp.get("/api/brokers/upstox/positions")
    def api_upstox_positions():
        from backend.brokerdata import fetch_upstox_positions
        return _upstox_call_json(fetch_upstox_positions)

    @bp.get("/api/brokers/upstox/orders")
    def api_upstox_orders():
        from backend.brokerdata import fetch_upstox_orders
        return _upstox_call_json(fetch_upstox_orders)

    @bp.get("/api/brokers/upstox/candles")
    def api_upstox_candles():
        from backend.brokerdata import fetch_upstox_candles, resolve_upstox_key

        instrument = request.args.get("instrument_key") or request.args.get("symbol")
        if not instrument:
            return jsonify(error="instrument_key or symbol is required"), 400

        def candles(creds):
            key = resolve_upstox_key(instrument, creds)
            return fetch_upstox_candles(
                key, interval=request.args.get("interval", "1minute"),
                to_date=request.args.get("to"), from_date=request.args.get("from"),
                access_token=creds["access_token"], intraday=request.args.get("intraday") == "1")

        return _upstox_call_json(candles)

    @bp.post("/api/brokers/upstox/stream")
    def api_upstox_stream_start():
        from backend.brokerdata import BrokerError, UpstoxStream, resolve_upstox_key

        data = request.get_json(silent=True) or {}
        symbols = data.get("symbols") or []
        if not isinstance(symbols, list) or not symbols or len(symbols) > 100:
            return jsonify(error="symbols must be a non-empty list of at most 100 items"), 400
        if any(not isinstance(x, str) or not x.strip() for x in symbols):
            return jsonify(error="symbols must contain non-empty strings"), 400
        uid = current_user_id()
        try:
            creds = broker_creds(uid, "upstox")
            keys = list(dict.fromkeys(resolve_upstox_key(x, creds) for x in symbols))
            stop_stream(uid)
            state = {"symbols": keys, "connected": False, "running": True,
                     "last_message_at": None, "last_error": None, "latest": {}}

            def on_message(payload):
                if stream_states.get(uid) is not state:
                    return
                state["connected"] = True
                state["last_message_at"] = datetime.now(UTC).isoformat()
                state["latest"] = payload if isinstance(payload, dict) else {"raw": str(payload)}
                publish_event({"type": "upstox_quote", "provider": "upstox",
                               "data": state["latest"]}, user_id=uid)

            def on_error(_error):
                state["connected"] = False
                state["last_error"] = "Upstox stream interrupted; reconnecting"

            def on_close(*_args):
                state["connected"] = False

            state["attempts"] = 0
            state["backoff_s"] = 0.0
            state["reconnecting"] = False

            def make_stream():
                return UpstoxStream(creds["access_token"], on_message,
                                    on_error, on_close)

            stream = make_stream()
            state["stream"] = stream
            stream_states[uid] = state

            from backend.feed import backoff_delay
            max_retries = int(os.environ.get("STOCK_FEED_MAX_RETRIES", "10"))

            def run_stream():
                attempts = 0
                while stream_states.get(uid) is state and state["running"]:
                    try:
                        current_stream = state.get("stream") or make_stream()
                        current_stream.start(keys)
                    except Exception as exc:  # noqa: BLE001 - background provider boundary
                        on_error(exc)
                    if stream_states.get(uid) is not state or not state["running"]:
                        break
                    attempts += 1
                    state["attempts"] = attempts
                    if attempts > max_retries:
                        state["reconnecting"] = False
                        break
                    delay = backoff_delay(attempts)
                    state["backoff_s"] = round(delay, 3)
                    state["reconnecting"] = True
                    deadline = time.monotonic() + delay
                    while stream_states.get(uid) is state and time.monotonic() < deadline:
                        time.sleep(min(0.2, max(0.0, deadline - time.monotonic())))
                    if stream_states.get(uid) is state and state["running"]:
                        state["stream"] = make_stream()

            threading.Thread(target=run_stream, daemon=True).start()
            return jsonify(started=True, symbols=keys)
        except BrokerError as exc:
            return _upstox_error(exc)
        except Exception:
            return jsonify(error="Upstox stream could not start"), 502

    @bp.get("/api/brokers/upstox/stream")
    def api_upstox_stream_status():
        state = stream_states.get(current_user_id())
        if not state:
            return jsonify(running=False, connected=False, symbols=[])
        from backend.feed import feed_stale
        return jsonify(running=state["running"], connected=state["connected"],
                       symbols=state["symbols"],
                       last_message_at=state["last_message_at"],
                       last_error=state["last_error"], latest=state["latest"],
                       stale=feed_stale(state.get("last_message_at"),
                                        float(os.environ.get("STOCK_FEED_STALE_S", "30"))),
                       reconnecting=bool(state.get("reconnecting")),
                       attempts=int(state.get("attempts") or 0),
                       backoff_s=float(state.get("backoff_s") or 0.0))

    @bp.delete("/api/brokers/upstox/stream")
    def api_upstox_stream_stop():
        stop_stream(current_user_id())
        return jsonify(stopped=True)

    return bp

