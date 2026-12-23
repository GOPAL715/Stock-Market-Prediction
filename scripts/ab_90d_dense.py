"""Denser-origin (step=10 -> step=5) check of 90d shrinkage on real data.

Current production shrinks 90d log-change by 0.5. This script recovers the
raw (unshrunk) prediction and compares factors relative to raw.

Run: python scripts/ab_90d_dense.py

Verdict (422 origins, step=5): shrinkage confirmed — production 0.5x gives
MAPE 12.87% vs raw 14.26% (direction unchanged 52.4%); plateau optimum
0.2-0.35x (12.6%) not taken (meta-overfitting guard). No code change.
"""
# ruff: noqa: I001, E402
import math
import sys
import time
from pathlib import Path
from ab_common import evaluation_contract  # noqa: E402

AB_EVALUATION = evaluation_contract()

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from market import MarketEngine  # noqa: E402
from prediction import predict_symbol  # noqa: E402
from realdata import PriceCache  # noqa: E402

FACTORS = [1.0, 0.7, 0.5, 0.35, 0.2]  # relative to RAW (unshrunk) change


def main():
    t = time.time()
    m = MarketEngine(mode="auto", cache=PriceCache("stock.db"))
    res = {f: [] for f in FACTORS}
    for sym in m.symbols():
        dated = m.dated_closes(sym)
        closes = [c for _, c in dated]
        start = max(340, len(closes) - 360)
        for idx in range(start, len(closes) - 90, 5):
            p = predict_symbol(sym, closes[: idx + 1])
            e = next(x for x in p["predictions"] if x["horizon_days"] == 90)
            base, actual = closes[idx], closes[idx + 90]
            # Undo production shrink (0.5 in log space) to recover raw pred.
            raw_pred = base * math.exp(math.log(e["predicted_price"] / base) / 0.5)
            for f in FACTORS:
                pred = base * math.exp(math.log(raw_pred / base) * f)
                res[f].append(((pred >= base) == (actual >= base),
                               abs(pred - actual) / actual * 100))
    for f, items in res.items():
        dirp = round(sum(c for c, _ in items) / len(items) * 100, 1)
        mape = round(sum(a for _, a in items) / len(items), 2)
        print(f"factor_vs_raw={f}: n={len(items)} dir={dirp}% mape={mape}%")
    print("elapsed_s", round(time.time() - t, 1))


if __name__ == "__main__":
    main()
