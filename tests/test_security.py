import re
import tempfile
import unittest

from security import RateLimiter, new_csrf_token, verify_csrf


class SecurityHardeningTests(unittest.TestCase):
    def test_rate_limiter_and_csrf(self):
        rl = RateLimiter(limit=2, window_s=60)
        self.assertTrue(rl.allow("ip1", now=0))
        self.assertTrue(rl.allow("ip1", now=1))
        self.assertFalse(rl.allow("ip1", now=2))  # 429
        self.assertEqual(rl.retry_after("ip1", now=2), 59)
        self.assertTrue(rl.allow("ip1", now=61))
        rl.reset()
        self.assertTrue(rl.allow("ip1", now=61))

        token = new_csrf_token()
        self.assertGreaterEqual(len(token), 32)
        self.assertTrue(verify_csrf(token, token))
        self.assertFalse(verify_csrf(token, "bad"))  # 403
        self.assertFalse(verify_csrf(None, token))


class SecurityAppTests(unittest.TestCase):
    def _app(self, csrf=False):
        from app import create_app
        from market import MarketEngine
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        app = create_app(db_path=tmp.name, market=MarketEngine(mode="simulated"),
                         start_live=False, auth_required=False)
        app.config["CSRF_ENABLED"] = csrf
        return app

    def _token(self, client):
        html = client.get("/login").get_data(as_text=True)
        m = re.search(r'name="csrf-token" content="([^"]+)"', html)
        self.assertIsNotNone(m)
        return m.group(1)

    def test_csrf_required_for_cookie_writes(self):
        client = self._app(csrf=True).test_client()
        token = self._token(client)
        body = {"symbol": "AAPL", "side": "buy", "qty": 1, "price": 100}
        missing = client.post("/api/paper-trades", json=body)
        self.assertEqual(missing.status_code, 403)
        self.assertEqual(missing.get_json()["code"], "csrf_failed")
        wrong = client.post("/api/paper-trades", json=body,
                            headers={"X-CSRF-Token": "nope"})
        self.assertEqual(wrong.status_code, 403)
        ok = client.post("/api/paper-trades", json=body,
                         headers={"X-CSRF-Token": token})
        self.assertEqual(ok.status_code, 201, ok.data[:200])
        # JSON-body double submit works too
        body2 = {"symbol": "AAPL", "side": "sell", "qty": 1, "price": 101,
                 "csrf_token": token}
        second = client.post("/api/paper-trades", json=body2)
        self.assertEqual(second.status_code, 201, second.data[:200])

    def test_api_key_requests_are_exempt(self):
        from auth import generate_api_key
        app = self._app(csrf=True)
        store = app.config["STORE"]
        plaintext, key_hash, prefix = generate_api_key()
        store.create_api_key(0, "test", key_hash, prefix)
        client = app.test_client()
        res = client.post("/api/paper-trades",
                          json={"symbol": "MSFT", "side": "buy", "qty": 1,
                                "price": 400},
                          headers={"X-API-Key": plaintext})
        self.assertEqual(res.status_code, 201, res.data[:200])

    def test_burst_returns_429_with_retry_after(self):
        app = self._app()
        app.config["RATE_LIMITERS"]["default"] = RateLimiter(limit=2, window_s=60)
        client = app.test_client()
        self.assertEqual(client.get("/api/health").status_code, 200)
        self.assertEqual(client.get("/api/health").status_code, 200)
        burst = client.get("/api/health")
        self.assertEqual(burst.status_code, 429)
        self.assertEqual(burst.get_json()["code"], "rate_limited")
        self.assertIn("Retry-After", burst.headers)

    def test_login_rotates_the_session(self):
        from auth import hash_password
        app = self._app()
        store = app.config["STORE"]
        store.create_user("alice", hash_password("pw123456"))
        client = app.test_client()
        with client.session_transaction() as s:
            s["stale"] = "from-anonymous-session"
        res = client.post("/login", data={"username": "alice",
                                          "password": "pw123456"})
        self.assertEqual(res.status_code, 302)
        with client.session_transaction() as s:
            self.assertNotIn("stale", s)
            self.assertIn("user_id", s)


if __name__ == "__main__":
    unittest.main()
