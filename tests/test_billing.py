import hashlib
import hmac
import json
import tempfile
import unittest

from app import create_app
from billing import PLANS, verify_stripe_signature
from market import MarketEngine


class BillingTests(unittest.TestCase):
    def test_stripe_signature_and_webhook_plan_upgrade(self):
        secret = "whsec_test_123"
        payload = json.dumps({
            "type": "checkout.session.completed",
            "data": {"object": {"metadata": {"user_id": "0", "plan": "pro"}}},
        }).encode("utf-8")
        ts = "1700000000"
        sig = hmac.new(secret.encode(), f"{ts}.".encode() + payload, hashlib.sha256).hexdigest()
        header = f"t={ts},v1={sig}"
        self.assertTrue(verify_stripe_signature(payload, header, secret))
        self.assertFalse(verify_stripe_signature(payload, "t=1700000000,v1=bad", secret))

        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        app = create_app(db_path=tmp.name, market=MarketEngine(mode="simulated"),
                         start_live=False, auth_required=False)
        app.config["STRIPE_WEBHOOK_SECRET"] = secret
        client = app.test_client()

        self.assertEqual(client.get("/api/billing/plan").get_json()["plan"], "free")
        # Tampered webhook -> 400
        self.assertEqual(client.post("/api/billing/webhook", data=payload,
                                     headers={"Stripe-Signature": "t=1,v1=bad"}).status_code, 400)
        # Valid webhook -> upgrades to pro
        ok = client.post("/api/billing/webhook", data=payload,
                         headers={"Stripe-Signature": header, "Content-Type": "application/json"})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(client.get("/api/billing/plan").get_json()["plan"], "pro")
        self.assertEqual(client.get("/api/billing/plan").get_json()["limits"], PLANS["pro"])


if __name__ == "__main__":
    unittest.main()
