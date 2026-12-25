import sqlite3
import tempfile
import time
import unittest
from unittest import mock

from app import create_app
from db import Store
from market import MarketEngine
from mfa import (
    generate_totp_secret,
    provisioning_uri,
    totp_code,
    verify_totp,
)


class TotpHelperTests(unittest.TestCase):
    def test_rfc_style_code_is_stable_and_verifies(self):
        secret = "JBSWY3DPEHPK3PXP"
        fixed = 1_700_000_000
        code = totp_code(secret, timestamp=fixed)
        self.assertEqual(len(code), 6)
        self.assertTrue(code.isdigit())
        self.assertEqual(totp_code(secret, timestamp=fixed), code)
        self.assertEqual(verify_totp(secret, code, timestamp=fixed), fixed // 30)
        # One step of clock skew is accepted in both directions.
        self.assertIsNotNone(verify_totp(
            secret, totp_code(secret, timestamp=fixed + 30), timestamp=fixed))
        self.assertIsNotNone(verify_totp(
            secret, totp_code(secret, timestamp=fixed - 30), timestamp=fixed))
        # Two steps away is rejected.
        self.assertIsNone(verify_totp(
            secret, totp_code(secret, timestamp=fixed + 60), timestamp=fixed))
        self.assertIsNone(verify_totp(secret, "abcdef", timestamp=fixed))

    def test_replay_last_step_rejected(self):
        secret = generate_totp_secret()
        fixed = 1_700_000_003
        step = verify_totp(secret, totp_code(secret, timestamp=fixed),
                           timestamp=fixed)
        self.assertIsNotNone(step)
        self.assertIsNone(verify_totp(
            secret, totp_code(secret, timestamp=fixed), timestamp=fixed,
            last_step=step))

    def test_provisioning_uri(self):
        uri = provisioning_uri("JBSWY3DPEHPK3PXP", "alice")
        self.assertTrue(uri.startswith("otpauth://totp/"))
        self.assertIn("secret=JBSWY3DPEHPK3PXP", uri)
        self.assertIn("issuer=Stock+Tracker", uri)


class MfaMigrationTests(unittest.TestCase):
    def test_legacy_users_table_gets_mfa_columns(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        conn = sqlite3.connect(f.name)
        conn.executescript("""
            CREATE TABLE users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            INSERT INTO users (username, password_hash) VALUES ('alice', 'x');
        """)
        conn.commit()
        conn.close()
        store = Store(f.name)
        self.assertIsNotNone(store.user_mfa(1))
        self.assertFalse(store.user_mfa(1)["enabled"])
        store.set_user_mfa_secret(1, "ciphertext")
        self.assertTrue(store.record_user_mfa_step(1, 10))
        self.assertFalse(store.record_user_mfa_step(1, 9))


class MfaApiTests(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.app = create_app(db_path=f.name, market=MarketEngine(),
                              start_live=False)
        self.client = self.app.test_client()
        res = self.client.post("/register", data={
            "username": "alice", "password": "password123"})
        self.assertEqual(res.status_code, 302)

    def _setup_and_enable(self):
        setup = self.client.post("/api/account/mfa/setup")
        self.assertEqual(setup.status_code, 200, setup.get_data(as_text=True))
        payload = setup.get_json()
        code = totp_code(payload["secret"])
        enabled = self.client.post("/api/account/mfa/enable",
                                   json={"code": code})
        self.assertEqual(enabled.status_code, 200, enabled.get_data(as_text=True))
        self.assertTrue(enabled.get_json()["enabled"])
        return payload

    def test_status_setup_enable_and_required_login(self):
        status = self.client.get("/api/account/mfa").get_json()
        self.assertEqual(status, {"enabled": False, "pending": False})
        self.assertEqual(self.client.post(
            "/api/account/mfa/enable", json={"code": "000000"}).status_code, 400)
        payload = self._setup_and_enable()
        self.assertIn("otpauth_uri", payload)
        self.assertTrue(self.client.get("/api/account/mfa").get_json()["enabled"])
        # Setup again while enabled is rejected.
        self.assertEqual(
            self.client.post("/api/account/mfa/setup").status_code, 409)

        self.client.get("/logout")
        # Password alone is not enough when MFA is enabled.
        no_code = self.client.post("/login", data={
            "username": "alice", "password": "password123"})
        self.assertEqual(no_code.status_code, 401)
        self.assertIn('name="totp"', no_code.get_data(as_text=True))
        bad = self.client.post("/login", data={
            "username": "alice", "password": "password123", "totp": "000000"})
        self.assertEqual(bad.status_code, 401)
        self.assertIn("Invalid authenticator code", bad.get_data(as_text=True))

        now = time.time()
        # Enabling consumed the current step, so log in with the next step's
        # code (accepted by the +/-1 clock-skew window).
        code = totp_code(payload["secret"], timestamp=now + 30)
        ok = self.client.post("/login", data={
            "username": "alice", "password": "password123", "totp": code})
        self.assertEqual(ok.status_code, 302, ok.get_data(as_text=True)[:200])
        self.assertEqual(self.client.get("/").status_code, 200)
        # Logout and replay the same code: replay is rejected.
        self.client.get("/logout")
        replay = self.client.post("/login", data={
            "username": "alice", "password": "password123", "totp": code})
        self.assertEqual(replay.status_code, 401)
        # A code for the following step succeeds.
        self.client.get("/logout")
        with mock.patch("mfa.time.time", return_value=now + 30):
            next_code = totp_code(payload["secret"], timestamp=now + 60)
            res = self.client.post("/login", data={
                "username": "alice", "password": "password123",
                "totp": next_code})
        self.assertEqual(res.status_code, 302, res.get_data(as_text=True)[:200])

    def test_disable_requires_password_and_valid_code(self):
        payload = self._setup_and_enable()
        code = totp_code(payload["secret"], timestamp=time.time() + 30)
        bad_pw = self.client.post("/api/account/mfa/disable", json={
            "password": "wrong-pass", "code": code})
        self.assertEqual(bad_pw.status_code, 400)
        bad_code = self.client.post("/api/account/mfa/disable", json={
            "password": "password123", "code": "000000"})
        self.assertEqual(bad_code.status_code, 400)
        ok = self.client.post("/api/account/mfa/disable", json={
            "password": "password123", "code": code})
        self.assertEqual(ok.status_code, 200, ok.get_data(as_text=True))
        self.assertFalse(self.client.get("/api/account/mfa").get_json()["enabled"])
        # Without MFA, password-only login works again.
        self.client.get("/logout")
        self.assertEqual(self.client.post("/login", data={
            "username": "alice", "password": "password123"}).status_code, 302)

    def test_account_page_has_mfa_controls(self):
        body = self.client.get("/account").get_data(as_text=True)
        for marker in ('id="mfaCard"', 'id="mfaEnableForm"',
                       'id="mfaDisableForm"', "/static/js/account.js"):
            self.assertIn(marker, body)
        response = self.client.get("/static/js/account.js")
        try:
            js = response.get_data(as_text=True)
        finally:
            response.close()
        self.assertIn("/api/account/mfa/setup", js)
        self.assertIn("/api/account/mfa/enable", js)


if __name__ == "__main__":
    unittest.main()
