"""Account, settings, credentials, audit, and backup routes."""

import os
from datetime import datetime
from pathlib import Path

from flask import (
    Blueprint,
    current_app,
    jsonify,
    render_template,
    request,
    send_from_directory,
    session,
)

from backend.auth import generate_api_key, hash_password, verify_password
from backend.i18n import SUPPORTED_CURRENCIES, SUPPORTED_LOCALES
from backend.mfa import (
    TOTP_DIGITS,
    TOTP_ISSUER,
    TOTP_PERIOD,
    TOTP_WINDOW,
    decrypt_totp_secret,
    encrypt_totp_secret,
    generate_totp_secret,
    provisioning_uri,
    verify_totp,
)
from backend.web.helpers import audit, current_user_id, plan_limit

SETTING_KEYS = {
    "theme": {"dark", "light"},
    "base_currency": {"USD", "INR"},
    "digest_frequency": {"immediate", "daily", "off"},
    "default_horizon": {"1", "7", "30", "90"},
    "paper_auto_alerts": {"0", "1"},
    "locale": set(SUPPORTED_LOCALES),
    "display_currency": set(SUPPORTED_CURRENCIES),
}


def create_account_blueprint(*, store, backup_writer, restore_backup,
                             flush_pending):
    """Build account routes with app-owned persistence and backup callbacks."""
    bp = Blueprint("account", __name__)

    def backups_dir():
        return Path(os.environ.get("STOCK_BACKUP_DIR", "backups"))

    @bp.get("/api/account/audit-log")
    def api_audit_log():
        try:
            limit = int(request.args.get("limit", 100))
        except ValueError:
            return jsonify(error="limit must be a number"), 400
        return jsonify(store.audit_log(current_user_id(),
                                       limit=max(1, min(limit, 500))))

    @bp.get("/api/account/audit-chain")
    def api_audit_chain():
        try:
            limit = int(request.args.get("limit", 50))
        except (TypeError, ValueError):
            return jsonify(error="limit must be an integer"), 400
        try:
            before_id = (int(request.args["before_id"])
                         if request.args.get("before_id") else None)
        except (TypeError, ValueError):
            return jsonify(error="before_id must be an integer"), 400
        return jsonify(store.audit_entries(
            current_user_id(), action=request.args.get("action") or None,
            before_id=before_id, limit=limit))

    @bp.get("/api/account/audit-chain/verify")
    def api_audit_chain_verify():
        ok, bad_id = store.verify_audit_chain()
        return jsonify(ok=ok, first_bad_id=bad_id)

    @bp.get("/account")
    def account_page():
        return render_template("account.html")

    @bp.get("/api/account/api-keys")
    def api_keys_list():
        return jsonify(store.api_keys(current_user_id()))

    @bp.post("/api/account/api-keys")
    @plan_limit("api_keys")
    def api_key_create():
        data = request.get_json(silent=True) or {}
        name = str(data.get("name", "")).strip()[:60] or "unnamed"
        plaintext, key_hash, prefix = generate_api_key()
        row = store.create_api_key(current_user_id(), name, key_hash, prefix)
        audit("api_key_created", name)
        return jsonify({**{k: row[k] for k in
                           ("id", "name", "prefix", "created_at", "last_used_at")},
                        "key": plaintext}), 201

    @bp.delete("/api/account/api-keys/<int:kid>")
    def api_key_delete(kid):
        mine = {k["id"] for k in store.api_keys(current_user_id())}
        if kid not in mine:
            return jsonify(error="Unknown API key"), 404
        store.delete_api_key(kid, current_user_id())
        audit("api_key_revoked", str(kid))
        return jsonify(id=kid, removed=True)

    @bp.post("/api/account/api-keys/<int:kid>/rotate")
    def api_key_rotate(kid):
        old = next((k for k in store.api_keys(current_user_id())
                    if k["id"] == kid), None)
        if old is None:
            return jsonify(error="Unknown API key"), 404
        plaintext, key_hash, prefix = generate_api_key()
        row = store.create_api_key(current_user_id(), old["name"], key_hash, prefix)
        store.delete_api_key(kid, current_user_id())
        audit("api_key_rotated", f"{kid}->{row['id']}")
        return jsonify({**{k: row[k] for k in
                           ("id", "name", "prefix", "created_at", "last_used_at")},
                        "key": plaintext, "rotated_from": kid}), 201

    @bp.get("/api/account/settings")
    def api_settings_get():
        return jsonify(store.settings(current_user_id()))

    @bp.put("/api/account/settings")
    def api_settings_put():
        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict) or not data:
            return jsonify(error="JSON object of settings expected"), 400
        for key, value in data.items():
            if key == "webhook_url":
                value = str(value)
                if value and not value.startswith(("http://", "https://")):
                    return jsonify(error=("webhook_url must start with "
                                          "http:// or https://")), 400
                continue
            if key == "webhook_secret":
                if len(str(value)) > 128:
                    return jsonify(error="webhook_secret max 128 chars"), 400
                continue
            if key == "paper_qty":
                try:
                    quantity = float(value)
                except (TypeError, ValueError):
                    return jsonify(error="paper_qty must be a number"), 400
                if not 0 < quantity <= 10000:
                    return jsonify(error="paper_qty must be between 0 and 10000"), 400
                continue
            if key not in SETTING_KEYS:
                return jsonify(error=f"Unknown setting: {key}"), 400
            if str(value) not in SETTING_KEYS[key]:
                return jsonify(error=f"Invalid value for {key}: {value}"), 400
        uid = current_user_id()
        for key, value in data.items():
            store.set_setting(uid, key, value)
        if data.get("digest_frequency") == "immediate":
            flush_pending(uid)
        audit("settings_changed", ",".join(sorted(data)))
        return jsonify(store.settings(uid))

    @bp.get("/settings")
    def settings_page():
        return render_template("settings.html")

    @bp.post("/api/account/password")
    def api_password_change():
        data = request.get_json(silent=True) or {}
        uid = current_user_id()
        user = (store.get_user_by_name(session.get("username", ""))
                if "user_id" in session else store.get_user(uid))
        if user is None:
            return jsonify(error="Login required"), 401
        if not verify_password(str(data.get("current_password", "")),
                               user["password_hash"]):
            return jsonify(error="Current password is incorrect"), 400
        new = str(data.get("new_password", ""))
        if len(new) < 8:
            return jsonify(error="New password must be at least 8 characters"), 400
        store.set_password(uid, hash_password(new))
        session["sv"] = store.bump_session_version(uid)
        audit("password_changed")
        return jsonify(ok=True)

    @bp.post("/api/account/revoke-sessions")
    def api_revoke_sessions():
        uid = current_user_id()
        if not uid:
            return jsonify(error="Login required"), 401
        session["sv"] = store.bump_session_version(uid)
        audit("sessions_revoked")
        return jsonify(ok=True)

    @bp.get("/api/account/mfa")
    def api_mfa_status():
        uid = current_user_id()
        user = store.get_user(uid)
        if user is None:
            return jsonify(error="Login required"), 401
        state = store.user_mfa(uid) or {}
        return jsonify(
            enabled=bool(state.get("enabled")),
            pending=bool(state.get("secret_enc") and not state.get("enabled")),
        )

    @bp.post("/api/account/mfa/setup")
    def api_mfa_setup():
        uid = current_user_id()
        user = store.get_user(uid)
        if user is None:
            return jsonify(error="Login required"), 401
        state = store.user_mfa(uid) or {}
        if state.get("enabled"):
            return jsonify(error="MFA is already enabled; disable it first"), 409
        secret = generate_totp_secret()
        store.set_user_mfa_secret(
            uid, encrypt_totp_secret(secret, current_app.secret_key))
        audit("mfa_setup_started")
        return jsonify(
            secret=secret,
            otpauth_uri=provisioning_uri(secret, user["username"]),
            digits=TOTP_DIGITS,
            period=TOTP_PERIOD,
            issuer=TOTP_ISSUER,
        )

    @bp.post("/api/account/mfa/enable")
    def api_mfa_enable():
        uid = current_user_id()
        if store.get_user(uid) is None:
            return jsonify(error="Login required"), 401
        data = request.get_json(silent=True) or {}
        state = store.user_mfa(uid) or {}
        if state.get("enabled"):
            return jsonify(error="MFA is already enabled"), 400
        secret = decrypt_totp_secret(state.get("secret_enc"),
                                     current_app.secret_key)
        if not secret:
            return jsonify(error="MFA setup has not been started"), 400
        step = verify_totp(secret, data.get("code"), window=TOTP_WINDOW)
        if step is None:
            return jsonify(error="Invalid authenticator code"), 400
        store.enable_user_mfa(uid, step)
        audit("mfa_enabled")
        return jsonify(ok=True, enabled=True)

    @bp.post("/api/account/mfa/disable")
    def api_mfa_disable():
        uid = current_user_id()
        user = store.get_user(uid)
        if user is None:
            return jsonify(error="Login required"), 401
        data = request.get_json(silent=True) or {}
        full = store.get_user_by_name(user["username"])
        if not full or not verify_password(
                str(data.get("password", "")), full["password_hash"]):
            return jsonify(error="Password is incorrect"), 400
        state = store.user_mfa(uid) or {}
        if not state.get("enabled"):
            return jsonify(error="MFA is not enabled"), 400
        secret = decrypt_totp_secret(state.get("secret_enc"),
                                     current_app.secret_key)
        if not secret or verify_totp(secret, data.get("code"),
                                     window=TOTP_WINDOW) is None:
            return jsonify(error="Invalid authenticator code"), 400
        store.disable_user_mfa(uid)
        audit("mfa_disabled")
        return jsonify(ok=True, enabled=False)

    @bp.delete("/api/account")
    def api_account_delete():
        data = request.get_json(silent=True) or {}
        uid = current_user_id()
        user = store.get_user(uid)
        if user is None:
            return jsonify(error="Login required"), 401
        full = store.get_user_by_name(user["username"])
        if not verify_password(str(data.get("password", "")),
                               full["password_hash"]):
            return jsonify(error="Password is incorrect"), 400
        store.delete_user(uid)
        session.clear()
        return jsonify(deleted=True)

    @bp.get("/api/backups")
    def api_backups_list():
        outdir = backups_dir()
        files = (sorted(outdir.glob("stock-*.db"), key=lambda p: p.stat().st_mtime,
                        reverse=True) if outdir.exists() else [])
        return jsonify([{
            "name": p.name, "size_bytes": p.stat().st_size,
            "created_at": datetime.fromtimestamp(p.stat().st_mtime).isoformat(
                timespec="seconds"),
        } for p in files])

    @bp.post("/api/backups")
    def api_backups_create():
        try:
            dest = backup_writer()
        except Exception as exc:
            return jsonify(error=f"Backup failed: {exc}"), 500
        st = dest.stat()
        audit("backup_created", dest.name)
        return jsonify(name=dest.name, size_bytes=st.st_size,
                       created_at=datetime.fromtimestamp(
                           st.st_mtime).isoformat(timespec="seconds")), 201

    @bp.get("/api/backups/<name>")
    def api_backups_download(name):
        outdir = backups_dir()
        if (Path(name).name != name or not name.startswith("stock-")
                or not name.endswith(".db") or not (outdir / name).exists()):
            return jsonify(error="Unknown backup"), 404
        return send_from_directory(outdir, name, as_attachment=True)

    @bp.post("/api/backups/restore")
    def api_backup_restore():
        data = request.get_json(silent=True) or {}
        name = str(data.get("name", ""))
        outdir = backups_dir()
        src = outdir / name
        if (Path(name).name != name or not name.startswith("stock-")
                or not name.endswith(".db") or not src.exists()):
            return jsonify(error="Unknown backup"), 404
        try:
            safety = restore_backup(src, name)
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        except RuntimeError as exc:
            return jsonify(error=str(exc)), 409
        return jsonify(restored=name, safety_backup=safety.name)

    @bp.post("/api/backups/restore/upload")
    def api_backup_restore_upload():
        upload = request.files.get("file")
        if upload is None or not upload.filename:
            return jsonify(error="file field is required"), 400
        data = upload.read()
        if len(data) > 50 * 1024 * 1024:
            return jsonify(error="Backup file too large (max 50MB)"), 413
        outdir = backups_dir()
        outdir.mkdir(parents=True, exist_ok=True)
        stored = outdir / f"stock-upload-{datetime.now():%Y%m%d-%H%M%S-%f}.db"
        stored.write_bytes(data)
        try:
            safety = restore_backup(stored, stored.name)
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        except RuntimeError as exc:
            return jsonify(error=str(exc)), 409
        return jsonify(restored=stored.name, safety_backup=safety.name)

    return bp

