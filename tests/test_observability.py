import unittest

from observability import MetricsRegistry, redact_secrets


class ObservabilityTests(unittest.TestCase):
    def test_secrets_redaction_and_metrics_shape(self):
        raw = {"user": "alice", "api_key": "sk_live_123", "nested": {"bot_token": "999:abc"}}
        red = redact_secrets(raw)
        self.assertEqual(red["user"], "alice")
        self.assertEqual(red["api_key"], "***")
        self.assertEqual(red["nested"]["bot_token"], "***")

        reg = MetricsRegistry()
        reg.inc("http_requests_total")
        reg.inc("http_requests_total", 2)
        self.assertEqual(reg.snapshot(), {"counters": {"http_requests_total": 3}})


if __name__ == "__main__":
    unittest.main()
