import hashlib
import hmac
import json
import tempfile
import time
import unittest

from app import create_app
from billing import PLANS, get_user_plan, verify_stripe_signature
from market import MarketEngine


def _signed(payload, secret, ts=None):
    ts = str(int(time.time()) if ts is None else ts)
    sig = hmac.new(secret.encode(), f"{ts}.".encode() + payload,
                   hashlib.sha256).hexdigest()
    return f"t={ts},v1={sig}"


class BillingTests(unittest.TestCase):
    def test_stripe_signature_tolerance_and_unsigned_rejection(self):
        secret = "whsec_test_123"
        payload = b'{"type":"checkout.session.completed"}'
        now = time.time()
        good = _signed(payload, secret, ts=int(now))
        self.assertTrue(verify_stripe_signature(payload, good, secret, now=now))
        stale = _signed(payload, secret, ts=int(now) - 3600)
        self.assertFalse(verify_stripe_signature(payload, stale, secret, now=now))
        self.assertFalse(verify_stripe_signature(payload, "", secret, now=now))
        self.assertFalse(verify_stripe_signature(payload, "t=abc,v1=def", secret, now=now))
        tampered = good[:-1] + ("0" if good[-1] != "0" else "1")
        self.assertFalse(verify_stripe_signature(payload, tampered, secret, now=now))

    def test_webhook_plan_upgrade_and_cancel(self):
        secret = "whsec_test_123"
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        app = create_app(db_path=tmp.name, market=MarketEngine(mode="simulated"),
                         start_live=False, auth_required=False)
        app.config["STRIPE_WEBHOOK_SECRET"] = secret
        client = app.test_client()
        store = app.config["STORE"]

        payload = json.dumps({
            "type": "checkout.session.completed",
            "data": {"object": {"metadata": {"user_id": "0", "plan": "pro"},
                                "customer": "cus_1", "subscription": "sub_1"}},
        }).encode("utf-8")
        self.assertEqual(client.get("/api/billing/plan").get_json()["plan"], "free")
        self.assertEqual(client.post("/api/billing/webhook", data=payload,
                                     headers={"Stripe-Signature": _signed(payload, secret)}
                                     ).status_code, 200)
        self.assertEqual(client.get("/api/billing/plan").get_json()["plan"], "pro")
        self.assertEqual(store.get_subscription(0)["stripe_subscription_id"], "sub_1")

        cancel = json.dumps({"type": "customer.subscription.deleted",
                             "data": {"object": {"id": "sub_1"}}}).encode()
        self.assertEqual(client.post("/api/billing/webhook", data=cancel,
                                     headers={"Stripe-Signature": _signed(cancel, secret)}
                                     ).status_code, 200)
        self.assertEqual(client.get("/api/billing/plan").get_json()["plan"], "free")

    def test_plan_tables_and_gate(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        app = create_app(db_path=tmp.name, market=MarketEngine(mode="simulated"),
                         start_live=False, auth_required=False)
        client = app.test_client()
        store = app.config["STORE"]
        self.assertEqual(store.get_plan("free")["max_alerts"], PLANS["free"]["max_alerts"])
        self.assertEqual(get_user_plan(store, 0), "free")

        # API-key gate: free allows 1 key.
        self.assertEqual(client.post("/api/account/api-keys",
                                     json={"name": "k1"}).status_code, 201)
        blocked = client.post("/api/account/api-keys", json={"name": "k2"})
        self.assertEqual(blocked.status_code, 402)
        self.assertEqual(blocked.get_json()["code"], "plan_limit")

        # Upgrading lifts the cap.
        store.set_subscription(0, "pro")
        self.assertEqual(get_user_plan(store, 0), "pro")
        self.assertEqual(client.post("/api/account/api-keys",
                                     json={"name": "k2"}).status_code, 201)

        # Alert gate: free allows 5.
        store.set_subscription(0, "free")
        for i in range(5):
            self.assertEqual(client.post("/api/alerts", json={
                "symbol": "AAPL", "condition": "above",
                "target_price": 1000 + i}).status_code, 201)
        over = client.post("/api/alerts", json={"symbol": "AAPL",
                                                "condition": "above",
                                                "target_price": 2000})
        self.assertEqual(over.status_code, 402)

    def test_checkout_is_sandbox_and_creates_no_charge(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        app = create_app(db_path=tmp.name, market=MarketEngine(mode="simulated"),
                         start_live=False, auth_required=False)
        client = app.test_client()
        res = client.post("/api/billing/checkout", json={"plan": "pro"})
        self.assertEqual(res.status_code, 201)
        session = res.get_json()["session"]
        self.assertEqual(session["mode"], "sandbox")
        self.assertTrue(session["id"].startswith("cs_test_"))
        self.assertIn("plan=pro", session["url"])
        self.assertEqual(client.post("/api/billing/checkout",
                                     json={"plan": "free"}).status_code, 400)


class LiveStripeTests(unittest.TestCase):
    def setUp(self):
        import tempfile

        from billing import StripeClient
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        self.app = create_app(db_path=tmp.name, market=MarketEngine(mode="simulated"),
                              start_live=False, auth_required=False)
        self.calls = []

        def transport(url, method, data=None, headers=None):
            self.calls.append((url, method, data, headers))
            if url.endswith("/checkout/sessions"):
                return {"id": "cs_live_1", "url": "https://checkout.stripe.com/c/pay/cs_live_1"}
            if url.endswith("/billing_portal/sessions"):
                return {"id": "bps_1", "url": "https://billing.stripe.com/session/bps_1"}
            raise AssertionError(url)

        self.client_obj = StripeClient("sk_live_example", transport=transport)
        self.app.config["STRIPE_CLIENT"] = self.client_obj
        self.app.config["STRIPE_PRICE_PRO"] = "price_pro_monthly"
        self.app.config["STRIPE_WEBHOOK_SECRET"] = "whsec_test_123"
        self.c = self.app.test_client()
        self.store = self.app.config["STORE"]
        self.store.set_subscription(0, "pro", stripe_customer_id="cus_123")

    def test_live_checkout_posts_real_price_and_metadata(self):
        with self.app.test_request_context():
            res = self.c.post("/api/billing/checkout", json={"plan": "pro"})
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.get_json()["session"]["mode"], "live")
        self.assertEqual(res.get_json()["session"]["url"],
                         "https://checkout.stripe.com/c/pay/cs_live_1")
        url, method, data, headers = self.calls[-1]
        self.assertTrue(url.endswith("/checkout/sessions"))
        self.assertEqual(method, "POST")
        self.assertIn("Bearer sk_live_example", headers["Authorization"])
        from urllib.parse import parse_qs
        parsed = parse_qs(data)
        self.assertEqual(parsed["metadata[user_id]"], ["0"])
        self.assertEqual(parsed["customer"], ["cus_123"])
        self.assertEqual(parsed["line_items[0][price]"], ["price_pro_monthly"])

    def test_live_billing_portal(self):
        res = self.c.post("/api/billing/portal")
        self.assertEqual(res.status_code, 201)
        portal = res.get_json()["portal"]
        self.assertEqual(portal["mode"], "live")
        self.assertEqual(portal["url"], "https://billing.stripe.com/session/bps_1")
        from urllib.parse import parse_qs
        self.assertEqual(parse_qs(self.calls[-1][2])["customer"], ["cus_123"])

    def test_checkout_rejects_client_return_urls(self):
        for field in ("success_url", "cancel_url"):
            with self.subTest(field=field):
                response = self.c.post("/api/billing/checkout", json={
                    "plan": "pro", field: "https://attacker.example/"})
                self.assertEqual(response.status_code, 400)
                self.assertEqual(self.calls, [])

    def test_webhook_idempotency_and_plan_limit_integration(self):
        secret = "whsec_test_123"
        ev = {
            "id": "evt_1", "type": "checkout.session.completed",
            "data": {"object": {"metadata": {"user_id": "0", "plan": "free"},
                                "customer": "cus_123", "subscription": "sub_1"}},
        }
        payload = json.dumps(ev).encode()
        hdr = {"Stripe-Signature": _signed(payload, secret)}
        first = self.c.post("/api/billing/webhook", data=payload, headers=hdr)
        self.assertEqual(first.status_code, 200)
        self.assertTrue(first.get_json()["applied"])
        self.assertEqual(self.c.get("/api/billing/plan").get_json()["plan"], "free")
        second = self.c.post("/api/billing/webhook", data=payload, headers=hdr)
        self.assertTrue(second.get_json().get("duplicate"))
        # Free plan enforces the API-key cap; a verified upgrade lifts it.
        self.assertEqual(self.c.post("/api/account/api-keys",
                                     json={"name": "k1"}).status_code, 201)
        self.assertEqual(self.c.post("/api/account/api-keys",
                                     json={"name": "k2"}).status_code, 402)
        upgrade = {
            "id": "evt_2", "type": "customer.subscription.updated",
            "data": {"object": {"id": "sub_1", "customer": "cus_123",
                                "status": "active", "metadata": {"user_id": "0", "plan": "pro"}}},
        }
        body = json.dumps(upgrade).encode()
        self.assertEqual(self.c.post("/api/billing/webhook", data=body,
                                     headers={"Stripe-Signature": _signed(body, secret)}
                                     ).status_code, 200)
        self.assertEqual(self.c.get("/api/billing/plan").get_json()["plan"], "pro")
        self.assertEqual(self.c.post("/api/account/api-keys",
                                     json={"name": "k2"}).status_code, 201)

    def test_portal_requires_configuration(self):
        self.app.config["STRIPE_CLIENT"] = None
        self.assertEqual(self.c.post("/api/billing/portal").status_code, 503)


if __name__ == "__main__":
    unittest.main()
