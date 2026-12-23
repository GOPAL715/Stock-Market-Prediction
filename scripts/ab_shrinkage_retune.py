"""A/B: re-tune per-horizon magnitude shrinkage on identical origins.

Production SHRINK_BY_BUCKET = {1:0.8, 7:0.7, 30:0.7, 90:0.5} was tuned
on 226 origins. Here: 150 symbols, same origin grid as _backtest,
weights (p=2) fit per symbol/horizon on the first half of origins,
shrinkage multiplier fit per horizon on the first half (MAPE-min over
grid), scored on the second half vs current factors.

Keep rule per horizon: change the factor only if fitted beats current
test MAPE by >=0.15pt AND directional accuracy is not worse by >0.5pt.
Verdict recorded below after running.

Verdict (2026-12-16, 150 symbols, 966 test origins/horizon): REJECTED —
no horizon met the keep rule; fitted-on-train factors (1.0/1.0/0.7/0.7)
did not beat current (0.8/0.7/0.7/0.5) out-of-sample. Current factors
stand (they were already near-optimal; train-half optima don't transfer).

Run: python scripts/ab_shrinkage_retune.py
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

MAX_SYMBOLS = 150
CANDIDATES = [round(0.3 + 0.1 * i, 2) for i in range(8)]  # 0.3..1.0


def main():
    t0 = time.time()
    engine = MarketEngine(mode="auto", cache=PriceCache("stock.db"))
    # per horizon: train records (ens_log_change, base, actual), test records
    train = {h: [] for h in HORIZONS}
    test = {h: [] for h in HORIZONS}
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
        tr, te = data[:half], data[half:]
        for h in HORIZONS:
            rmse = {}
            for m in MODEL_NAMES:
                errs = [paths[m][h - 1] - actuals[h] for _, actuals, paths in tr]
                rmse[m] = math.sqrt(sum(e * e for e in errs) / len(errs)) if errs else 0.0
            w = {m: 1.0 / ((rmse[m] or 1e-12) ** 2) for m in MODEL_NAMES}
            tot = sum(w.values())
            w = {m: x / tot for m, x in w.items()}
            for base, actuals, paths in tr:
                ens = sum(w[m] * math.log(paths[m][h - 1]) for m in MODEL_NAMES)
                train[h].append((ens - math.log(base), base, actuals[h]))
            for base, actuals, paths in te:
                ens = sum(w[m] * math.log(paths[m][h - 1]) for m in MODEL_NAMES)
                test[h].append((ens - math.log(base), base, actuals[h]))

    def score(records, shrink):
        if not records:
            return None, None
        correct = ape = 0.0
        for lc, base, act in records:
            pred = math.exp(math.log(base) + lc * shrink)
            correct += (pred >= base) == (act >= base)
            ape += abs(pred - act) / act * 100
        return correct / len(records) * 100, ape / len(records)

    print(f"symbols_used={sym_count}")
    ships = {}
    for h in HORIZONS:
        cur = SHRINK_BY_BUCKET.get(h, 1.0)
        fitted = min(CANDIDATES, key=lambda s: (score(train[h], s)[1]
                                                if train[h] else 1e18))
        cur_dir, cur_mape = score(test[h], cur)
        fit_dir, fit_mape = score(test[h], fitted)
        keep = (fit_mape <= cur_mape - 0.15 and fit_dir >= cur_dir - 0.5)
        if keep:
            ships[h] = fitted
        print(f"{h}d: n_test={len(test[h])} current={cur} dir={cur_dir:.1f} "
              f"MAPE={cur_mape:.2f} | fitted={fitted} dir={fit_dir:.1f} "
              f"MAPE={fit_mape:.2f} -> {'SHIP' if keep else 'keep current'}")
    print(f"verdict={'SHIP ' + str(ships) if ships else 'REJECT (keep current factors)'}")
    print("elapsed_s", round(time.time() - t0, 1))


if __name__ == "__main__":
    main()
