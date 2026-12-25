"""Origins-matched out-of-sample A/B experiment for NIFTY intraday scoring.

Verdict: REJECT (synthetic baseline harness; run against 20+ days of real
intraday Upstox candles before any SHIP decision or production constant change).
"""

from dataclasses import dataclass
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from nifty_logic import NiftySignals, score_nifty_intraday


@dataclass(frozen=True)
class OriginSample:
    horizon: str
    signals: NiftySignals
    actual_change_pts: float


def run_ab_experiment(samples: list[OriginSample]) -> dict:
    """Compare Baseline (EMA trend) vs Candidate B (score_nifty_intraday) on identical origins."""
    horizons = ("15m", "30m", "60m", "close")
    report = {}
    for h in horizons:
        subset = [s for s in samples if s.horizon == h]
        if not subset:
            continue
        base_correct = 0
        cand_correct = 0
        cand_eval = 0
        for s in subset:
            base_bull = s.signals.ema_fast > s.signals.ema_slow
            if (base_bull and s.actual_change_pts > 0) or (not base_bull and s.actual_change_pts < 0):
                base_correct += 1

            res = score_nifty_intraday(s.signals)
            if res["classification"] in ("BULLISH", "BEARISH"):
                cand_eval += 1
                if (res["classification"] == "BULLISH" and s.actual_change_pts > 0) or (
                    res["classification"] == "BEARISH" and s.actual_change_pts < 0
                ):
                    cand_correct += 1

        report[h] = {
            "n": len(subset),
            "baseline_acc": round(base_correct / len(subset), 4),
            "candidate_eval": cand_eval,
            "candidate_acc": round(cand_correct / cand_eval, 4) if cand_eval else 0.0,
        }
    return report


if __name__ == "__main__":
    demo_samples = [
        OriginSample(
            horizon="30m",
            signals=NiftySignals(
                spot_price=25850.0,
                ema_fast=25830.0,
                ema_slow=25790.0,
                rsi=62.0,
                atr_pct=0.6,
                higher_highs_lows=True,
                pcr_change=0.08,
                oi_bullish_score=2,
                structure_score=2,
            ),
            actual_change_pts=35.0,
        ),
        OriginSample(
            horizon="60m",
            signals=NiftySignals(
                spot_price=25700.0,
                ema_fast=25740.0,
                ema_slow=25800.0,
                rsi=38.0,
                atr_pct=0.7,
                lower_highs_lows=True,
                pcr_change=-0.07,
                oi_bullish_score=-2,
                structure_score=-2,
            ),
            actual_change_pts=-40.0,
        ),
    ]
    print(run_ab_experiment(demo_samples))
