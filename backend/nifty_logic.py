"""NIFTY 50 intraday financial logic, market regime, and experimental -10..+10 scoring."""

from dataclasses import dataclass

REGIMES = (
    "TRENDING_UP",
    "TRENDING_DOWN",
    "SIDEWAYS",
    "HIGH_VOLATILITY",
    "UNCLEAR",
)


@dataclass(frozen=True)
class NiftySignals:
    """Normalized intraday inputs for NIFTY 50 spot + options."""

    spot_price: float
    ema_fast: float
    ema_slow: float
    rsi: float
    atr_pct: float
    higher_highs_lows: bool = False
    lower_highs_lows: bool = False
    pcr_change: float = 0.0
    oi_bullish_score: int = 0  # -3 to +3
    structure_score: int = 0   # -2 to +2
    data_valid: bool = True


def classify_regime(signals: NiftySignals) -> str:
    """Classify broader NIFTY market condition before directional scoring."""
    if not signals.data_valid or signals.spot_price <= 0:
        return "UNCLEAR"
    if signals.atr_pct >= 1.5:
        return "HIGH_VOLATILITY"
    if signals.higher_highs_lows and signals.ema_fast > signals.ema_slow and signals.rsi >= 55:
        return "TRENDING_UP"
    if signals.lower_highs_lows and signals.ema_fast < signals.ema_slow and signals.rsi <= 45:
        return "TRENDING_DOWN"
    if 42 <= signals.rsi <= 58 and abs(signals.ema_fast - signals.ema_slow) / signals.spot_price < 0.002:
        return "SIDEWAYS"
    return "UNCLEAR"


def _clamp(val: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(val)))


def score_nifty_intraday(signals: NiftySignals) -> dict:
    """Compute experimental -10..+10 financial score and classification.

    Factor weights:
    - Price trend / EMA positioning: -2..+2
    - Options positioning: -3..+3
    - PCR shift: -1..+1
    - RSI momentum: -2..+2
    - Market structure: -2..+2
    """
    regime = classify_regime(signals)
    if not signals.data_valid or regime == "UNCLEAR":
        return {
            "regime": regime,
            "score": 0,
            "classification": "NO_SIGNAL",
            "confidence": "LOW",
            "factors": {},
            "reason": "insufficient or conflicting market evidence",
        }

    # 1. Price trend / EMA positioning (-2..+2)
    if signals.ema_fast > signals.ema_slow and signals.spot_price > signals.ema_fast:
        ema_score = 2
    elif signals.ema_fast > signals.ema_slow:
        ema_score = 1
    elif signals.ema_fast < signals.ema_slow and signals.spot_price < signals.ema_fast:
        ema_score = -2
    elif signals.ema_fast < signals.ema_slow:
        ema_score = -1
    else:
        ema_score = 0

    # 2. Options positioning (-3..+3)
    options_score = _clamp(signals.oi_bullish_score, -3, 3)

    # 3. PCR shift (-1..+1)
    if signals.pcr_change >= 0.05:
        pcr_score = 1
    elif signals.pcr_change <= -0.05:
        pcr_score = -1
    else:
        pcr_score = 0

    # 4. RSI momentum (-2..+2)
    if signals.rsi >= 60:
        rsi_score = 2
    elif signals.rsi >= 53:
        rsi_score = 1
    elif signals.rsi <= 40:
        rsi_score = -2
    elif signals.rsi <= 47:
        rsi_score = -1
    else:
        rsi_score = 0

    # 5. Market structure (-2..+2)
    struct_score = _clamp(signals.structure_score, -2, 2)

    total = ema_score + options_score + pcr_score + rsi_score + struct_score

    if regime == "HIGH_VOLATILITY" and abs(total) < 5:
        classification = "NO_SIGNAL"
        confidence = "LOW"
    elif total >= 4:
        classification = "BULLISH"
        confidence = "HIGH" if total >= 7 else "MODERATE"
    elif total <= -4:
        classification = "BEARISH"
        confidence = "HIGH" if total <= -7 else "MODERATE"
    elif regime == "SIDEWAYS" and abs(total) <= 2:
        classification = "SIDEWAYS"
        confidence = "MODERATE"
    else:
        classification = "NO_SIGNAL"
        confidence = "LOW"

    return {
        "regime": regime,
        "score": total,
        "classification": classification,
        "confidence": confidence,
        "factors": {
            "ema": ema_score,
            "options": options_score,
            "pcr": pcr_score,
            "rsi": rsi_score,
            "structure": struct_score,
        },
        "reason": f"regime={regime}, score={total}/10",
    }

