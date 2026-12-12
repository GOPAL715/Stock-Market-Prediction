import hashlib
import hmac
import json
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from app import create_app
from market import MarketEngine


class TestWebhooks(unittest.TestCase):
    def setUp(self):
        self.received = []

        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                outer.received.append((dict(self.headers), body))
                self.send_response(200)
                self.end_headers()

            def log_message(self, *a):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.market = MarketEngine()
        self.client = create_app(db_path=f.name, market=self.market, start_live=False,
                                 auth_required=False).test_client()

    def tearDown(self):
        self.server.shutdown()

    def test_alert_fires_signed_webhook(self):
        url = f"http://127.0.0.1:{self.port}/hook"
        res = self.client.put("/api/account/settings",
                              json={"webhook_url": url, "webhook_secret": "s3cret"})
        self.assertEqual(res.status_code, 200)
        bad = self.client.put("/api/account/settings", json={"webhook_url": "ftp://x"})
        self.assertEqual(bad.status_code, 400)
        price = self.market.get("AAPL")["price"]
        self.client.post("/api/alerts", json={
            "symbol": "AAPL", "condition": "below", "target_price": round(price * 2, 2)})
        for _ in range(50):
            if self.received:
                break
            time.sleep(0.1)
        self.assertEqual(len(self.received), 1)
        headers, body = self.received[0]
        payload = json.loads(body)
        self.assertEqual(payload["kind"], "price_alert")
        expected = hmac.new(b"s3cret", body, hashlib.sha256).hexdigest()
        self.assertEqual(headers.get("X-Webhook-Signature"), expected)


    def test_daily_digest_webhook(self):
        import time as _time

        url = f"http://127.0.0.1:{self.port}/hook"
        self.client.put("/api/account/settings",
                        json={"webhook_url": url, "digest_frequency": "daily"})
        price = self.market.get("AAPL")["price"]
        self.client.post("/api/alerts", json={
            "symbol": "AAPL", "condition": "below", "target_price": round(price * 2, 2)})
        self.assertEqual(self.received, [])  # batched, not immediate
        self.client.application.config["DAILY_DIGEST"](force=True)
        for _ in range(50):
            if self.received:
                break
            _time.sleep(0.1)
        self.assertEqual(len(self.received), 1)
        payload = json.loads(self.received[0][1])
        self.assertEqual(payload["kind"], "daily_digest")
        self.assertEqual(payload["events"][0]["kind"], "price_alert")


if __name__ == "__main__":
    unittest.main()
