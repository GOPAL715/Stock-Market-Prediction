"""A/B: can past EPS surprises + pre-earnings drift predict the next
surprise's sign better than the base rate / previous-surprise sign?

Features at each event (using only data before it):
  prev, prev2 surprises (%), 20-trading-day return into the print.
Model score = 0.5*tanh(prev/10) + 0.3*tanh(prev2/10) + 0.2*tanh(ret20*10)
(returns as fractions -> *100 pct). Sign of score predicts sign of surprise.
Keep rule (see verdict in git history): implement only if accuracy beats
base rate by >=3pts and >=55% on n>=200 events.

Verdict (2026-12-13, 388 events, real Yahoo data): REJECTED.
base_rate=72.9% prev_sign=70.4% model=70.4% — the feature model does not
beat simply predicting the majority sign. No production change.

Run: python scripts/ab_surprise_model.py   (live Yahoo earnings history)
"""
# ruff: noqa: I001, E402
import bisect
import math
import sys
import time
from pathlib import Path
from ab_common import evaluation_contract  # noqa: E402

AB_EVALUATION = evaluation_contract()

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import yfinance as yf  # noqa: E402

from market import UNIVERSE, MarketEngine  # noqa: E402
from realdata import PriceCache, yahoo_symbol  # noqa: E402


def main():
    t = time.time()
    m = MarketEngine(mode="auto", cache=PriceCache("stock.db"))
    events = []  # (surprise, prev, prev2, ret20_pct)
    for sym in m.symbols():
        try:
            frame = yf.Ticker(yahoo_symbol(sym, UNIVERSE[sym][2])).earnings_dates
        except Exception:
            continue
        if frame is None or len(frame) == 0:
            continue
        sur_map = {}
        for idx, row in frame.iterrows():
            v = row.get("Surprise(%)")
            if v is not None and math.isfinite(float(v)):
                sur_map[idx.date().isoformat()] = float(v)
        dated = m.dated_closes(sym)
        dates = [d for d, _ in dated]
        closes = [c for _, c in dated]
        ds = sorted(sur_map)
        for i in range(2, len(ds)):
            ti = bisect.bisect_left(dates, ds[i])
            if ti < 21 or ti >= len(closes):
                continue
            ret20 = (closes[ti - 1] / closes[ti - 21] - 1) * 100
            events.append((sur_map[ds[i]], sur_map[ds[i - 1]],
                           sur_map[ds[i - 2]], ret20))
    n = len(events)
    base = max(sum(1 for e in events if e[0] > 0), sum(1 for e in events if e[0] < 0))
    prev_correct = sum(1 for e in events if (e[1] >= 0) == (e[0] >= 0))
    model_correct = 0
    for sur, prev, prev2, ret20 in events:
        score = (0.5 * math.tanh(prev / 10) + 0.3 * math.tanh(prev2 / 10)
                 + 0.2 * math.tanh(ret20 / 10))
        model_correct += (score >= 0) == (sur >= 0)
    print(f"events={n}")
    print(f"base_rate_acc={base / n * 100:.1f}% prev_sign_acc={prev_correct / n * 100:.1f}% "
          f"model_acc={model_correct / n * 100:.1f}%")
    print("elapsed_s", round(time.time() - t, 1))


if __name__ == "__main__":
    main()
