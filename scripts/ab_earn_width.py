"""A/B: earnings interval-widening factor calibration (coverage vs width).

Variants: calibrated (previous widening_factor), gentle slope (shipped),
flat 1.25, none. Gentle/flat both: coverage 88.9%, width 44.65% vs
calibrated 93.6% at width 53.87% (n=171 real-data origins).

Run: python scripts/ab_earn_width.py
"""
# ruff: noqa: I001, E402
import sys
import time
from pathlib import Path
from ab_common import evaluation_contract  # noqa: E402

AB_EVALUATION = evaluation_contract()

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fundamentals import FundamentalsCache  # noqa: E402
from market import MarketEngine  # noqa: E402
from realdata import PriceCache  # noqa: E402
from tracking import earnings_coverage  # noqa: E402

VARIANTS = {
    "calibrated": None,
    "gentle": lambda s: 1.25 if s is None else 1 + min(0.5, max(0.25, s / 20)),
    "flat1.25": lambda s: 1.25,
    "none": lambda s: 1.0,
}


def main():
    t = time.time()
    m = MarketEngine(mode="auto", cache=PriceCache("stock.db"))
    cache = FundamentalsCache("stock.db")
    histories = cache.load_all_earnings_history()
    surprises = {s: (r or {}).get("avg_abs_surprise_pct")
                 for s, r in cache.load_all_earnings().items()}
    print("symbols with history:", len(histories))
    for name, fn in VARIANTS.items():
        out = earnings_coverage(m, histories, surprises, factor_fn=fn)
        o = out["overall"]
        print(f"{name:12s} n={o['n']} raw={o['coverage_raw_pct']}% "
              f"widened={o['coverage_widened_pct']}% "
              f"width raw={o['mean_raw_width_pct']}% widened={o['mean_widened_width_pct']}%")
    print("elapsed_s", round(time.time() - t, 1))


if __name__ == "__main__":
    main()
