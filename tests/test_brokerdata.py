import tempfile
import threading
from datetime import datetime, timedelta
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo
import unittest

from app import create_app
from brokerdata import (BrokerError, decrypt_secret, encrypt_secret, fetch_quote,
                        mask, upstox_authorization_url, exchange_upstox_code,
                        fetch_upstox_profile, fetch_upstox_holdings,
                        fetch_upstox_positions, fetch_upstox_orders,
                        fetch_upstox_candles, resolve_upstox_key, BrokerInputError,
                        BrokerAuthError, fetch_upstox_option_chain, upstox_token_expiry)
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
            if url.endswith("/instruments/search"):
                self.assertEqual(params["query"], "RELIANCE")
                return 200, {"status": "success", "data": [
                    {"segment": "NSE_EQ", "trading_symbol": "RELIANCE",
                     "instrument_key": "NSE_EQ|INE002A01018"},
                    {"segment": "NSE_EQ", "trading_symbol": "RELIANCEPP",
                     "instrument_key": "NSE_EQ|INE002A01019"}]}
            self.assertEqual(params["instrument_key"], "NSE_EQ|INE002A01018")
            return 200, {"status": "success", "data": {
                "NSE_EQ:OTHER": {"instrument_token": "NSE_EQ|INE111A01018", "last_price": 1},
                "NSE_EQ:RELIANCE": {"instrument_token": "NSE_EQ|INE002A01018", "last_price": 2980.0}}}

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
            if url.endswith("historical-candle/NSE_EQ%7CINE002A01018/minutes/1/2026-01-01"):
                return 200, {"status": "success", "data": {"candles": []}}
            return 200, {"status": "success", "data": []}

        creds = {"access_token": "token"}
        self.assertEqual(fetch_upstox_profile(creds, transport=transport)["status"], "success")
        self.assertEqual(fetch_upstox_holdings(creds, transport=transport)["status"], "success")
        self.assertEqual(fetch_upstox_positions(creds, transport=transport)["status"], "success")
        self.assertEqual(fetch_upstox_orders(creds, transport=transport)["status"], "success")
        candles = fetch_upstox_candles("NSE_EQ|INE002A01018", "1minute", "2026-01-01",
                                       access_token="token", transport=transport)
        self.assertEqual(candles["status"], "success")
        self.assertEqual(candles["data"], {"candles": []})
        self.assertTrue(calls[-1][1].endswith("/minutes/1/2026-01-01"))
        fetch_upstox_candles("NSE_INDEX|Nifty 50", "5minute", access_token="token",
                             intraday=True, transport=transport)
        self.assertTrue(calls[-1][1].endswith("/intraday/NSE_INDEX%7CNifty%2050/minutes/5"))
        with self.assertRaises(BrokerInputError):
            fetch_upstox_candles("NSE_INDEX|Nifty 50", "day", "2026-01-01", "2026-02-01",
                                 access_token="token", transport=transport)
        with self.assertRaises(BrokerInputError):
            fetch_upstox_candles("NSE_INDEX|Nifty 50", "day", "2026-02-30",
                                 access_token="token", transport=transport)

    def test_upstox_resolution_and_errors(self):
        creds = {"access_token": "t"}
        def transport(*args, **kwargs):
            return 200, {"status": "success", "data": [{"segment": "NSE_EQ",
                "trading_symbol": "RELIANCEPP", "instrument_key": "NSE_EQ|INE123A01018"}]}
        self.assertEqual(resolve_upstox_key("NIFTY", creds), "NSE_INDEX|Nifty 50")
        self.assertEqual(resolve_upstox_key("NSE_INDEX|Nifty 50", creds), "NSE_INDEX|Nifty 50")
        with self.assertRaises(BrokerInputError):
            resolve_upstox_key("RELIANCE", creds, transport=transport)
        with self.assertRaises(BrokerInputError):
            resolve_upstox_key("AAPL", creds, "USD", transport)
        with self.assertRaises(BrokerAuthError):
            fetch_upstox_profile(creds, transport=lambda *a, **kw: (401, {"token": "secret"}))
        with self.assertRaises(BrokerError):
            fetch_upstox_profile(creds, transport=lambda *a, **kw: (429, {}))
        with self.assertRaises(BrokerError):
            fetch_upstox_profile(creds, transport=lambda *a, **kw: (200, {"status": "error"}))

    def test_upstox_options_oi_and_expiries(self):
        expiry = (datetime.now(ZoneInfo("Asia/Kolkata")).date() + timedelta(days=7)).isoformat()
        key = "NSE_INDEX|Nifty 50"
        def transport(method, url, **kwargs):
            self.assertEqual(kwargs["params"]["instrument_key"], key)
            if url.endswith("/contract"):
                return 200, {"status": "success", "data": [{"expiry": expiry}]}
            self.assertEqual(kwargs["params"]["expiry_date"], expiry)
            return 200, {"status": "success", "data": [{
                "expiry": expiry, "underlying_key": key, "strike_price": 26000,
                "underlying_spot_price": 26010, "call_options": {
                    "instrument_key": "NSE_FO|123", "market_data": {"ltp": 50, "oi": 100, "prev_oi": 90},
                    "option_greeks": {"iv": 15.2, "delta": 0.5}}, "put_options": {
                    "instrument_key": "NSE_FO|124", "market_data": {"ltp": 40, "oi": 200, "prev_oi": 220}}}]}
        chain = fetch_upstox_option_chain("NIFTY", {"access_token": "t"}, transport=transport)
        self.assertEqual(chain["expiry"], expiry)
        self.assertEqual(chain["pcr"], 2)
        self.assertEqual(chain["calls"][0]["oi_change"], 10)
        self.assertEqual(chain["puts"][0]["oi_change"], -20)
        self.assertEqual(chain["calls"][0]["implied_volatility_pct"], 15.2)
        self.assertEqual(chain["max_pain_strike"], 26000)
        with self.assertRaises(BrokerInputError):
            fetch_upstox_option_chain("NIFTY", {"access_token": "t"}, "2000-01-01",
                                      transport=transport)

    def test_token_cutoff(self):
        tz = ZoneInfo("Asia/Kolkata")
        self.assertEqual(upstox_token_expiry(datetime(2026, 1, 1, 2, tzinfo=tz)),
                         "2026-01-01T03:30:00+05:30")
        self.assertEqual(upstox_token_expiry(datetime(2026, 1, 1, 4, tzinfo=tz)),
                         "2026-01-02T03:30:00+05:30")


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

    def test_upstox_oauth_callback_and_disconnect(self):
        self.client.application.config.update(UPSTOX_CLIENT_ID="id", UPSTOX_CLIENT_SECRET="secret",
                                               UPSTOX_REDIRECT_URI="https://app/callback")
        url = self.client.get("/api/brokers/upstox/connect").get_json()["url"]
        state = parse_qs(urlparse(url).query)["state"][0]
        with patch("brokerdata.exchange_upstox_code", return_value={"access_token": "private-token"}) as exchange:
            res = self.client.get("/api/brokers/upstox/callback", query_string={"state": state, "code": "code"})
            self.assertEqual(res.status_code, 302)
            self.assertIn("/settings?upstox=connected", res.location)
            self.assertEqual(res.headers["Cache-Control"], "no-store")
            exchange.assert_called_once_with("code", "id", "secret", "https://app/callback")
            self.assertEqual(self.client.get("/api/brokers/upstox/callback",
                query_string={"state": state, "code": "code"}).status_code, 400)
        response = self.client.get("/api/v1/brokers/upstox/status")
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        status = response.get_json()
        self.assertTrue(status["connected"])
        self.assertNotIn("private-token", str(status))
        from db import Store
        self.assertNotIn("private-token", Store(self.db_path).broker_cred(0, "upstox")["access_token_enc"])
        self.assertEqual(self.client.post("/api/brokers/upstox/disconnect").status_code, 200)
        self.assertFalse(self.client.get("/api/brokers/upstox/status").get_json()["connected"])

    def test_upstox_index_provider_private_and_no_fallback(self):
        self.client.put("/api/broker-credentials", json={"provider": "upstox", "access_token": "token"})
        chain = {"expiry": "2026-12-31", "provider": "upstox", "calls": [], "puts": []}
        with patch("brokerdata.fetch_upstox_option_chain", return_value=chain) as fetch:
            for method, suffix in (("GET", ""), ("POST", "/refresh")):
                response = self.client.open("/api/indices/NIFTY/options/chain" + suffix +
                                            "?provider=upstox", method=method)
                self.assertEqual(response.status_code, 200)
                self.assertFalse(response.get_json()["cached"])
                self.assertEqual(response.get_json()["provider"], "upstox")
                self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertEqual(fetch.call_count, 2)
        with patch("brokerdata.fetch_upstox_option_chain", side_effect=BrokerAuthError("reconnect")):
            self.assertEqual(self.client.get("/api/indices/NIFTY/options/chain?provider=upstox").status_code, 401)
        self.assertEqual(self.client.get("/api/indices/SPX/options/chain?provider=upstox").status_code, 400)

    def test_upstox_candle_symbol_resolved(self):
        self.client.put("/api/broker-credentials", json={"provider": "upstox", "access_token": "token"})
        with patch("brokerdata.fetch_upstox_candles", return_value={"status": "success", "data": {"candles": []}}) as fetch:
            response = self.client.get("/api/brokers/upstox/candles?symbol=NIFTY&intraday=1")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(fetch.call_args.args[0], "NSE_INDEX|Nifty 50")
            self.assertTrue(fetch.call_args.kwargs["intraday"])

    def test_upstox_stream_stops_on_disconnect(self):
        self.client.put("/api/broker-credentials", json={"provider": "upstox", "access_token": "token"})
        started = threading.Event()
        instances = []
        class FakeStream:
            def __init__(self, token, on_message, on_error, on_close):
                self.on_message, self.on_error, self.on_close = on_message, on_error, on_close
                self.closed = False
                instances.append(self)
            def start(self, keys):
                self.keys = keys
                self.on_message({"feeds": {keys[0]: {"ltpc": {"ltp": 123}}}})
                started.set()
            def close(self):
                self.closed = True
                self.on_close()
        with patch("brokerdata.UpstoxStream", FakeStream):
            response = self.client.post("/api/brokers/upstox/stream", json={"symbols": ["NIFTY"]})
            self.assertEqual(response.status_code, 200)
            self.assertTrue(started.wait(2))
            self.assertEqual(instances[0].keys, ["NSE_INDEX|Nifty 50"])
            self.assertTrue(self.client.get("/api/brokers/upstox/stream").get_json()["connected"])
            self.client.post("/api/brokers/upstox/disconnect")
            self.assertTrue(instances[0].closed)
            self.assertFalse(self.client.get("/api/brokers/upstox/stream").get_json()["running"])
        self.assertEqual(self.client.post("/api/brokers/upstox/stream",
                                          json={"symbols": [None]}).status_code, 400)

    def test_upstox_status_and_missing_configuration(self):
        status = self.client.get("/api/brokers/upstox/status").get_json()
        self.assertFalse(status["connected"])
        self.assertEqual(self.client.get("/api/brokers/upstox/connect").status_code, 503)


if __name__ == "__main__":
    unittest.main()
