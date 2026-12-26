"""Opt-in grounded local-LLM narrative generator with numeric guardrail (4.2).

Off by default: no network calls happen unless the feature flag is enabled
(``STOCK_LLM_NARRATIVES=1`` or an explicit ``enabled=True``). In all other
cases, and whenever an LLM response contains an unverified number or fails,
a deterministic template built only from the facts payload is used.
"""
import json
import math
import os
import re
import urllib.request

DEFAULT_LOCAL_URL = "http://127.0.0.1:11434/api/generate"
DEFAULT_LOCAL_MODEL = "llama3.2"


def _extract_numbers(text):
    return [float(m) for m in re.findall(r"-?\d+(?:\.\d+)?", str(text or ""))]


def _collect_numbers(obj, out=None):
    """Collect finite numeric leaves (and their absolute values) from facts."""
    if out is None:
        out = []
    if isinstance(obj, bool) or obj is None:
        return out
    if isinstance(obj, (int, float)):
        try:
            v = float(obj)
        except (TypeError, ValueError):
            return out
        if math.isfinite(v):
            out.append(v)
            out.append(abs(v))
        return out
    if isinstance(obj, dict):
        for v in obj.values():
            _collect_numbers(v, out)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _collect_numbers(v, out)
    return out


def allowed_numbers_for(facts):
    """Numbers that a grounded narrative may cite (all numeric facts)."""
    return _collect_numbers(facts)


def validate_grounded_narrative(text, allowed_numbers, tol=0.02):
    """Reject any narrative containing numbers not present in allowed_numbers."""
    allowed = [float(x) for x in (allowed_numbers or []) if x is not None]
    for num in _extract_numbers(text):
        if not any(abs(num - a) <= tol for a in allowed):
            raise ValueError(f"Unverified number in narrative: {num}")
    return str(text).strip()


def _clean_num(value, digits=2):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(v):
        return None
    return round(v, digits)


def _pick(row, keys):
    row = row or {}
    return {k: row.get(k) for k in keys if row.get(k) is not None}


def build_facts(forecast, fundamentals=None, risk=None, horizon_days=30):
    """Build the grounded facts payload: forecast, drivers, fundamentals, risk.

    ``forecast`` is a prediction payload (or a mapping containing one under
    ``prediction``). Only values that are actually present are copied; every
    section key exists so downstream prompts/templates are stable.
    """
    payload = forecast or {}
    if isinstance(payload.get("prediction"), dict):
        payload = payload["prediction"]
    predictions = payload.get("predictions") or []
    pred = next((p for p in predictions
                 if p.get("horizon_days") == horizon_days),
                predictions[0] if predictions else {}) or {}
    indicators = payload.get("indicators") or {}
    forecast_section = {
        "symbol": payload.get("symbol"),
        "horizon_days": pred.get("horizon_days", horizon_days),
        "current_price": _clean_num(
            payload.get("current_price", payload.get("last_price"))),
        "predicted_price": _clean_num(pred.get("predicted_price")),
        "change_pct": _clean_num(pred.get("change_pct")),
        "low": _clean_num(pred.get("low")),
        "high": _clean_num(pred.get("high")),
        "signal": payload.get("signal"),
        "confidence": payload.get("confidence"),
        "model_version": payload.get("model_version"),
    }
    if payload.get("drivers") is not None:
        drivers_section = payload.get("drivers")
    else:
        # Graceful derivation when the explainability payload is absent.
        derived = {}
        for key in ("rsi_14", "volatility_30d_annualized_pct",
                    "volatility_regime", "trend", "trend_strength"):
            if indicators.get(key) is not None:
                derived[key] = indicators[key]
        drivers_section = derived
    fund_section = _pick(fundamentals, (
        "pe_ratio", "market_cap", "dividend_yield", "target_mean",
        "target_upside_pct", "recommendation_mean", "analyst_count",
        "return_on_equity_pct", "debt_to_equity", "revenue_growth_pct",
        "profit_growth_pct", "profit_margin_pct", "industry",
    ))
    risk_section = {
        "volatility_30d_annualized_pct":
            indicators.get("volatility_30d_annualized_pct"),
        "volatility_regime": indicators.get("volatility_regime"),
        "volatility_percentile": indicators.get("volatility_percentile"),
        "trend": indicators.get("trend"),
        "pct_from_52w_high": indicators.get("pct_from_52w_high"),
        "rsi_14": indicators.get("rsi_14"),
        "low": _clean_num(pred.get("low")),
        "high": _clean_num(pred.get("high")),
    }
    if payload.get("beta_vs_country"):
        risk_section["beta"] = _clean_num(
            payload["beta_vs_country"].get("beta"))
        risk_section["correlation"] = _clean_num(
            payload["beta_vs_country"].get("correlation"))
    if isinstance(risk, dict):
        risk_section.update({k: v for k, v in risk.items() if v is not None})
    risk_section = {k: v for k, v in risk_section.items() if v is not None}
    return {
        "forecast": forecast_section,
        "drivers": drivers_section,
        "fundamentals": fund_section,
        "risk": risk_section,
    }


def build_prompt(facts):
    """Deterministic prompt template grounded strictly on the facts payload."""
    return (
        "You write a short, neutral, factual market summary for a stock page.\n"
        "Use ONLY numbers present in the FACTS JSON below; do not calculate or "
        "invent any new number, percentage, date or target. If a value is "
        "missing, say it is unavailable. Keep it under 120 words and do not "
        "give investment advice.\n\n"
        "FACTS:\n" + json.dumps(facts, sort_keys=True, default=str) + "\n\n"
        "Summary:"
    )


