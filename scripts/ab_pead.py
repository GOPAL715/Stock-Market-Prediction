"""A/B experiment: post-earnings drift (PEAD) adjustment.

Hypothesis: after an earnings surprise, prices drift in the surprise
direction for ~30 trading days. Variant: add clamp(surprise% * coeff)
percentage points (capped ±8) to the 30d predicted change when the last
earnings are within 30 trading days (scaled by sqrt(h/30) per horizon).

Run: python scripts/ab_pead.py   (uses live Yahoo earnings history)

Verdict (2026-12-12, real data, 226 origins step=10, 113 within 30 trading
days of earnings): REJECTED. The adjustment monotonically worsened 30d
direction (58.4% base -> 52.2%/49.6%/46.9% at coeffs 0.1/0.2/0.3) and MAPE;
the ensemble already captures post-earnings momentum (recent-earnings
origins score *above* average before any adjustment). No production change.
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

from market import MarketEngine  # noqa: E402
from prediction import HORIZONS, predict_symbol  # noqa: E402
from realdata import PriceCache, yahoo_symbol  # noqa: E402


def surprises_by_symbol(engine):
    out = {}
    for sym in engine.symbols():
        from market import UNIVERSE
        try:
            frame = yf.Ticker(yahoo_symbol(sym, UNIVERSE[sym][2])).earnings_dates
        except Exception:
            continue
        if frame is None or len(frame) == 0:
            continue
        m = {}
        for idx, row in frame.iterrows():
            sur = row.get("Surprise(%)")
            if sur is not None and math.isfinite(float(sur)):
                m[idx.date().isoformat()] = float(sur)
        if m:
            out[sym] = m
    return out


def main():
    t = time.time()
    m = MarketEngine(mode="auto", cache=PriceCache("stock.db"))
    sur_map = surprises_by_symbol(m)
    print("symbols with surprise history:", len(sur_map), "fetch_s", round(time.time() - t, 1))
    coeffs = [0.0, 0.1, 0.2, 0.3]
    # results[coeff][h] = [(correct, ape)] over origins with recent earnings
    recent = {c: {h: [] for h in HORIZONS} for c in coeffs}
    overall30 = {c: [] for c in coeffs}
    for sym, sur in sur_map.items():
        dated = m.dated_closes(sym)
        dates = [d for d, _ in dated]
        closes = [c for _, c in dated]
        earn_dates = sorted(sur)
        start = max(340, len(closes) - 360)
        for idx in range(start, len(closes) - 90, 10):
            ei = bisect.bisect_right(earn_dates, dates[idx]) - 1
            if ei < 0:
                continue
            earn_date = earn_dates[ei]
            ti = bisect.bisect_left(dates, earn_date)  # first trading day >= earnings
            days_since = idx - ti
            p = predict_symbol(sym, closes[: idx + 1])
            base = closes[idx]
            for e in p["predictions"]:
                h = e["horizon_days"]
                actual = closes[idx + h]
                act_change = (actual / base - 1) * 100
                for c in coeffs:
                    adj = 0.0
                    if c and days_since <= 30:
                        adj = max(-8.0, min(8.0, sur[earn_date] * c)) * math.sqrt(h / 30)
                    pred_change = e["change_pct"] + adj
                    pred_price = base * (1 + pred_change / 100)
                    item = ((pred_change >= 0) == (act_change >= 0),
                            abs(pred_price - actual) / actual * 100)
                    if days_since <= 30:
                        recent[c][h].append(item)
                    if h == 30:
                        overall30[c].append(item)
    def summ(items):
        if not items:
            return "n=0"
        return (f"n={len(items)} dir={round(sum(x for x, _ in items) / len(items) * 100, 1)}% "
                f"mape={round(sum(a for _, a in items) / len(items), 2)}%")
    for c in coeffs:
        print(f"coeff={c} recent30d {summ(recent[c][30])} | overall30d {summ(overall30[c])} "
              f"| recent90d {summ(recent[c][90])}")
    print("elapsed_s", round(time.time() - t, 1))


if __name__ == "__main__":
    main()
