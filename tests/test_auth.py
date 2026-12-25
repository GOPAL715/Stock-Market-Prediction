import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from app import create_app
from auth import hash_password, verify_password
from db import Store
from market import MarketEngine


class TestAuthHelpers(unittest.TestCase):
    def test_hash_roundtrip(self):
        stored = hash_password("correct horse")
        self.assertTrue(verify_password("correct horse", stored))
        self.assertFalse(verify_password("wrong", stored))
        self.assertFalse(verify_password("correct horse", "garbage"))


class TestLegacyMigration(unittest.TestCase):
    def test_pre_auth_db_upgraded_in_place(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        conn = sqlite3.connect(f.name)
        conn.executescript("""
            CREATE TABLE watchlist (symbol TEXT PRIMARY KEY,
                added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
            INSERT INTO watchlist (symbol) VALUES ('AAPL');
            CREATE TABLE holdings (symbol TEXT PRIMARY KEY, qty REAL, avg_buy_price REAL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
            INSERT INTO holdings VALUES ('AAPL', 3, 100, CURRENT_TIMESTAMP);
        """)
        conn.commit(); conn.close()
        store = Store(f.name)  # migrates on open
        self.assertEqual(store.watchlist(user_id=0), ["AAPL"])
        self.assertEqual(store.holdings(user_id=0)[0]["qty"], 3)
        store.watchlist_add("AAPL", user_id=2)  # same symbol, different user: OK now
        self.assertEqual(store.watchlist(user_id=2), ["AAPL"])


class TestAuthFlow(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.app = create_app(db_path=f.name, market=MarketEngine(), start_live=False)
        self.client = self.app.test_client()

    def register(self, username="alice", password="password123"):
        return self.client.post("/register", data={"username": username, "password": password})

    def test_unauthenticated_blocked(self):
        self.assertEqual(self.client.get("/").status_code, 302)
        self.assertEqual(self.client.get("/api/stocks").status_code, 401)
        self.assertEqual(self.client.get("/login").status_code, 200)
        self.assertEqual(self.client.get("/register").status_code, 200)
        self.assertEqual(self.client.get("/api/health").status_code, 200)  # public

    def test_register_login_logout(self):
        self.assertEqual(self.register().status_code, 302)
        self.assertEqual(self.client.get("/").status_code, 200)
        self.client.get("/logout")
        self.assertEqual(self.client.get("/api/stocks").status_code, 401)
        bad = self.client.post("/login", data={"username": "alice", "password": "nope-nope"})
        self.assertEqual(bad.status_code, 401)
        ok = self.client.post("/login", data={"username": "alice", "password": "password123"})
        self.assertEqual(ok.status_code, 302)
        self.assertEqual(self.client.get("/").status_code, 200)

    def test_login_rate_limit(self):
        self.register()
        self.client.get("/logout")
        for _ in range(5):
            res = self.client.post("/login", data={"username": "alice", "password": "wrong-pass"})
            self.assertEqual(res.status_code, 401)
        # Locked now: even the correct password is refused.
        res = self.client.post("/login", data={"username": "alice", "password": "password123"})
        self.assertEqual(res.status_code, 429)
        # A different username from the same IP is unaffected.
        res = self.client.post("/login", data={"username": "bob", "password": "wrong-pass"})
        self.assertEqual(res.status_code, 401)

    def test_register_validation(self):
        self.assertEqual(self.register(username="ab").status_code, 400)
        self.assertEqual(self.register(password="short").status_code, 400)
        self.register()
        self.client.get("/logout")
        self.assertEqual(self.register().status_code, 400)  # duplicate username

    def test_per_user_isolation(self):
        self.register()
        self.client.post("/api/watchlist", json={"symbol": "AAPL"})
        self.client.post("/api/portfolio", json={"symbol": "AAPL", "qty": 4, "buy_price": 100})
        price = self.client.get("/api/stocks/NVDA").get_json()["price"]
        self.client.post("/api/alerts", json={
            "symbol": "NVDA", "condition": "above", "target_price": price * 2})
        # Other user's alert must not be patchable/deletable by bob.
        alice_alert_id = self.client.get("/api/alerts").get_json()[0]["id"]
        self.client.get("/logout")

        self.register(username="bob", password="password456")
        self.assertEqual(self.client.get("/api/watchlist").get_json(), [])
        self.assertEqual(self.client.get("/api/portfolio").get_json()["holdings"], [])
        self.assertEqual(self.client.get("/api/alerts").get_json(), [])
        self.assertEqual(self.client.patch(
            f"/api/alerts/{alice_alert_id}", json={"active": True}).status_code, 404)
        self.assertEqual(self.client.delete(
            f"/api/alerts/{alice_alert_id}").status_code, 404)

    def test_global_search_present(self):
        body = self.client.get("/login").get_data(as_text=True)
        self.assertIn('id="globalSearch"', body)
        self.assertIn('id="globalSymbols"', body)
        self.assertIn("js/search.js", body)  # includes keyboard shortcuts

    def test_theme_toggle_present(self):
        body = self.client.get("/login").get_data(as_text=True)
        self.assertIn('id="themeToggle"', body)
        self.assertIn("js/theme.js", body)

    def test_accessibility_basics(self):
        body = self.client.get("/login").get_data(as_text=True)
        self.assertIn('class="skip-link"', body)
        self.assertIn('id="main"', body)
        self.register()
        stock = self.client.get("/stock/AAPL").get_data(as_text=True)
        self.assertIn('aria-label="Price chart"', stock)
        self.assertIn('aria-label="RSI indicator chart"', stock)

    def test_security_headers(self):
        resp = self.client.get("/login")
        self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(resp.headers.get("X-Frame-Options"), "DENY")
        csp = resp.headers.get("Content-Security-Policy", "")
        for directive in (
            "default-src 'self'", "script-src 'self'", "style-src 'self'",
            "connect-src 'self'", "object-src 'none'", "base-uri 'self'",
            "form-action 'self'", "frame-ancestors 'none'",
        ):
            self.assertIn(directive, csp)
        self.assertNotIn("unsafe-inline", csp)
        self.assertNotIn("unsafe-eval", csp)

    def test_pages_have_no_inline_scripts_or_styles(self):
        """CSP is strict: templates/JS must not emit inline script or style."""
        import re
        from pathlib import Path

        root = Path(__file__).resolve().parent.parent
        files = list((root / "templates").glob("*.html"))
        files += list((root / "static" / "js").glob("*.js"))
        offenders = []
        for path in files:
            source = path.read_text(encoding="utf-8")
            if re.search(r"<script(?![^>]*\bsrc=)[^>]*>", source, re.I):
                offenders.append(f"{path.name}: inline script")
            if re.search(r"<style\b", source, re.I):
                offenders.append(f"{path.name}: style tag")
            if re.search(r"\sstyle\s*=", source, re.I):
                offenders.append(f"{path.name}: style attribute")
            if re.search(r"\son[a-z]+\s*=", source, re.I):
                offenders.append(f"{path.name}: inline handler")
        self.assertEqual(offenders, [])

    def test_https_cookie_and_hsts_flags(self):
        with patch.dict("os.environ", {"STOCK_HTTPS": "1", "STOCK_SECRET_KEY": "test-secret"}, clear=False):
            secure_app = create_app(
                db_path=tempfile.NamedTemporaryFile(suffix=".db", delete=False).name,
                market=MarketEngine(), start_live=False)
        secure_response = secure_app.test_client().get("/login")
        self.assertTrue(secure_app.config["SESSION_COOKIE_SECURE"])
        self.assertIn("Secure", secure_response.headers["Set-Cookie"])
        self.assertEqual(
            secure_response.headers["Strict-Transport-Security"],
            "max-age=31536000; includeSubDomains")

        with patch.dict("os.environ", {"STOCK_HTTPS": "0"}, clear=False):
            local_app = create_app(
                db_path=tempfile.NamedTemporaryFile(suffix=".db", delete=False).name,
                market=MarketEngine(), start_live=False)
        local_response = local_app.test_client().get("/login")
        self.assertFalse(local_app.config["SESSION_COOKIE_SECURE"])
        self.assertNotIn("Secure", local_response.headers.get("Set-Cookie", ""))
        self.assertNotIn("Strict-Transport-Security", local_response.headers)

    def test_https_requires_a_private_secret(self):
        for secret in ("", "  ", "dev-only-change-me-in-production"):
            with self.subTest(secret=repr(secret)):
                with patch.dict("os.environ", {"STOCK_HTTPS": "1", "STOCK_SECRET_KEY": secret}):
                    with self.assertRaisesRegex(RuntimeError, "STOCK_SECRET_KEY"):
                        create_app(market=MarketEngine(), start_live=False)


if __name__ == "__main__":
    unittest.main()
