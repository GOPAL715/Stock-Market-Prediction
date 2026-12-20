import os
import tempfile
import unittest
from unittest import mock

from narratives import (build_facts, generate_narrative_result, is_llm_enabled,
                        template_narrative, validate_grounded_narrative)

FACTS_PAYLOAD = {
    "symbol": "AAPL",
    "current_price": 195.0,
    "predictions": [{"horizon_days": 30, "predicted_price": 200.0,
                     "change_pct": 2.56, "low": 190.0, "high": 210.0}],
    "indicators": {"rsi_14": 55.0, "volatility_30d_annualized_pct": 22.5,
                   "volatility_regime": "normal", "trend": "up"},
}


class NarrativeGuardrailTests(unittest.TestCase):
    def test_guardrail_rejects_invented_numbers(self):
        with self.assertRaises(ValueError):
            validate_grounded_narrative("AAPL will hit 999.99 soon", [195.0, 2.5])

    def test_build_facts_and_template_deterministic(self):
        facts = build_facts(FACTS_PAYLOAD, fundamentals={"pe_ratio": 28.5})
        self.assertEqual(facts, build_facts(FACTS_PAYLOAD,
                                           fundamentals={"pe_ratio": 28.5}))
        self.assertEqual(facts["forecast"]["change_pct"], 2.56)
        self.assertEqual(facts["fundamentals"]["pe_ratio"], 28.5)
        text = template_narrative(facts)
        self.assertIn("AAPL", text)
        self.assertIn("2.56", text)
        self.assertEqual(text, template_narrative(facts))

    def test_flag_off_by_default_and_no_adapter_call(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(is_llm_enabled())
        calls = []
        res = generate_narrative_result(
            build_facts(FACTS_PAYLOAD), enabled=False,
            adapter=lambda p: calls.append(p) or "x")
        self.assertEqual(res["source"], "template")
        self.assertFalse(res["llm_enabled"])
        self.assertEqual(calls, [])

    def test_enabled_valid_llm_output_grounded(self):
        facts = build_facts(FACTS_PAYLOAD)
        res = generate_narrative_result(
            facts, enabled=True, llm_fn=lambda f: "AAPL at 195.0, up 2.56%.")
        self.assertEqual(res["source"], "llm")
        self.assertTrue(res["grounded"])

    def test_enabled_invented_number_falls_back(self):
        facts = build_facts(FACTS_PAYLOAD)
        res = generate_narrative_result(
            facts, enabled=True, llm_fn=lambda f: "AAPL will hit 999.99.")
        self.assertEqual(res["source"], "template_fallback")
        self.assertFalse(res["grounded"])
        self.assertIn("Unverified number", res["fallback_reason"])

    def test_adapter_failure_falls_back(self):
        def boom(prompt):
            raise RuntimeError("local model down")

        res = generate_narrative_result(build_facts(FACTS_PAYLOAD),
                                        enabled=True, adapter=boom)
        self.assertEqual(res["source"], "template_fallback")
        self.assertIn("local model down", res["fallback_reason"])


class NarrativeRouteTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        from app import create_app
        from market import MarketEngine
        self.app = create_app(db_path=tmp.name, market=MarketEngine(mode="simulated"),
                              start_live=False, auth_required=False)
        self.client = self.app.test_client()

    def test_route_template_by_default_and_no_network(self):
        calls = []
        self.app.config["NARRATIVE_ADAPTER"] = lambda p: calls.append(p) or "x"
        self.app.config["LLM_NARRATIVES_ENABLED"] = False
        res = self.client.get("/api/stocks/AAPL/narrative?horizon=30")
        self.assertEqual(res.status_code, 200, res.data[:300])
        d = res.get_json()
        self.assertEqual(d["source"], "template")
        self.assertIn("narrative", d)
        self.assertIn("forecast", d["facts"])
        self.assertEqual(calls, [])

    def test_route_llm_enabled_uses_adapter(self):
        self.app.config["NARRATIVE_ADAPTER"] = \
            lambda p: "Grounded summary without new numbers."
        self.app.config["LLM_NARRATIVES_ENABLED"] = True
        d = self.client.get("/api/stocks/AAPL/narrative").get_json()
        self.assertEqual(d["source"], "llm")
        self.assertTrue(d["grounded"])

    def test_route_validation(self):
        self.assertEqual(self.client.get("/api/stocks/NOPE/narrative").status_code, 404)
        self.assertEqual(
            self.client.get("/api/stocks/AAPL/narrative?horizon=3").status_code, 400)


if __name__ == "__main__":
    unittest.main()
