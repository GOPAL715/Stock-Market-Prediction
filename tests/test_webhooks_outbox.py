import tempfile
import unittest

from db import Store
from webhooks_outbox import (WebhookDispatcher, deliver_with_retry,
                             sign_webhook_payload, verify_webhook_signature)


class OutboundWebhooksTests(unittest.TestCase):
    def test_signed_retry_and_dead_letter(self):
        dlq = []
        def fail_t(url, payload, headers):
            raise RuntimeError("timeout")
        res = deliver_with_retry("https://example.com/hook", {"ev": "alert"}, "sec",
                                 transport=fail_t, max_retries=3, dead_letter=dlq)
        self.assertFalse(res["delivered"])
        self.assertEqual(res["attempts"], 3)
        self.assertEqual(len(dlq), 1)
        self.assertEqual(sign_webhook_payload({"ev": "alert"}, "sec"),
                         sign_webhook_payload({"ev": "alert"}, "sec"))


class WebhookDispatcherTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        self.store = Store(tmp.name)

    def _dispatcher(self, transport, max_attempts=5, clock=None):
        return WebhookDispatcher(
            self.store, transport=transport,
            secret_getter=lambda uid: "topsecret",
            clock=clock or (lambda: 1000.0),
            max_attempts=max_attempts, backoff_base=10, backoff_cap=3600)

    def test_delivery_is_signed_and_recorded(self):
        sent = []

        def transport(url, body, headers, timeout):
            sent.append((url, body, headers))
            return 200

        d = self._dispatcher(transport)
        rec = d.enqueue(0, "https://example.test/hook", "alert_fired",
                        {"symbol": "AAPL"})
        self.assertEqual(rec["status"], "pending")
        self.assertEqual(rec["envelope"]["type"], "alert_fired")
        out = d.attempt(rec["id"])
        self.assertEqual((out["status"], out["attempts"]), ("delivered", 1))
        url, body, headers = sent[0]
        self.assertEqual(url, "https://example.test/hook")
        self.assertTrue(verify_webhook_signature(
            body, "topsecret", headers, timestamp=1000.0))
        self.assertFalse(verify_webhook_signature(
            body, "wrong-secret", headers, timestamp=1000.0))

    def test_retry_backoff_then_dead_letter_and_replay(self):
        clock = {"t": 1000.0}

        def failing(url, body, headers, timeout):
            return (500, "boom")

        d = self._dispatcher(failing, max_attempts=3, clock=lambda: clock["t"])
        rec = d.enqueue(0, "https://example.test/hook", "job_finished", {"job": 1})
        r1 = d.attempt(rec["id"])
        self.assertEqual((r1["status"], r1["attempts"]), ("pending", 1))
        self.assertEqual(d.backoff_delay(1), 10)
        self.assertEqual(d.backoff_delay(2), 20)
        self.assertEqual(d.process_due(limit=10)["processed"], 0)  # not due yet
        clock["t"] += 10
        d.attempt(rec["id"])
        clock["t"] += 20
        r3 = d.attempt(rec["id"])
        self.assertEqual((r3["status"], r3["attempts"]), ("dead_letter", 3))

        d.transport = lambda *a: 200
        rep = d.replay(rec["id"])
        self.assertEqual(rep["status"], "delivered")

    def test_replay_is_user_scoped_and_routes_are_listed(self):
        from app import create_app
        from market import MarketEngine
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        app = create_app(db_path=tmp.name, market=MarketEngine(mode="simulated"),
                         start_live=False, auth_required=False)
        client = app.test_client()
        store = app.config["STORE"]
        other = store.create_webhook_delivery(
            user_id=999, event_id="evt-x", event_type="alert",
            url="https://example.test/hook", envelope={"id": "evt-x"},
            payload={"a": 1})
        self.assertEqual(
            client.post(f"/api/webhooks/deliveries/{other['id']}/replay").status_code,
            404)
        mine = store.create_webhook_delivery(
            user_id=0, event_id="evt-y", event_type="alert",
            url="https://example.test/hook", envelope={"id": "evt-y"},
            payload={"a": 1})
        listed = client.get("/api/webhooks/deliveries").get_json()["deliveries"]
        self.assertEqual([r["id"] for r in listed], [mine["id"]])


if __name__ == "__main__":
    unittest.main()
