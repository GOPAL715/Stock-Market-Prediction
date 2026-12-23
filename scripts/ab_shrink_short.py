"""A/B: shrinkage factors for 1d/7d predicted changes (step=10 origins).

Current production shrinks 30d x0.7 / 90d x0.5; 1d/7d are unshrunk.
This script measures whether short horizons also overshoot magnitude.

Verdict (2026-12-12, 226 origins): KEPT conservatively — 1d x0.8
(MAPE 1.58->1.55%) and 7d x0.7 (MAPE 4.26->4.08%), direction unchanged
by construction. Gains are small; factors chosen well above the
sample optimum (~0.5) to avoid meta-overfitting.

Run: python scripts/ab_shrink_short.py
"""
# ruff: noqa: I001, E402
import sys
import time
from pathlib import Path
from ab_common import evaluation_contract  # noqa: E402

AB_EVALUATION = evaluation_contract()

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from market import MarketEngine  # noqa: E402
from prediction import predict_symbol  # noqa: E402
from realdata import PriceCache  # noqa: E402

FACTORS = [1.0, 0.8, 0.7, 0.5]
HORIZONS = (1, 7)


def main():
    t = time.time()
    m = MarketEngine(mode="auto", cache=PriceCache("stock.db"))
    results = {h: {f: [] for f in FACTORS} for h in HORIZONS}
    for sym in m.symbols():
        dated = m.dated_closes(sym)
        closes = [c for _, c in dated]
        start = max(340, len(closes) - 360)
        for idx in range(start, len(closes) - 90, 10):
            p = predict_symbol(sym, closes[: idx + 1])
            base = closes[idx]
            for h in HORIZONS:
                e = next(x for x in p["predictions"] if x["horizon_days"] == h)
                actual = closes[idx + h]
                for f in FACTORS:
                    pred = base * (1 + e["change_pct"] * f / 100)
                    results[h][f].append(((pred >= base) == (actual >= base),
                                           abs(pred - actual) / actual * 100))
    for h, by_f in results.items():
        print(f"--- {h}d ---")
        for f, items in by_f.items():
            dirp = round(sum(c for c, _ in items) / len(items) * 100, 1)
            mape = round(sum(a for _, a in items) / len(items), 2)
            print(f"shrink={f}: n={len(items)} dir={dirp}% mape={mape}%")
    print("elapsed_s", round(time.time() - t, 1))


if __name__ == "__main__":
    main()
