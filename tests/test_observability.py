import json
import tempfile
import unittest
from unittest import mock

from observability import (MetricsRegistry, log_slow_query, redact_secrets,
                           redact_text)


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
        snap = reg.snapshot()
        self.assertEqual(snap["counters"], {"http_requests_total": 3})
        self.assertEqual(snap["timers"], {})
        reg.observe("dur", 10)
        reg.observe("dur", 30)
        t = reg.snapshot()["timers"]["dur"]
        self.assertEqual((t["count"], t["max_ms"], t["avg_ms"]), (2, 30, 20))

    def test_redact_text_shapes(self):
        self.assertNotIn("sk_live", redact_text("api_key=sk_live_123"))
        self.assertNotIn("ABC-SECRET", redact_text("bot 123456:ABC-SECRET-9876"))

    def test_slow_query_logs_shape_not_values(self):
        with mock.patch("observability.log_event") as ev:
            log_slow_query(
                120,
                "SELECT * FROM users WHERE email = 'a@b.c' AND id = 42",
                ("a@b.c",))
        fields = ev.call_args.kwargs
        self.assertNotIn("a@b.c", json.dumps(fields))
        self.assertIn("?", fields["sql"])
        self.assertEqual(fields["params_shape"], ["str"])
        self.assertEqual(fields["duration_ms"], 120)


class MetricsIntegrationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        from app import create_app
        from market import MarketEngine
        self.app = create_app(db_path=tmp.name,
                              market=MarketEngine(mode="simulated"),
                              start_live=False, auth_required=False)
        self.client = self.app.test_client()

    def test_metrics_endpoint_shape(self):
        self.client.get("/api/stocks/AAPL")
        d = self.client.get("/metrics").get_json()
        self.assertIn("counters", d)
        self.assertIn("timers", d)
        self.assertIn("http_request_ms", d["timers"])
        self.assertGreaterEqual(d["counters"].get("http_2xx_total", 0), 1)
        self.assertIn("uptime_seconds", d)

    def test_job_metrics_recorded(self):
        jq = self.app.config["JOB_QUEUE"]
        jq.enqueue(0, "ping", {"x": 1})
        snap = self.app.config["METRICS"].snapshot()
        self.assertEqual(snap["counters"].get("job_done_total"), 1)
        self.assertEqual(snap["counters"].get("job_kind_ping_done_total"), 1)
        self.assertIn("job_duration_ms", snap["timers"])


if __name__ == "__main__":
    unittest.main()
