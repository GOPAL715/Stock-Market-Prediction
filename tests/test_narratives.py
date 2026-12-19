import unittest

from narratives import generate_narrative, validate_grounded_narrative


class NarrativeGuardrailTests(unittest.TestCase):
    def test_guardrail_rejects_invented_numbers(self):
        with self.assertRaises(ValueError):
            validate_grounded_narrative("AAPL will hit 999.99 soon", [195.0, 2.5])

    def test_grounded_llm_and_fallback(self):
        ctx = {"symbol": "AAPL", "last_price": 195.0, "predicted_change_pct": 2.5}
        self.assertEqual(
            generate_narrative(ctx, llm_fn=lambda c: "AAPL at 195.0 (+2.5%)."),
            "AAPL at 195.0 (+2.5%).",
        )
        with self.assertRaises(ValueError):
            generate_narrative(ctx, llm_fn=lambda c: "AAPL at 195.0 (+99.0%).")


if __name__ == "__main__":
    unittest.main()
