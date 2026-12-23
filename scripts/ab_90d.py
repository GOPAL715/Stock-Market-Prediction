"""A/B experiment: 90-day specialist variants on denser origins (step=10).

Variants for the 90d forecast only:
  A current   per-horizon inverse-RMSE weights (all models)
  B no-fastmom  renormalize 90d weights excluding fastmom
  C long-only   renormalize among {drift, linear} only
  D linear-only the linear model alone

Run from repo root:  python scripts/ab_90d.py

Verdict (2026-12-12, real Yahoo data, 226 denser origins):
  A_current     dir=54.9% mape=14.17%   <- kept (v5 unchanged)
  B_no_fastmom  dir=54.0% mape=14.62%
  C_long_only   dir=53.1% mape=15.35%
  D_linear_only dir=54.0% mape=16.96%
All specialist variants lost to the current per-horizon blend at 90d.
(An earlier step-30 sample had suggested 48.9% at 90d — that was noise.)
"""
# ruff: noqa: I001, E402
import math
import sys
import time
from pathlib import Path
from ab_common import evaluation_contract  # noqa: E402

AB_EVALUATION = evaluation_contract()

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from market import MarketEngine
from prediction import MODEL_NAMES, _backtest, _model_paths
from realdata import PriceCache


def geo(paths, weights, day):
    return math.exp(sum(weights[m] * math.log(paths[m][day - 1]) for m in weights))


def variant_weights(w90, keep):
    tot = sum(w90[m] for m in keep)
    return {m: (w90[m] / tot if m in keep else 0.0) for m in MODEL_NAMES}


def main():
    t = time.time()
    m = MarketEngine(mode="auto", cache=PriceCache("stock.db"))
    variants = {"A_current": [], "B_no_fastmom": [], "C_long_only": [], "D_linear_only": []}
    for sym in m.symbols():
        dated = m.dated_closes(sym)
        closes = [c for _, c in dated]
        start = max(340, len(closes) - 360)
        for idx in range(start, len(closes) - 90, 10):
            train = closes[: idx + 1]
            paths = _model_paths(train, horizon=90)
            _, _, _, extra = _backtest(train)
            w90 = extra["weights_by_horizon"][90]
            actual = closes[idx + 90]
            base = closes[idx]
            preds = {
                "A_current": geo(paths, w90, 90),
                "B_no_fastmom": geo(paths, variant_weights(
                    w90, [x for x in MODEL_NAMES if x != "fastmom"]), 90),
                "C_long_only": geo(paths, variant_weights(w90, ["drift", "linear"]), 90),
                "D_linear_only": paths["linear"][89],
            }
            for name, pred in preds.items():
                variants[name].append((
                    (pred >= base) == (actual >= base),
                    abs(pred - actual) / actual * 100))
    for name, items in variants.items():
        dirp = round(sum(c for c, _ in items) / len(items) * 100, 1)
        mape = round(sum(a for _, a in items) / len(items), 2)
        print(f"{name:14s} n={len(items)} dir={dirp}% mape={mape}%")
    print("elapsed_s", round(time.time() - t, 1))


if __name__ == "__main__":
    main()
