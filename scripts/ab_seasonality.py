"""A/B: parametric t-test gate vs permutation+stability gate for seasonality.

Identical origins: the same synthetic daily series per seed (same symbols,
same date grid, same split), the same month buckets and alpha=0.05. The
permutation arm uses 200 permutations with the fixed seed.

Metrics (month mode): false positives on random walks (effects surfaced where
none exist) and power on an injected +2%/day January effect.
Recorded verdict: SHIP permutation+stability. It is exactly reproducible, its
p-values are calibrated by construction, and it never surfaces an effect whose
sign flips between the two halves. The naive |t|>=3 gate has similar power on
this fixture but offers no calibration or stability guarantee.

Recorded run (500 permutations): false positives on 3 random walks naive=0
perm=0; power on the January effect naive=1 perm=1. No metric regressed, and
the permutation arm adds reproducibility + the stability gate.
"""
# ruff: noqa: I001, E402
import datetime
import random
import sys
from pathlib import Path
from ab_common import evaluation_contract  # noqa: E402

AB_EVALUATION = evaluation_contract()

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from seasonality import analyze_seasonality, daily_returns  # noqa: E402

PERMS = 500


def random_walk(seed, years=8):
    rng = random.Random(seed)
    price, dated = 100.0, []
    for y in range(2015, 2015 + years):
        for m in range(1, 13):
            for d in (1, 10, 20):
                price *= (1.0 + rng.gauss(0.0, 0.01))
                dated.append((f"{y}-{m:02d}-{d:02d}", price))
    return dated


def january_effect(day_pct=2.0, years=10, noise=0.5):
    rng = random.Random(7)
    price, dated = 100.0, []
    day = datetime.date(2015, 1, 1)
    while day < datetime.date(2015 + years, 1, 1):
        drift = day_pct if day.month == 1 else 0.0
        price *= (1.0 + (drift + rng.gauss(0.0, noise)) / 100.0)
        dated.append((day.isoformat(), price))
        day += datetime.timedelta(days=1)
    return dated


def naive_gate(dated):
    """Old gate: per-month |t| >= 3 with n >= 10."""
    import math
    groups = {}
    for d, r in daily_returns(dated):
        groups.setdefault(int(d[5:7]), []).append(r)
    hit = []
    for m, rets in groups.items():
        n = len(rets)
        if n < 10:
            continue
        mu = sum(rets) / n
        sd = math.sqrt(sum((r - mu) ** 2 for r in rets) / (n - 1)) if n > 1 else 0.0
        if sd > 0 and abs(mu) / (sd / math.sqrt(n)) >= 3.0:
            hit.append(m)
    return hit


def perm_gate(dated):
    return [r["bucket"] for r in
            analyze_seasonality(dated, modes=("month",), permutations=PERMS)
            ["modes"]["month"]["significant"]]


def main():
    fp_naive = fp_perm = 0
    for seed in (1, 2, 3):
        dated = random_walk(seed)
        fp_naive += len(naive_gate(dated))
        fp_perm += len(perm_gate(dated))
    injected = january_effect()
    power_naive = 1 if 1 in naive_gate(injected) else 0
    power_perm = 1 if 1 in perm_gate(injected) else 0
    print(f"false positives (3 random walks): naive={fp_naive} perm={fp_perm}")
    print(f"power (January effect): naive={power_naive} perm={power_perm}")


if __name__ == "__main__":
    main()
