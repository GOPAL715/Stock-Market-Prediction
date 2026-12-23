"""A/B: regime-conditional ensemble weights vs global per-horizon weights.

Baseline (v7): per-symbol/per-horizon inverse-RMSE^2 weights fitted over all
walk-forward origins, then magnitude shrinkage SHRINK_BY_BUCKET.
Candidate: classify each origin by trend (close vs SMA200 and sign of 50d
return: trend_up / trend_down / chop) and volatility (20d log-return stdev
tercile within that symbol's own history: calm / mid / high), fit
inverse-RMSE^2 weights per (regime, horizon) on the first half of origins
(falling back to global weights when a regime bucket has < 2 origins), and
score the second half.

Keep rule: wins >= 3 of 4 horizons AND >= 2pts aggregate improvement.
Otherwise REJECT and change nothing in production.

Verdict (2026-12-19, 150 symbols, 1050 origins/horizon split-half, simulated):
REJECT. Aggregate dir/MAPE: global 52.0/6.58, regime 52.0/6.58
(h_wins=2/4, agg_dir_diff=+0.05pp) — did not meet >=3/4 horizons and >=2pts
aggregate improvement. Production weights stay global per-horizon.
Run: python scripts/ab_regime_weights.py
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
    _log_returns,  # noqa: E402
    _mean,
    _model_paths,
    _pstdev,
)

MAX_SYMBOLS = 150
MIN_BUCKET = 2


def _regime(series):
    if len(series) < 201:
        sma200 = _mean(series)
    else:
        sma200 = _mean(series[-200:])
    ret50 = (series[-1] / series[-51] - 1.0) if len(series) >= 51 else 0.0
    if series[-1] > sma200 and ret50 > 0:
        trend = "trend_up"
    elif series[-1] < sma200 and ret50 < 0:
        trend = "trend_down"
    else:
        trend = "chop"

    rets = _log_returns(series)
    if len(rets) < 20:
        return f"{trend}|calm"
    vols = [_pstdev(rets[i - 20:i]) for i in range(20, len(rets) + 1)]
    cur_vol = vols[-1]
    sv = sorted(vols)
    t1 = sv[len(sv) // 3]
    t2 = sv[(2 * len(sv)) // 3]
    if cur_vol <= t1:
        vol = "calm"
    elif cur_vol <= t2:
        vol = "mid"
    else:
        vol = "high"
    return f"{trend}|{vol}"


def _inv_rmse2_weights(items, h):
    rmse = {}
    for m in MODEL_NAMES:
        errs = [paths[m][h - 1] - actuals[h] for _, actuals, paths, _ in items]
        rmse[m] = math.sqrt(sum(e * e for e in errs) / len(errs)) if errs else 0.0
    w = {m: 1.0 / ((rmse[m] or 1e-12) ** 2) for m in MODEL_NAMES}
    tot = sum(w.values())
    return {m: x / tot for m, x in w.items()}


def main():
    t0 = time.time()
    engine = MarketEngine(mode="simulated")
    # scores[h][variant] = [correct, n, sum_abs_pct, sum_sq_pct]
    variants = ("global", "regime")
    scores = {h: {v: [0, 0, 0.0, 0.0] for v in variants} for h in HORIZONS}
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
            sub = closes[:idx + 1]
            paths = _model_paths(sub, horizon=MAX_HORIZON)
            reg = _regime(sub)
            data.append((closes[idx], {h: closes[idx + h] for h in HORIZONS}, paths, reg))
        half = len(data) // 2
        train, test = data[:half], data[half:]

        by_reg = {}
        for item in train:
            by_reg.setdefault(item[3], []).append(item)

        for h in HORIZONS:
            w_global = _inv_rmse2_weights(train, h)
            w_reg = {
                reg: _inv_rmse2_weights(items, h)
                for reg, items in by_reg.items()
                if len(items) >= MIN_BUCKET
            }
            shrink = SHRINK_BY_BUCKET.get(h, 1.0)
            for base, actuals, paths, reg in test:
                act = actuals[h]
                for v, w in (("global", w_global), ("regime", w_reg.get(reg, w_global))):
                    ens_log = sum(w[m] * math.log(paths[m][h - 1]) for m in MODEL_NAMES)
                    pred_log = math.log(base) + shrink * (ens_log - math.log(base))
                    pred = math.exp(pred_log)
                    pct_err = (pred - act) / act * 100
                    s = scores[h][v]
                    s[0] += (pred >= base) == (act >= base)
                    s[1] += 1
                    s[2] += abs(pct_err)
                    s[3] += pct_err * pct_err

    print(f"symbols_used={sym_count}")
    print("horizon: global vs regime (dir% / MAPE% / RMSE%)")
    agg = {v: [0, 0, 0.0, 0.0] for v in variants}
    h_wins = 0
    for h in HORIZONS:
        parts = []
        g_dir = r_dir = 0.0
        for v in variants:
            c, n, ape, sq = scores[h][v]
            d = c / n * 100 if n else 0.0
            mape = ape / n if n else 0.0
            rmse = math.sqrt(sq / n) if n else 0.0
            parts.append(f"{v} {d:.1f}/{mape:.2f}/{rmse:.2f} (n={n})")
            a = agg[v]
            a[0] += c; a[1] += n; a[2] += ape; a[3] += sq
            if v == "global":
                g_dir = d
            else:
                r_dir = d
        if r_dir > g_dir:
            h_wins += 1
        print(f"{h}d: " + "  |  ".join(parts))

    g_agg_dir = agg["global"][0] / agg["global"][1] * 100 if agg["global"][1] else 0.0
    r_agg_dir = agg["regime"][0] / agg["regime"][1] * 100 if agg["regime"][1] else 0.0
    g_agg_mape = agg["global"][2] / agg["global"][1] if agg["global"][1] else 0.0
    r_agg_mape = agg["regime"][2] / agg["regime"][1] if agg["regime"][1] else 0.0
    diff_dir = r_agg_dir - g_agg_dir
    verdict = "SHIP" if (h_wins >= 3 and diff_dir >= 2.0) else "REJECT"
    print(f"AGG: global {g_agg_dir:.1f}/{g_agg_mape:.2f}  |  regime {r_agg_dir:.1f}/{r_agg_mape:.2f}")
    print(f"verdict={verdict} (h_wins={h_wins}/4, agg_dir_diff={diff_dir:+.2f}pp)")
    print("elapsed_s", round(time.time() - t0, 1))


if __name__ == "__main__":
    main()
