"""A/B: ML residual correction (Ridge on origin features) vs baseline ensemble.

Baseline (v7): per-symbol/per-horizon inverse-RMSE^2 ensemble + SHRINK_BY_BUCKET.
Candidate: fit RidgeResidualModel on train half's (features, log(actual / pred))
per horizon and apply exp(pred_residual) correction on the test half.

Keep rule: beats ensemble RMSE out-of-sample on >= 3 of 4 horizons.
Otherwise REJECT and change nothing in production.

Verdict (2026-12-19, 150 symbols, 1050 origins/horizon split-half, simulated):
REJECT. ML residual RMSE% was worse on all 4 horizons (rmse_wins=0/4):
1d 1.84->1.97, 7d 4.99->5.36, 30d 10.20->11.21, 90d 17.50->21.32.
Production ensemble stays unchanged.
Run: python scripts/ab_ml_residual.py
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
from ml import RidgeResidualModel, extract_features  # noqa: E402
from prediction import (
    HORIZONS,
    MAX_HORIZON,
    MODEL_NAMES,
    SHRINK_BY_BUCKET,  # noqa: E402
    _model_paths,
)

MAX_SYMBOLS = 150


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
    # scores[h][variant] = [correct, n, sum_sq_pct]
    variants = ("baseline", "ml_residual")
    scores = {h: {v: [0, 0, 0.0] for v in variants} for h in HORIZONS}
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
            feats = extract_features(sub)
            data.append((closes[idx], {h: closes[idx + h] for h in HORIZONS}, paths, feats))
        half = len(data) // 2
        train, test = data[:half], data[half:]

        for h in HORIZONS:
            w = _inv_rmse2_weights(train, h)
            shrink = SHRINK_BY_BUCKET.get(h, 1.0)
            X_tr, y_tr = [], []
            for base, actuals, paths, feats in train:
                ens_log = sum(w[m] * math.log(paths[m][h - 1]) for m in MODEL_NAMES)
                pred_log = math.log(base) + shrink * (ens_log - math.log(base))
                pred = math.exp(pred_log)
                X_tr.append(feats)
                y_tr.append(math.log(actuals[h] / pred))
            model = RidgeResidualModel(alpha=10.0).fit(X_tr, y_tr)

            for base, actuals, paths, feats in test:
                act = actuals[h]
                ens_log = sum(w[m] * math.log(paths[m][h - 1]) for m in MODEL_NAMES)
                pred_log = math.log(base) + shrink * (ens_log - math.log(base))
                pred_base = math.exp(pred_log)
                pred_ml = pred_base * math.exp(model.predict(feats))

                for v, p in (("baseline", pred_base), ("ml_residual", pred_ml)):
                    pct_err = (p - act) / act * 100
                    s = scores[h][v]
                    s[0] += (p >= base) == (act >= base)
                    s[1] += 1
                    s[2] += pct_err * pct_err

    print(f"symbols_used={sym_count}")
    print("horizon: baseline vs ml_residual (dir% / RMSE%)")
    h_wins = 0
    for h in HORIZONS:
        parts = []
        b_rmse = m_rmse = 0.0
        for v in variants:
            c, n, sq = scores[h][v]
            d = c / n * 100 if n else 0.0
            rmse = math.sqrt(sq / n) if n else 0.0
            parts.append(f"{v} {d:.1f}/{rmse:.2f} (n={n})")
            if v == "baseline":
                b_rmse = rmse
            else:
                m_rmse = rmse
        if m_rmse < b_rmse:
            h_wins += 1
        print(f"{h}d: " + "  |  ".join(parts))

    verdict = "SHIP" if h_wins >= 3 else "REJECT"
    print(f"verdict={verdict} (rmse_wins={h_wins}/4)")
    print("elapsed_s", round(time.time() - t0, 1))


if __name__ == "__main__":
    main()
