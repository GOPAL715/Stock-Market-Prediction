"""A/B: ensemble weight exponent (inverse-RMSE^p) on identical origins.

Current production (v6): per-symbol/per-horizon weights ∝ 1/RMSE^2 from
each symbol's own walk-forward backtest, then magnitude shrinkage
SHRINK_BY_BUCKET. This experiment replays the same origin grid with
p in {0 (equal), 1, 2 (current), 4}, fitting weights per symbol/horizon
on the first half of origins and scoring the second half (directional
accuracy + MAPE), shrinkage applied identically to all variants.

Keep rule: change the exponent only if a variant beats p=2 on aggregate
directional accuracy by >=1pt without MAPE worse by >0.2pt, or beats
MAPE by >=0.3pt without directional worse by >0.5pt. Otherwise
experiment-only. Verdict recorded below after running.

Verdict (2026-12-16, 150 symbols, 966 origins/horizon split-half):
REJECTED. Aggregate dir/MAPE: p0 51.8/6.98, p1 51.9/6.84, p2 (current)
51.8/6.85, p4 51.1/6.88 — all within noise; no variant met the keep
rule. (A first 40-symbol run suggested p=1/p=4 gains on n=63/horizon;
the enlarged sample erased them.) Production exponent stays 2; weights
were already per-symbol/per-horizon since v6.

Run: python scripts/ab_weight_exponent.py  (auto mode, disk cache)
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
from prediction import (
    HORIZONS,
    MAX_HORIZON,
    MODEL_NAMES,
    SHRINK_BY_BUCKET,
    _model_paths,  # noqa: E402
)
from realdata import PriceCache  # noqa: E402

EXPONENTS = (0, 1, 2, 4)
MAX_SYMBOLS = 150


def weights_for(rmse, p):
    if p == 0:
        return {m: 1.0 / len(MODEL_NAMES) for m in MODEL_NAMES}
    w = {m: 1.0 / ((rmse[m] or 1e-12) ** p) for m in MODEL_NAMES}
    tot = sum(w.values())
    return {m: x / tot for m, x in w.items()}


def main():
    t0 = time.time()
    engine = MarketEngine(mode="auto", cache=PriceCache("stock.db"))
    # scores[h][p] = [correct, n, sum_abs_pct]
    scores = {h: {p: [0, 0, 0.0] for p in EXPONENTS} for h in HORIZONS}
    sym_count = 0
    for sym in engine.symbols():
        if sym_count >= MAX_SYMBOLS:
            break
        dated = engine.dated_closes(sym) or []
        closes = [c for _, c in dated]
        origins = list(range(max(260, len(closes) - 460),
                             len(closes) - MAX_HORIZON, 30))
        if len(origins) < 6:
            continue
        sym_count += 1
        data = []
        for idx in origins:
            paths = _model_paths(closes[:idx + 1], horizon=MAX_HORIZON)
            data.append((closes[idx], {h: closes[idx + h] for h in HORIZONS}, paths))
        half = len(data) // 2
        train, test = data[:half], data[half:]
        for h in HORIZONS:
            rmse = {}
            for m in MODEL_NAMES:
                errs = [paths[m][h - 1] - actuals[h] for _, actuals, paths in train]
                rmse[m] = math.sqrt(sum(e * e for e in errs) / len(errs)) if errs else 0.0
            shrink = SHRINK_BY_BUCKET.get(h, 1.0)
            for p in EXPONENTS:
                w = weights_for(rmse, p)
                for base, actuals, paths in test:
                    ens_log = sum(w[m] * math.log(paths[m][h - 1]) for m in MODEL_NAMES)
                    pred_log = math.log(base) + shrink * (ens_log - math.log(base))
                    pred = math.exp(pred_log)
                    act = actuals[h]
                    s = scores[h][p]
                    s[0] += (pred >= base) == (act >= base)
                    s[1] += 1
                    s[2] += abs(pred - act) / act * 100
    print(f"symbols_used={sym_count}")
    print("horizon: " + "  ".join(f"p={p}" for p in EXPONENTS) +
          "  (dir% / MAPE%)")
    agg = {p: [0, 0, 0.0] for p in EXPONENTS}
    for h in HORIZONS:
        parts = []
        for p in EXPONENTS:
            c, n, ape = scores[h][p]
            if n:
                parts.append(f"p={p} {c / n * 100:.1f}/{ape / n:.2f} (n={n})")
                a = agg[p]
                a[0] += c; a[1] += n; a[2] += ape
            else:
                parts.append(f"p={p} n/a")
        print(f"{h}d: " + "  ".join(parts))
    print("AGG: " + "  ".join(
        f"p={p} {(agg[p][0] / agg[p][1] * 100) if agg[p][1] else 0:.1f}/"
        f"{(agg[p][2] / agg[p][1]) if agg[p][1] else 0:.2f}" for p in EXPONENTS))
    base_dir = agg[2][0] / agg[2][1] * 100 if agg[2][1] else 0
    base_mape = agg[2][2] / agg[2][1] if agg[2][1] else 0
    verdict = "REJECT (keep p=2)"
    qualifying = []
    for p in EXPONENTS:
        if p == 2 or not agg[p][1]:
            continue
        d = agg[p][0] / agg[p][1] * 100 - base_dir
        m = agg[p][2] / agg[p][1] - base_mape
        if (d >= 1 and m <= 0.2) or (m <= -0.3 and d >= -0.5):
            qualifying.append((d, -m, p))
    if qualifying:
        qualifying.sort(reverse=True)
        verdict = f"SHIP p={qualifying[0][2]}"
    print(f"verdict={verdict} (p=2 dir={base_dir:.1f}% MAPE={base_mape:.2f}%)")
    print("elapsed_s", round(time.time() - t0, 1))


if __name__ == "__main__":
    main()
