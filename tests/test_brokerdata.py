import tempfile
import unittest

from app import create_app
from brokerdata import (BrokerError, decrypt_secret, encrypt_secret, fetch_quote,
                        mask, upstox_authorization_url, exchange_upstox_code,
                        fetch_upstox_profile, fetch_upstox_holdings,
                        fetch_upstox_positions, fetch_upstox_orders,
                        fetch_upstox_candles)
from market import MarketEngine


class TestBrokerProviders(unittest.TestCase):
    def test_encryption_roundtrip_and_mask(self):
        enc = encrypt_secret("super-secret-token", "app-secret")
        self.assertNotIn("super-secret", enc)
        self.assertEqual(decrypt_secret(enc, "app-secret"), "super-secret-token")
        self.assertIsNone(decrypt_secret("garbage", "app-secret"))
        self.assertIn("•••", mask("abcdef123456"))

    def test_zerodha_quote(self):
        def transport(method, url, headers=None, params=None, json_body=None, timeout=10):
            self.assertEqual(params["i"], "NSE:RELIANCE")
            return 200, {"data": {"NSE:RELIANCE": {"last_price": 2985.5}}}

        q = fetch_quote("zerodha", "RELIANCE",
                        {"api_key": "k", "access_token": "t"},
                        currency="INR", transport=transport)
        self.assertEqual(q["price"], 2985.5)

    def test_upstox_and_alpaca_and_dhan(self):
        def upstox_t(method, url, headers=None, params=None, json_body=None, timeout=10):
            return 200, {"data": {"NSE_EQ|RELIANCE": {"last_price": 2980.0}}}

        q = fetch_quote("upstox", "RELIANCE", {"access_token": "t"},
                        currency="INR", transport=upstox_t)
        self.assertEqual(q["price"], 2980.0)

        def alpaca_t(method, url, headers=None, params=None, json_body=None, timeout=10):
            return 200, {"trade": {"p": 227.25}}

        q = fetch_quote("alpaca", "AAPL", {"api_key": "k", "access_token": "s"},
                        currency="USD", transport=alpaca_t)
        self.assertEqual(q["price"], 227.25)

        def dhan_t(method, url, headers=None, params=None, json_body=None, timeout=10):
            self.assertEqual(json_body["data"]["NSE_EQ"], [1333])
            return 200, {"data": {"NSE_EQ": {"1333": {"last_price": 2981.0}}}}

        q = fetch_quote("dhan", "RELIANCE",
                        {"access_token": "t", "client_id": "c",
                         "security_ids": {"RELIANCE": 1333}},
                        currency="INR", transport=dhan_t)
        self.assertEqual(q["price"], 2981.0)
        with self.assertRaises(BrokerError):
            fetch_quote("dhan", "TCS", {"access_token": "t", "client_id": "c",
                                        "security_ids": {}},
                        currency="INR", transport=dhan_t)
        with self.assertRaises(BrokerError):
            fetch_quote("zerodha", "RELIANCE", {}, currency="INR",
                        transport=dhan_t)

    def test_upstox_oauth_helpers(self):
        url = upstox_authorization_url("client", "https://app/callback", "state")
        self.assertIn("client_id=client", url)
        self.assertIn("state=state", url)

        def transport(method, url, headers=None, params=None, json_body=None,
                      form_body=None, timeout=10):
            self.assertEqual(method, "POST")
            self.assertEqual(form_body["grant_type"], "authorization_code")
            return 200, {"access_token": "token", "expires_at": "tomorrow"}

        token = exchange_upstox_code("code", "client", "secret",
                                     "https://app/callback", transport=transport)
        self.assertEqual(token["access_token"], "token")

    def test_upstox_read_apis_and_candles(self):
        calls = []

        def transport(method, url, headers=None, params=None, json_body=None,
                      form_body=None, timeout=10):
            calls.append((method, url, params))
            if url.endswith("historical-candle/NSE_EQ%7CRELIANCE/1minute/2026-01-01"):
                return 200, {"status": "success", "data": {"candles": []}}
            return 200, {"status": "success", "data": []}

        creds = {"access_token": "token"}
        self.assertEqual(fetch_upstox_profile(creds, transport=transport)["status"], "success")
        self.assertEqual(fetch_upstox_holdings(creds, transport=transport)["status"], "success")
        self.assertEqual(fetch_upstox_positions(creds, transport=transport)["status"], "success")
        self.assertEqual(fetch_upstox_orders(creds, transport=transport)["status"], "success")
        candles = fetch_upstox_candles("NSE_EQ|RELIANCE", "1minute", "2026-01-01",
                                       access_token="token", transport=transport)
        self.assertEqual(candles["status"], "success")
        self.assertTrue(any("historical-candle" in call[1] for call in calls))


class TestBrokerEndpoints(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.db_path = f.name

        def fake_fetch(provider, symbol, creds, currency="INR"):
            if not creds.get("api_key") and provider == "zerodha":
                raise BrokerError("missing api_key")
            return {"symbol": symbol, "provider": provider, "price": 123.45}

        self.client = create_app(db_path=f.name, market=MarketEngine(),
                                 start_live=False, auth_required=False,
                                 broker_fetcher=fake_fetch).test_client()

    def test_credentials_flow_and_quote(self):
        notcfg = self.client.get("/api/broker-quote?symbol=AAPL").get_json()
        self.assertFalse(notcfg["configured"])
        res = self.client.put("/api/broker-credentials", json={
            "provider": "zerodha", "api_key": "my-api-key-12345",
            "access_token": "tok-xyz"})
        self.assertEqual(res.status_code, 200, res.get_data(as_text=True)[:200])
        rows = self.client.get("/api/broker-credentials").get_json()
        zr = next(r for r in rows if r["provider"] == "zerodha")
        self.assertTrue(zr["configured"])
        self.assertNotIn("my-api-key", str(zr))  # masked only
        # Stored ciphertext does not contain the plaintext secret.
        from db import Store
        stored = Store(self.db_path).broker_cred(0, "zerodha")
        self.assertNotIn("my-api-key", stored["api_key_enc"])
        q = self.client.get("/api/broker-quote?symbol=AAPL").get_json()
        self.assertTrue(q["configured"])
        self.assertEqual(q["price"], 123.45)
        t = self.client.post("/api/broker-credentials/test",
                             json={"provider": "zerodha", "symbol": "AAPL"}).get_json()
        self.assertTrue(t["ok"])
        self.assertEqual(self.client.put("/api/broker-credentials", json={
            "provider": "nope", "api_key": "x"}).status_code, 400)
        self.assertEqual(self.client.delete(
            "/api/broker-credentials/zerodha").status_code, 200)
        self.assertFalse(self.client.get(
            "/api/broker-quote?symbol=AAPL").get_json()["configured"])

    def test_upstox_status_and_missing_configuration(self):
        status = self.client.get("/api/brokers/upstox/status").get_json()
        self.assertFalse(status["connected"])
        self.assertEqual(self.client.get("/api/brokers/upstox/connect").status_code, 503)


if __name__ == "__main__":
    unittest.main()
