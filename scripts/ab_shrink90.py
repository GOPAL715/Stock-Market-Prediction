"""A/B experiment: shrink long-horizon predicted change toward zero.

Variants scale the predicted change_pct by a factor (sign preserved, so
directional accuracy is unchanged by construction; only MAPE moves).
Denser origins (step=10) on real cached Yahoo data.

Verdict (2026-12-12, 226 origins): KEPT as v6 with conservative factors
30d x0.7 (MAPE 8.30->7.87%) and 90d x0.5 (MAPE 14.17->12.74%); the
sample-optimal ~0.3 was deliberately not taken (meta-overfitting guard).
Ensemble directional accuracy unchanged by construction.

Run: python scripts/ab_shrink90.py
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

FACTORS = [1.0, 0.7, 0.5, 0.3]


def main():
    t = time.time()
    m = MarketEngine(mode="auto", cache=PriceCache("stock.db"))
    results = {h: {f: [] for f in FACTORS} for h in (30, 90)}
    for sym in m.symbols():
        dated = m.dated_closes(sym)
        closes = [c for _, c in dated]
        start = max(340, len(closes) - 360)
        for idx in range(start, len(closes) - 90, 10):
            p = predict_symbol(sym, closes[: idx + 1])
            for h in (30, 90):
                e = next(x for x in p["predictions"] if x["horizon_days"] == h)
                base, actual = closes[idx], closes[idx + h]
                for f in FACTORS:
                    pred = base * (1 + e["change_pct"] * f / 100)
                    results[h][f].append(((pred >= base) == (actual >= base),
                                           abs(pred - actual) / actual * 100))
    for h, by_f in results.items():
        print(f"--- horizon {h}d ---")
        for f, items in by_f.items():
            dirp = round(sum(c for c, _ in items) / len(items) * 100, 1)
            mape = round(sum(a for _, a in items) / len(items), 2)
            print(f"shrink={f}: n={len(items)} dir={dirp}% mape={mape}%")
    print("elapsed_s", round(time.time() - t, 1))


if __name__ == "__main__":
    main()
