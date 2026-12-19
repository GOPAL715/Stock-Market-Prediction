import unittest

from webhooks_outbox import deliver_with_retry, sign_webhook_payload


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


if __name__ == "__main__":
    unittest.main()
