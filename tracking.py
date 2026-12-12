"""Forecast accuracy tracking.

Every freshly computed prediction is logged (one row per horizon).
Historical rows can also be *backfilled*: predictions generated at past
origins using only data available then (walk-forward), which can be
scored immediately against the actual closes that followed.

A logged forecast is "mature" once the history contains at least
``horizon`` further trading days after its ``as_of_date``; until then it
is pending. Scoring reports directional accuracy (did the price move the
way predicted?), MAPE and RMSE — overall, per horizon, per market and
per symbol.
"""

import math

from prediction import HORIZONS, predict_symbol

MIN_TRAIN = 340  # origins need this much prior history (matches predict needs)
LOOKBACK = 360   # trading days of origins to backfill
STEP = 30        # one origin every 30 trading days (non-overlapping 30d windows)


def rows_from_payload(symbol, payload, as_of_date, source, user_id=0):
    rows = []
    for e in payload["predictions"]:
        h = e["horizon_days"]
        rows.append({
            "symbol": symbol.upper(),
            "as_of_date": as_of_date,
            "horizon_days": h,
            "base_price": payload["current_price"],
            "predicted_price": e["predicted_price"],
            "signal": payload["signals"][str(h)],
            "confidence": payload["confidence"],
            "source": source,
            "user_id": user_id,
        })
    return rows


def backfill(engine, store, symbols=None, user_id=-1):
    """Generate walk-forward predictions at past origins and log them.

    Returns the number of prediction rows attempted (duplicates ignored
    by the store). Idempotent: re-running inserts nothing new.
    """
    symbols = [s.upper() for s in (symbols or engine.symbols())]
    attempted = 0
    for symbol in symbols:
        dated = engine.dated_closes(symbol)
        if not dated:
            continue
        dates = [d for d, _ in dated]
        closes = [c for _, c in dated]
        start = max(MIN_TRAIN, len(closes) - LOOKBACK)
        stop = len(closes) - max(HORIZONS) - 1  # last origin whose 90d horizon exists
        for idx in range(start, stop + 1, STEP):
            if idx + 1 < MIN_TRAIN:
                continue
            try:
                payload = predict_symbol(symbol, closes[: idx + 1])
            except ValueError:
                continue
            rows = rows_from_payload(symbol, payload, dates[idx], "backfill", user_id)
            store.log_predictions(rows)
            attempted += len(rows)
    return attempted


def log_live_predictions(engine, store, symbols=None):
    """Compute today's forecast for every symbol and log it (user_id=0,
    shared). Deduped by the store, so calling it repeatedly per day is
    harmless — this is what makes the live accuracy track grow without
    anyone opening a stock page. Returns rows attempted."""
    attempted = 0
    for symbol in [s.upper() for s in (symbols or engine.symbols())]:
        dated = engine.dated_closes(symbol)
        if not dated:
            continue
        try:
            payload = predict_symbol(symbol, [c for _, c in dated])
        except ValueError:
            continue
        store.log_predictions(rows_from_payload(
            symbol, payload, dated[-1][0], "live", user_id=0))
        attempted += len(payload["predictions"])
    return attempted


def model_accuracy(engine, symbols=None):
    """Score each ensemble member at the same walk-forward origins used for
    backfilling, per horizon. Computed on demand from price history (the
    caller caches it) — this shows which models earn their weight."""
    from prediction import HORIZONS, MODEL_NAMES, _model_paths

    agg = {m: {h: [] for h in HORIZONS} for m in MODEL_NAMES}
    origins = 0
    for symbol in [s.upper() for s in (symbols or engine.symbols())]:
        dated = engine.dated_closes(symbol)
        if not dated:
            continue
        closes = [c for _, c in dated]
        start = max(MIN_TRAIN, len(closes) - LOOKBACK)
        for idx in range(start, len(closes) - max(HORIZONS), STEP):
            origins += 1
            base = closes[idx]
            paths = _model_paths(closes[: idx + 1], horizon=max(HORIZONS))
            for m in MODEL_NAMES:
                for h in HORIZONS:
                    actual = closes[idx + h]
                    pred = paths[m][h - 1]
                    agg[m][h].append({
                        "correct": (pred >= base) == (actual >= base),
                        "ape": abs(pred - actual) / actual * 100 if actual else 0.0,
                        "err": pred - actual,
                    })
    models = {}
    for m in MODEL_NAMES:
        per_h = {str(h): _aggregate(agg[m][h]) for h in HORIZONS}
        overall = _aggregate([i for h in HORIZONS for i in agg[m][h]])
        models[m] = {"by_horizon": per_h, "overall": overall}
    return {"models": models, "origins_per_symbol": origins,
            "symbols": len(symbols) if symbols else len(engine.symbols())}


def _aggregate(items):
    """items: list of dicts with correct(bool), ape, err — summarise."""
    matured = len(items)
    if not matured:
        return {"matured": 0, "directional_accuracy_pct": None,
                "mape_pct": None, "rmse_pct": None}
    return {
        "matured": matured,
        "directional_accuracy_pct": round(
            sum(1 for i in items if i["correct"]) / matured * 100, 1),
        "mape_pct": round(sum(i["ape"] for i in items) / matured, 2),
        "rmse_pct": round(math.sqrt(sum(i["err"] ** 2 for i in items) / matured), 2),
    }


def evaluate(rows, dated_by_symbol, meta_by_symbol):
    """Score logged predictions against actual closes in the engine history."""
    scored, pending = [], 0
    for r in rows:
        dated = dated_by_symbol.get(r["symbol"])
        if not dated:
            pending += 1
            continue
        dates = [d for d, _ in dated]
        try:
            idx = dates.index(r["as_of_date"])
        except ValueError:
            pending += 1
            continue
        target = idx + r["horizon_days"]
        if target >= len(dated):
            pending += 1
            continue
        actual = dated[target][1]
        correct = (r["predicted_price"] >= r["base_price"]) == (actual >= r["base_price"])
        item = {
            **r,
            "actual_price": actual,
            "correct": correct,
            "ape": abs(r["predicted_price"] - actual) / actual * 100 if actual else 0.0,
            "err": r["predicted_price"] - actual,
            "country": (meta_by_symbol.get(r["symbol"]) or {}).get("country", ""),
        }
        scored.append(item)

    def group(keyfn):
        groups = {}
        for item in scored:
            groups.setdefault(keyfn(item), []).append(item)
        return groups

    by_horizon = {
        str(h): _aggregate(items)
        for h, items in sorted(group(lambda i: i["horizon_days"]).items())
    }
    by_market = {}
    for country, items in sorted(group(lambda i: i["country"] or "?").items()):
        by_market[country] = _aggregate(items)
    by_symbol = []
    for symbol, items in group(lambda i: i["symbol"]).items():
        agg = _aggregate(items)
        by_symbol.append({
            "symbol": symbol,
            "country": (meta_by_symbol.get(symbol) or {}).get("country", ""),
            "name": (meta_by_symbol.get(symbol) or {}).get("name", ""),
            **agg,
        })
    by_symbol.sort(key=lambda s: (-(s["directional_accuracy_pct"] or 0),
                                  -s["matured"], s["symbol"]))
    overall = _aggregate(scored)
    return {
        "total": len(rows),
        "matured": overall["matured"],
        "pending": pending,
        **{k: overall[k] for k in ("directional_accuracy_pct", "mape_pct", "rmse_pct")},
        "by_horizon": by_horizon,
        "by_market": by_market,
        "by_symbol": by_symbol,
    }
