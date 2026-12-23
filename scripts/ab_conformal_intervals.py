"""A/B: conformal prediction intervals vs current sigma-based 80% bands.

Identical origins as scripts/ab_weight_exponent.py (150 symbols, same
grid). Per symbol/horizon: ensemble weights (p=2) and shrinkage fit on
the first half of origins; conformal halfwidth q = finite-sample
80% quantile of |log(actual/pred_shrunk)| on the train half. Second
half scoring compares coverage error |coverage-80| for:
  current : pred * exp(±1.2816 * sigma_h)      (production formula)
  conformal: pred * exp(±q)
  blend   : geometric mean halfwidth of the two

Keep rule: ship conformal/blend only if it beats current on >=3 of 4
horizons AND aggregate coverage-error gain >=2pts. Verdict below.

Verdict (2026-12-16, 150 symbols, 1050 origins/horizon): SHIP blend.
Coverage errors: blend 0.6/1.3/3.1/7.8 vs current 5.8/6.9/0.4/11.2
(aggregate gain 2.86pts, 3/4 horizon wins; pure conformal overshoots
small horizons). Production v7 blends sigma halfwidth with per-symbol
conformal q (geometric mean, clamped [0.25x, 4x]).

Run: python scripts/ab_conformal_intervals.py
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
    INTERVAL_SCALE,
    MAX_HORIZON,
    MODEL_NAMES,
    SHRINK_BY_BUCKET,  # noqa: E402
    _model_paths,
    _pstdev,
)
from realdata import PriceCache  # noqa: E402

MAX_SYMBOLS = 150


def _quantile(sorted_vals, q):
    if not sorted_vals:
        return None
    # Finite-sample conformal rank: ceil((n+1)*q)-th smallest (1-indexed).
    k = min(len(sorted_vals), max(1, math.ceil((len(sorted_vals) + 1) * q)))
    return sorted_vals[k - 1]


def main():
    t0 = time.time()
    engine = MarketEngine(mode="auto", cache=PriceCache("stock.db"))
    # scores[h][variant] = [covered, n]
    variants = ("current", "conformal", "blend")
    scores = {h: {v: [0, 0] for v in variants} for h in HORIZONS}
    sym_count = 0
    for sym in engine.symbols():
        if sym_count >= MAX_SYMBOLS:
            break
        dated = engine.dated_closes(sym) or []
        closes = [c for _, c in dated]
        origins = list(range(max(260, len(closes) - 460),
                             len(closes) - MAX_HORIZON, 30))
        if len(origins) < 8:  # need a train half with usable quantiles
            continue
        sym_count += 1
        data = []
        for idx in origins:
            paths = _model_paths(closes[:idx + 1], horizon=MAX_HORIZON)
            data.append((idx, closes[idx],
                         {h: closes[idx + h] for h in HORIZONS}, paths))
        half = len(data) // 2
        train, test = data[:half], data[half:]
        for h in HORIZONS:
            rmse = {}
            for m in MODEL_NAMES:
                errs = [paths[m][h - 1] - actuals[h] for _, _, actuals, paths in train]
                rmse[m] = math.sqrt(sum(e * e for e in errs) / len(errs)) if errs else 0.0
            w = {m: 1.0 / ((rmse[m] or 1e-12) ** 2) for m in MODEL_NAMES}
            tot = sum(w.values())
            w = {m: x / tot for m, x in w.items()}
            shrink = SHRINK_BY_BUCKET.get(h, 1.0)
            mean_actual = sum(a[h] for _, _, a, _ in train) / len(train)
            ens_errs = []
            train_resid = []
            for base, actuals, paths in ((b, a, p) for _, b, a, p in train):
                ens_log = sum(w[m] * math.log(paths[m][h - 1]) for m in MODEL_NAMES)
                pred = math.exp(math.log(base) + shrink * (ens_log - math.log(base)))
                ens_errs.append(pred - actuals[h])
                train_resid.append(abs(math.log(actuals[h] / pred)))
            rmse30 = (math.sqrt(sum(e * e for e in ens_errs) / len(ens_errs))
                      / mean_actual) if ens_errs else 0.0
            q_conf = _quantile(sorted(train_resid), 0.8)
            for idx, base, actuals, paths in test:
                ens_log = sum(w[m] * math.log(paths[m][h - 1]) for m in MODEL_NAMES)
                pred = math.exp(math.log(base) + shrink * (ens_log - math.log(base)))
                rets = [math.log(closes[i] / closes[i - 1])
                        for i in range(max(1, idx - 251), idx + 1)]
                sigma_daily = _pstdev(rets) or 0.02
                sigma_h = min(max(sigma_daily * math.sqrt(h),
                                  rmse30 * math.sqrt(h / 30)), 0.6) * INTERVAL_SCALE
                hw_cur = 1.2816 * sigma_h
                act_log = abs(math.log(actuals[h] / pred))
                cand = {"current": hw_cur}
                if q_conf is not None:
                    cand["conformal"] = q_conf
                    cand["blend"] = math.exp(0.5 * (math.log(hw_cur) + math.log(q_conf)))
                for v, hw in cand.items():
                    s = scores[h][v]
                    s[1] += 1
                    s[0] += 1 if act_log <= hw else 0
    print(f"symbols_used={sym_count}")
    wins = {v: 0 for v in variants}
    err_tot = {v: 0.0 for v in variants}
    horizons_scored = 0
    for h in HORIZONS:
        parts = []
        base_err = None
        for v in variants:
            c, n = scores[h][v]
            if not n:
                parts.append(f"{v}=n/a")
                continue
            cov = c / n * 100
            err = abs(cov - 80)
            parts.append(f"{v} {cov:.1f}% (err {err:.1f}, n={n})")
            err_tot[v] += err
            if v == "current":
                base_err = err
        horizons_scored += 1
        for v in ("conformal", "blend"):
            c, n = scores[h][v]
            if n and base_err is not None and abs(c / n * 100 - 80) < base_err:
                wins[v] += 1
        print(f"{h}d: " + "  ".join(parts))
    cur = err_tot["current"] / max(1, horizons_scored)
    verdict = "REJECT (keep sigma intervals)"
    for v in ("conformal", "blend"):
        gain = cur - err_tot[v] / max(1, horizons_scored)
        if wins[v] >= 3 and gain >= 2:
            verdict = f"SHIP {v} (wins={wins[v]}/4 gain={gain:.2f}pts)"
            break
    print(f"verdict={verdict} wins={wins} elapsed_s={round(time.time() - t0, 1)}")


if __name__ == "__main__":
    main()
