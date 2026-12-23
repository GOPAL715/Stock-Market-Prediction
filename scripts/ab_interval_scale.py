"""A/B: global interval scale for nominal 80% forecast intervals.

Coverage at step=10 origins (226/symbol set, real cached Yahoo data):
  scale 1.0: 1d 83.6%  7d 84.1%  30d 89.4%  90d 90.7%   (over-covering)
  scale 0.9: 1d 81.0%  7d 79.6%  30d 85.0%  90d 85.8%   <- shipped (INTERVAL_SCALE)
  scale 0.85: 1d 78.8% 7d 77.4%  30d 81.9%  90d 84.5%
By-confidence coverage was uniform (Low 87.5% on the denser sample), so no
confidence-based widening was applied. Run: python scripts/ab_interval_scale.py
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

SCALES = [1.0, 0.9, 0.85, 0.8, 0.7]


def main():
    t = time.time()
    m = MarketEngine(mode="auto", cache=PriceCache("stock.db"))
    res = {h: {s: [] for s in SCALES} for h in (1, 7, 30, 90)}
    for sym in m.symbols():
        dated = m.dated_closes(sym)
        closes = [c for _, c in dated]
        start = max(340, len(closes) - 360)
        for idx in range(start, len(closes) - 90, 10):
            p = predict_symbol(sym, closes[: idx + 1])
            for e in p["predictions"]:
                h = e["horizon_days"]
                actual = closes[idx + h]
                pred = e["predicted_price"]
                for s in SCALES:
                    lo = pred * math.exp(math.log(e["low"] / pred) * s)
                    hi = pred * math.exp(math.log(e["high"] / pred) * s)
                    res[h][s].append(lo <= actual <= hi)
    for h, by_s in res.items():
        print(f"h={h}d", {s: round(sum(v) / len(v) * 100, 1) for s, v in by_s.items()})
    print("elapsed_s", round(time.time() - t, 1))


if __name__ == "__main__":
    main()
