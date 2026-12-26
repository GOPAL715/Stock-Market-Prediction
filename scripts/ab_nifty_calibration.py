"""Out-of-sample empirical probability calibration for NIFTY intraday scores (#209).

Verdict: REJECT (synthetic baseline harness; run on 20+ days of historical
Upstox intraday candles before any SHIP decision or production constant change).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from nifty_logic import NiftySignals, score_nifty_intraday


def calibrate_score_bins(samples: list[tuple[NiftySignals, float]]) -> dict:
    """Compute observed win-rate per score bucket on out-of-sample origins."""
    bins: dict[str, dict[str, int]] = {
        "strong_bullish_(>=7)": {"wins": 0, "total": 0},
        "moderate_bullish_(4..6)": {"wins": 0, "total": 0},
        "moderate_bearish_(-6..-4)": {"wins": 0, "total": 0},
        "strong_bearish_(<=-7)": {"wins": 0, "total": 0},
    }
    for sig, actual_change_pts in samples:
        res = score_nifty_intraday(sig)
        score = res["score"]
        if score >= 7:
            key = "strong_bullish_(>=7)"
            win = actual_change_pts > 0
        elif 4 <= score <= 6:
            key = "moderate_bullish_(4..6)"
            win = actual_change_pts > 0
        elif -6 <= score <= -4:
            key = "moderate_bearish_(-6..-4)"
            win = actual_change_pts < 0
        elif score <= -7:
            key = "strong_bearish_(<=-7)"
            win = actual_change_pts < 0
        else:
            continue
        bins[key]["total"] += 1
        if win:
            bins[key]["wins"] += 1

    return {
        k: {
            "total": v["total"],
            "wins": v["wins"],
            "win_rate_pct": round((v["wins"] / v["total"]) * 100.0, 2) if v["total"] else 0.0,
        }
        for k, v in bins.items()
    }


if __name__ == "__main__":
    demo = [
        (
            NiftySignals(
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
            30.0,
        )
    ]
    print(calibrate_score_bins(demo))
