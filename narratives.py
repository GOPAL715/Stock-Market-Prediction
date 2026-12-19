"""Opt-in grounded local-LLM narrative generator with numeric guardrail (4.2)."""
import re


def _extract_numbers(text):
    return [float(m) for m in re.findall(r"-?\d+(?:\.\d+)?", str(text or ""))]


def validate_grounded_narrative(text, allowed_numbers, tol=0.02):
    """Reject any narrative containing numbers not present in allowed_numbers."""
    allowed = [float(x) for x in (allowed_numbers or [])]
    for num in _extract_numbers(text):
        if not any(abs(num - a) <= tol for a in allowed):
            raise ValueError(f"Unverified number in narrative: {num}")
    return str(text).strip()


def generate_narrative(context, llm_fn=None):
    """Generate a grounded summary from context dict; rejects invented numbers."""
    sym = context.get("symbol", "")
    price = round(float(context.get("last_price", 0.0)), 2)
    chg = round(float(context.get("predicted_change_pct", 0.0)), 2)
    allowed = [price, chg] + [float(v) for v in (context.get("extra_numbers") or [])]
    if llm_fn is not None:
        raw = llm_fn(context)
        return validate_grounded_narrative(raw, allowed)
    direction = "up" if chg >= 0 else "down"
    return f"{sym} is at {price}, projected {direction} {chg}%."