def template_narrative(facts):
    """Deterministic fallback using only numbers present in ``facts``."""
    facts = facts if isinstance(facts, dict) else {}
    fc = facts.get("forecast") or {}
    sym = fc.get("symbol") or facts.get("symbol") or ""
    parts = []
    chg = _clean_num(fc.get("change_pct"))
    price = _clean_num(fc.get("current_price"))
    pred = _clean_num(fc.get("predicted_price"))
    horizon = fc.get("horizon_days")
    if sym and price is not None and chg is not None:
        direction = "up" if chg >= 0 else "down"
        lead = f"{sym} is at {price}, projected {direction} {chg}% over {horizon} days"
        if pred is not None:
            lead += f" (target {pred})"
        parts.append(lead + ".")
    elif sym:
        parts.append(f"{sym}: forecast facts available, but price/change are unavailable.")
    low, high = _clean_num(fc.get("low")), _clean_num(fc.get("high"))
    if low is not None and high is not None:
        parts.append(f"The 80% interval spans {low} to {high}.")
    drivers = facts.get("drivers") or {}
    if isinstance(drivers, dict):
        contrib = drivers.get("contributions_pct") if isinstance(
            drivers.get("contributions_pct"), dict) else drivers
        numeric = [(k, _clean_num(v)) for k, v in contrib.items()
                   if isinstance(v, (int, float)) and not isinstance(v, bool)]
        numeric = [(k, v) for k, v in numeric if v is not None]
        if numeric:
            top = max(numeric, key=lambda kv: abs(kv[1]))
            parts.append(f"Largest forecast driver: {top[0]} ({top[1]}%).")
    fundamentals = facts.get("fundamentals") or {}
    pe = _clean_num(fundamentals.get("pe_ratio"), 1)
    upside = _clean_num(fundamentals.get("target_upside_pct"))
    if pe is not None or upside is not None:
        f_parts = []
        if pe is not None:
            f_parts.append(f"P/E {pe}")
        if upside is not None:
            f_parts.append(f"analyst target upside {upside}%")
        parts.append("Fundamentals: " + ", ".join(f_parts) + ".")
    risk = facts.get("risk") or {}
    vol = _clean_num(risk.get("volatility_30d_annualized_pct"), 1)
    regime = risk.get("volatility_regime")
    if vol is not None:
        parts.append(f"30d annualized volatility is {vol}%"
                     + (f" ({regime} regime)." if regime else "."))
    if not parts:
        parts.append("Insufficient facts for a narrative summary.")
    return " ".join(parts)


def is_llm_enabled(flag=None):
    """Feature flag, OFF by default. Explicit flag overrides env."""
    if flag is not None:
        return bool(flag)
    raw = (os.environ.get("STOCK_LLM_NARRATIVES")
           or os.environ.get("STOCK_NARRATIVES_ENABLED") or "").strip().lower()
    return raw in {"1", "true", "yes", "on", "local"}


def local_model_adapter(prompt, url=None, model=None, timeout=10):
    """Optional local-only model adapter (Ollama-style HTTP API). Only called
    when the narrative feature flag is enabled."""
    endpoint = url or os.environ.get("STOCK_LLM_URL") or DEFAULT_LOCAL_URL
    model_name = model or os.environ.get("STOCK_LLM_MODEL") or DEFAULT_LOCAL_MODEL
    body = json.dumps({"model": model_name, "prompt": prompt, "stream": False}).encode("utf-8")
    req = urllib.request.Request(
        endpoint, data=body, headers={"Content-Type": "application/json"},
        method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data.get("response") or data.get("text") or ""


def generate_narrative_result(facts, llm_fn=None, enabled=None,
                              adapter=None):
    """Return {narrative, source, grounded, fallback_reason?}.

    Disabled -> deterministic template; enabled -> invoke adapter/llm_fn and
    validate every numeric token against the facts; any validation failure or
    adapter error falls back deterministically to the template."""
    facts = facts if isinstance(facts, dict) else {}
    if isinstance(facts.get("facts"), dict) and "forecast" not in facts:
        facts = facts["facts"]
    enabled = is_llm_enabled() if enabled is None else bool(enabled)
    allowed = allowed_numbers_for(facts)
    fallback = template_narrative(facts)
    if not enabled:
        return {"narrative": fallback, "source": "template",
                "grounded": False, "llm_enabled": False,
                "fallback_reason": "disabled"}
    try:
        if llm_fn is not None:
            raw = llm_fn(facts)
        else:
            fn = adapter or local_model_adapter
            raw = fn(build_prompt(facts))
        text = validate_grounded_narrative(raw, allowed)
        return {"narrative": text, "source": "llm", "grounded": True,
                "llm_enabled": True, "fallback_reason": None}
    except Exception as exc:  # validation, adapter or network failure
        return {"narrative": fallback, "source": "template_fallback",
                "grounded": False, "llm_enabled": True,
                "fallback_reason": str(exc)}


def generate_narrative(context, llm_fn=None, enabled=None):
    """Generate a grounded summary from a facts/context dict.

    Kept for backwards compatibility: returns the narrative string. When the
    flag is off, or the candidate response invents a number, the deterministic
    template fallback is returned instead of an exception."""
    return generate_narrative_result(
        context, llm_fn=llm_fn, enabled=enabled)["narrative"]

