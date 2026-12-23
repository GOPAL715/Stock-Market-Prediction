"""A/B: per-horizon interval recalibration vs current INTERVAL_SCALE=0.9.

Identical walk-forward origins (same grid as tracking backfill:
MIN_TRAIN warmup, LOOKBACK window, STEP spacing) on the 40 core symbols.
Split-half protocol: fit a width multiplier per horizon on the first
half of origins (by time), then score coverage error |coverage-80| on
the second half for (a) current intervals and (b) recalibrated widths.

Keep rule: ship a per-horizon scale only if the recalibrated width
beats current coverage error on >=3 of 4 horizons AND aggregate error
improves by >=2pts. Otherwise experiment-only (see git history).

Verdict (2026-12-15, 40 core symbols, 117 origins/horizon, split-half):
REJECTED. 1d err 8.1->9.8 (lose), 7d 1.4->1.4 (tie/lose), 30d 8.1->0.3
(WIN), 90d 8.1->3.1 (WIN); aggregate gain 2.80pts but only 2/4 horizon
wins, below the keep-rule. Long-horizon intervals run ~88% coverage
(slightly wide) but the fitted shrink did not generalize at short
horizons. Current INTERVAL_SCALE=0.9 kept; no production change.

Confirmation (2026-12-16, enlarged sample, 492 origins/horizon):
REJECTED again — 3/4 horizon wins (30d err 6.2->3.6, 90d 4.1->1.3,
1d 2.8->1.5, 7d tie) but aggregate gain 1.67pts < 2.0 keep-rule, and
fitted multipliers moved between samples (30d 0.9->0.85, 90d 0.9->0.95,
1d 1.2->1.05): the fits are noise-dominated. Long horizons do run wide
(84-86% coverage) but no stable per-horizon scale exists to ship.

Run: python scripts/ab_interval_recalibration.py
"""
# ruff: noqa: I001, E402
import sys
import time
from pathlib import Path
from ab_common import evaluation_contract  # noqa: E402

AB_EVALUATION = evaluation_contract()

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from market import MarketEngine  # noqa: E402
from prediction import HORIZONS, INTERVAL_SCALE, predict_symbol  # noqa: E402
from tracking import LOOKBACK, MIN_TRAIN, STEP  # noqa: E402

MAX_SYMBOLS = 150  # enlarged confirmation sample (was 40 core symbols)

CANDIDATES = [round(0.60 + 0.05 * i, 2) for i in range(19)]  # 0.60..1.50


def coverage(records, mult):
    """records: (pred, halfwidth, actual). Coverage at width multiplier."""
    if not records:
        return None
    hit = sum(1 for pred, hw, act in records if abs(act - pred) <= hw * mult)
    return hit / len(records) * 100


def main():
    t0 = time.time()
    engine = MarketEngine(mode="auto")
    origins = {h: [] for h in HORIZONS}  # (pred, halfwidth, actual)
    used = 0
    for sym in engine.symbols():
        if used >= MAX_SYMBOLS:
            break
        dated = engine.dated_closes(sym) or []
        closes = [c for _, c in dated]
        if len(closes) < MIN_TRAIN + max(HORIZONS):
            continue
        used += 1
        start = max(MIN_TRAIN, len(closes) - LOOKBACK)
        for idx in range(start, len(closes) - max(HORIZONS), STEP):
            try:
                p = predict_symbol(sym, closes[:idx + 1])
            except ValueError:
                continue
            for e in p["predictions"]:
                h = e["horizon_days"]
                hw = (e["high"] - e["low"]) / 2
                origins[h].append((e["predicted_price"], hw, closes[idx + h]))
    print("origins: " + ", ".join(f"{h}d={len(origins[h])}" for h in HORIZONS))
    wins = cur_err_total = new_err_total = 0.0
    for h in HORIZONS:
        recs = sorted(origins[h])
        half = len(recs) // 2
        train, test = recs[:half], recs[half:]
        if len(test) < 20:
            print(f"{h}d: insufficient test origins ({len(test)})")
            continue
        best_m = min(CANDIDATES, key=lambda m: abs((coverage(train, m) or 80) - 80))
        cur_cov = coverage(test, 1.0)
        new_cov = coverage(test, best_m)
        cur_err, new_err = abs(cur_cov - 80), abs(new_cov - 80)
        cur_err_total += cur_err
        new_err_total += new_err
        win = new_err < cur_err
        wins += 1 if win else 0
        print(f"{h}d: n_test={len(test)} fitted_mult={best_m} "
              f"current_cov={cur_cov:.1f}% (err {cur_err:.1f}) "
              f"recal_cov={new_cov:.1f}% (err {new_err:.1f}) "
              f"{'WIN' if win else 'lose'}")
    aggregate_gain = (cur_err_total - new_err_total) / max(1, len(HORIZONS))
    verdict = "SHIP" if wins >= 3 and aggregate_gain >= 2 else "REJECT"
    print(f"horizon_wins={wins}/4 aggregate_err_gain={aggregate_gain:.2f}pts "
          f"current_interval_scale={INTERVAL_SCALE} verdict={verdict}")
    print("elapsed_s", round(time.time() - t0, 1))


if __name__ == "__main__":
    main()
