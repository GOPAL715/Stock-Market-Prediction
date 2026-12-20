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

import bisect
import copy
import csv
import io
import math
import re
import statistics

from prediction import HORIZONS, predict_symbol, widening_factor


def _pstdev(vals):
    """Float population stdev (statistics.pstdev's exact-Fraction path is
    far too slow on float series in hot loops)."""
    vals = list(vals)
    n = len(vals)
    if n == 0:
        return 0.0
    mean = math.fsum(vals) / n
    return math.sqrt(math.fsum((v - mean) * (v - mean) for v in vals) / n)

MIN_TRAIN = 340  # origins need this much prior history (matches predict needs)
LOOKBACK = 360   # trading days of origins to backfill
STEP = 30        # one origin every 30 trading days (non-overlapping 30d windows)


def rows_from_payload(symbol, payload, as_of_date, source, user_id=0,
                      basket_payload=None):
    rows = []
    sector_rel = (payload.get("sector_relative") or {}).get("by_horizon") or {}
    for e in payload["predictions"]:
        h = e["horizon_days"]
        rel = sector_rel.get(str(h))
        rel_pct = rel.get("relative_change_pct") if rel else None
        rel_sig = rel.get("signal") if rel else None
        if rel_pct is None and basket_payload is not None:
            be = next((x for x in basket_payload["predictions"]
                       if x["horizon_days"] == h), None)
            if be is not None:
                rel_pct = round(((1 + e["change_pct"] / 100)
                                 / (1 + be["change_pct"] / 100) - 1) * 100, 2)
                rel_sig = ("Outperform" if rel_pct > 1 else
                           "Underperform" if rel_pct < -1 else "Neutral")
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
            "relative_change_pct": rel_pct,
            "relative_signal": rel_sig,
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
        basket_dated, _peers = engine.peer_basket_dated(symbol)
        basket_dates = [d for d, _ in basket_dated] if basket_dated else []
        basket_closes = [c for _, c in basket_dated] if basket_dated else []
        start = max(MIN_TRAIN, len(closes) - LOOKBACK)
        stop = len(closes) - max(HORIZONS) - 1  # last origin whose 90d horizon exists
        for idx in range(start, stop + 1, STEP):
            if idx + 1 < MIN_TRAIN:
                continue
            try:
                payload = predict_symbol(symbol, closes[: idx + 1])
            except ValueError:
                continue
            basket_payload = None
            if basket_closes:
                bidx = bisect.bisect_right(basket_dates, dates[idx]) - 1
                if bidx >= MIN_TRAIN:
                    try:
                        basket_payload = predict_symbol(
                            "SECTOR", basket_closes[: bidx + 1])
                    except ValueError:
                        basket_payload = None
            rows = rows_from_payload(symbol, payload, dates[idx], "backfill",
                                     user_id, basket_payload=basket_payload)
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


def _sample_symbols(symbols, cap=300):
    """Deterministic stride sample for universe-wide diagnostics
    (accuracy/correlation computes) so they stay tractable at 3k+ symbols."""
    symbols = list(symbols)
    if len(symbols) <= cap:
        return symbols
    stride = (len(symbols) + cap - 1) // cap
    return symbols[::stride]


def model_accuracy(engine, symbols=None):
    symbols = [s.upper() for s in (symbols or engine.symbols())]
    key = ("modelacc", tuple(symbols), _engine_fingerprint(engine, symbols))
    hit = _memo_get(key)
    if hit is not None:
        return hit
    result = _model_accuracy_compute(engine, symbols)
    _memo_put(key, result)
    return result


def _model_accuracy_compute(engine, symbols=None):
    """Score each ensemble member at the same walk-forward origins used for
    backfilling, per horizon. Computed on demand from price history (the
    caller caches it) — this shows which models earn their weight."""
    from prediction import HORIZONS, MODEL_NAMES, _model_paths

    agg = {m: {h: [] for h in HORIZONS} for m in MODEL_NAMES}
    origins = 0
    for symbol in _sample_symbols([s.upper() for s in (symbols or engine.symbols())]):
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


def compare_snapshots(prev, cur):
    """Week-over-week deltas between two digest payloads."""
    prev_w = {r["symbol"]: r for r in prev.get("watchlist", [])}
    cur_w = {r["symbol"]: r for r in cur.get("watchlist", [])}
    watchlist = []
    for sym in sorted(set(prev_w) & set(cur_w)):
        p, c = prev_w[sym], cur_w[sym]
        delta = None
        if p.get("change_pct_30d") is not None and c.get("change_pct_30d") is not None:
            delta = round(c["change_pct_30d"] - p["change_pct_30d"], 2)
        watchlist.append({
            "symbol": sym, "prev_change_pct_30d": p.get("change_pct_30d"),
            "curr_change_pct_30d": c.get("change_pct_30d"), "delta_pct_points": delta,
            "prev_signal": p.get("signal"), "curr_signal": c.get("signal"),
            "prev_iv_percentile_pct": p.get("iv_percentile_pct"),
            "curr_iv_percentile_pct": c.get("iv_percentile_pct"),
            "prev_news_sentiment": p.get("news_sentiment"),
            "curr_news_sentiment": c.get("news_sentiment"),
        })
    sentiment_changes = []
    for sym in sorted(set(prev_w) & set(cur_w)):
        p, c = prev_w[sym], cur_w[sym]
        if p.get("news_sentiment") is not None and c.get("news_sentiment") is not None:
            delta = round(c["news_sentiment"] - p["news_sentiment"], 2)
            if abs(delta) >= 0.3:
                sentiment_changes.append({
                    "symbol": sym, "prev_sentiment": p["news_sentiment"],
                    "curr_sentiment": c["news_sentiment"], "delta": delta,
                })
    iv_changes = []
    for sym in sorted(set(prev_w) & set(cur_w)):
        p, c = prev_w[sym], cur_w[sym]
        if p.get("iv_percentile_pct") is not None and c.get("iv_percentile_pct") is not None:
            delta = round(c["iv_percentile_pct"] - p["iv_percentile_pct"], 1)
            if abs(delta) >= 30:
                iv_changes.append({
                    "symbol": sym, "prev_percentile": p["iv_percentile_pct"],
                    "curr_percentile": c["iv_percentile_pct"], "delta": delta,
                })
    rec_changes = []
    for sym in sorted(set(prev_w) & set(cur_w)):
        p, c = prev_w[sym], cur_w[sym]
        if p.get("analyst_recommendation") is not None \
                and c.get("analyst_recommendation") is not None:
            delta = round(c["analyst_recommendation"] - p["analyst_recommendation"], 2)
            if abs(delta) >= 0.5:
                rec_changes.append({
                    "symbol": sym, "prev_recommendation": p["analyst_recommendation"],
                    "curr_recommendation": c["analyst_recommendation"], "delta": delta,
                })
    upside_changes = []
    for sym in sorted(set(prev_w) & set(cur_w)):
        p, c = prev_w[sym], cur_w[sym]
        if p.get("target_upside_pct") is not None and c.get("target_upside_pct") is not None:
            delta = round(c["target_upside_pct"] - p["target_upside_pct"], 2)
            if abs(delta) >= 10:
                upside_changes.append({
                    "symbol": sym, "prev_upside_pct": p["target_upside_pct"],
                    "curr_upside_pct": c["target_upside_pct"], "delta": delta,
                })
    mtf_changes = []
    for sym in sorted(set(prev_w) & set(cur_w)):
        p, c = prev_w[sym], cur_w[sym]
        if p.get("mtf_alignment") and c.get("mtf_alignment") \
                and p["mtf_alignment"] != c["mtf_alignment"]:
            mtf_changes.append({
                "symbol": sym, "prev_alignment": p["mtf_alignment"],
                "curr_alignment": c["mtf_alignment"],
                "prev_score": p.get("mtf_score"), "curr_score": c.get("mtf_score"),
            })
    prev_fc = (prev.get("portfolio_forecast") or {}).get("by_currency", {})
    cur_fc = (cur.get("portfolio_forecast") or {}).get("by_currency", {})
    portfolio = {}
    for cur_code in sorted(set(prev_fc) | set(cur_fc)):
        p = (prev_fc.get(cur_code) or {}).get("predicted_value")
        c = (cur_fc.get(cur_code) or {}).get("predicted_value")
        portfolio[cur_code] = {
            "prev_predicted_value": p, "curr_predicted_value": c,
            "delta": round(c - p, 2) if p is not None and c is not None else None,
        }
    prev_l = {(l["sector"], l["country"]): l for l in prev.get("sector_leaders", [])}
    cur_l = {(l["sector"], l["country"]): l for l in cur.get("sector_leaders", [])}
    leaders = []
    for key in sorted(set(prev_l) | set(cur_l)):
        p, c = prev_l.get(key), cur_l.get(key)
        delta = None
        if p and c and p.get("relative_change_pct") is not None \
                and c.get("relative_change_pct") is not None:
            delta = round(c["relative_change_pct"] - p["relative_change_pct"], 2)
        leaders.append({
            "sector": key[0], "country": key[1],
            "prev_symbol": p["symbol"] if p else None,
            "curr_symbol": c["symbol"] if c else None,
            "prev_relative_change_pct": p.get("relative_change_pct") if p else None,
            "curr_relative_change_pct": c.get("relative_change_pct") if c else None,
            "delta_pct_points": delta,
        })
    pa, ca = prev.get("accuracy") or {}, cur.get("accuracy") or {}

    def _delta(a, b):
        return round(b - a, 2) if a is not None and b is not None else None

    return {
        "from": prev.get("generated_at"), "to": cur.get("generated_at"),
        "watchlist": watchlist,
        "mtf_changes": mtf_changes,
        "sentiment_changes": sentiment_changes,
        "iv_changes": iv_changes,
        "rec_changes": rec_changes,
        "upside_changes": upside_changes,
        "sector_leaders": leaders,
        "added": sorted(set(cur_w) - set(prev_w)),
        "removed": sorted(set(prev_w) - set(cur_w)),
        "portfolio_by_currency": portfolio,
        "accuracy": {
            "prev_directional_accuracy_pct": pa.get("directional_accuracy_pct"),
            "curr_directional_accuracy_pct": ca.get("directional_accuracy_pct"),
            "delta_pct_points": _delta(pa.get("directional_accuracy_pct"),
                                       ca.get("directional_accuracy_pct")),
            "prev_mape_pct": pa.get("mape_pct"), "curr_mape_pct": ca.get("mape_pct"),
        },
    }


_COMPUTE_MEMO = {}
_COMPUTE_MEMO_MAX = 64


def _engine_fingerprint(engine, symbols):
    parts = []
    for sym in symbols:
        dated = engine.dated_closes(sym) or []
        if dated:
            closes = [c for _, c in dated]
            parts.append((sym, len(closes), round(closes[-1], 2), round(sum(closes), 2)))
        else:
            parts.append((sym, 0))
    return hash(tuple(parts))


def _memo_get(key):
    hit = _COMPUTE_MEMO.get(key)
    return copy.deepcopy(hit) if hit is not None else None


def _memo_put(key, value):
    if len(_COMPUTE_MEMO) >= _COMPUTE_MEMO_MAX:
        _COMPUTE_MEMO.pop(next(iter(_COMPUTE_MEMO)))
    _COMPUTE_MEMO[key] = copy.deepcopy(value)


def relative_accuracy(engine, symbols=None):
    symbols = [s.upper() for s in (symbols or engine.symbols())]
    key = ("relacc", tuple(symbols), _engine_fingerprint(engine, symbols))
    hit = _memo_get(key)
    if hit is not None:
        return hit
    result = _relative_accuracy_compute(engine, symbols)
    _memo_put(key, result)
    return result


def _relative_accuracy_compute(engine, symbols):
    """Score sector-relative signals at walk-forward origins: did the stock
    actually outperform its peer basket by the predicted relative amount?
    Returns per-horizon directional accuracy + MAE (percentage points)."""
    agg = {h: [] for h in HORIZONS}
    scored_symbols = 0
    for symbol in _sample_symbols([s.upper() for s in (symbols or engine.symbols())]):
        dated = engine.dated_closes(symbol)
        basket, peers = engine.peer_basket_dated(symbol)
        if not dated or not basket or len(peers) < 2:
            continue
        scored_symbols += 1
        stock_dates = [d for d, _ in dated]
        stock_closes = [c for _, c in dated]
        basket_dates = [d for d, _ in basket]
        basket_closes = [c for _, c in basket]
        start = max(MIN_TRAIN, len(stock_closes) - LOOKBACK)
        for idx in range(start, len(stock_closes) - max(HORIZONS), STEP):
            bidx = bisect.bisect_right(basket_dates, stock_dates[idx]) - 1
            if bidx < MIN_TRAIN or bidx + max(HORIZONS) >= len(basket_closes):
                continue
            ps = predict_symbol(symbol, stock_closes[: idx + 1])
            pb = predict_symbol("SECTOR", basket_closes[: bidx + 1])
            for h in HORIZONS:
                es = next(x for x in ps["predictions"] if x["horizon_days"] == h)
                eb = next(x for x in pb["predictions"] if x["horizon_days"] == h)
                rel_pred = ((1 + es["change_pct"] / 100)
                            / (1 + eb["change_pct"] / 100) - 1) * 100
                actual_s = (stock_closes[idx + h] / stock_closes[idx] - 1) * 100
                actual_b = (basket_closes[bidx + h] / basket_closes[bidx] - 1) * 100
                rel_actual = ((1 + actual_s / 100) / (1 + actual_b / 100) - 1) * 100
                agg[h].append({
                    "correct": (rel_pred >= 0) == (rel_actual >= 0),
                    "ape": abs(rel_pred - rel_actual),
                    "err": rel_pred - rel_actual,
                })
    by_horizon = {}
    for h in HORIZONS:
        a = _aggregate(agg[h])
        by_horizon[str(h)] = {
            "matured": a["matured"],
            "directional_accuracy_pct": a["directional_accuracy_pct"],
            "mae_pp": round(sum(i["ape"] for i in agg[h]) / a["matured"], 2)
            if a["matured"] else None,
        }
    overall = _aggregate([i for h in HORIZONS for i in agg[h]])
    return {
        "by_horizon": by_horizon,
        "overall": {
            "matured": overall["matured"],
            "directional_accuracy_pct": overall["directional_accuracy_pct"],
            "mae_pp": round(sum(i["ape"] for h in HORIZONS for i in agg[h])
                            / overall["matured"], 2) if overall["matured"] else None,
        },
        "symbols_scored": scored_symbols,
    }


def earnings_coverage(engine, histories, surprises=None, factor_fn=None):
    """Do forecast intervals cover actuals around earnings?

    At backfill origins where an earnings date falls inside the horizon,
    compare coverage of the raw interval vs the surprise-calibrated
    widened interval (same widening the live payload applies)."""
    surprises = surprises or {}
    agg = {h: [] for h in HORIZONS}
    by_bucket = {"low (<2%)": [], "mid (2-6%)": [], "high (>6%)": [], "unknown": []}
    for symbol, earn_dates in (histories or {}).items():
        symbol = symbol.upper()
        dated = engine.dated_closes(symbol)
        if not dated or not earn_dates:
            continue
        dates = [d for d, _ in dated]
        closes = [c for _, c in dated]
        earn_dates = sorted(earn_dates)
        sur = surprises.get(symbol)
        factor = factor_fn(sur) if factor_fn else widening_factor(sur)
        start = max(MIN_TRAIN, len(closes) - LOOKBACK)
        for idx in range(start, len(closes) - max(HORIZONS), STEP):
            ei = bisect.bisect_right(earn_dates, dates[idx])
            if ei >= len(earn_dates):
                continue
            ti = bisect.bisect_left(dates, earn_dates[ei])
            if ti <= idx:
                continue
            try:
                payload = predict_symbol(symbol, closes[: idx + 1])
            except ValueError:
                continue
            for e in payload["predictions"]:
                h = e["horizon_days"]
                if ti > idx + h:
                    continue
                actual = closes[idx + h]
                pred = e["predicted_price"]
                raw = e["low"] <= actual <= e["high"]
                wl = pred * math.exp(math.log(e["low"] / pred) * factor) if e["low"] > 0 else e["low"]
                wh = pred * math.exp(math.log(e["high"] / pred) * factor) if e["high"] > 0 else e["high"]
                item = (raw, wl <= actual <= wh,
                        (e["high"] - e["low"]) / pred * 100 if pred else 0.0,
                        (wh - wl) / pred * 100 if pred else 0.0)
                agg[h].append(item)
                bucket = ("unknown" if sur is None else
                          "low (<2%)" if sur < 2 else
                          "mid (2-6%)" if sur <= 6 else "high (>6%)")
                by_bucket[bucket].append(item)

    def _summ(items):
        return {
            "n": len(items),
            "coverage_raw_pct": round(sum(r for r, _, _, _ in items) / len(items) * 100, 1) if items else None,
            "coverage_widened_pct": round(sum(w for _, w, _, _ in items) / len(items) * 100, 1) if items else None,
            "mean_raw_width_pct": round(sum(x[2] for x in items) / len(items), 2) if items else None,
            "mean_widened_width_pct": round(sum(x[3] for x in items) / len(items), 2) if items else None,
        }

    by_horizon = {str(h): _summ(agg[h]) for h in HORIZONS}
    overall = _summ([x for h in HORIZONS for x in agg[h]])
    return {"by_horizon": by_horizon, "overall": overall,
            "by_surprise_bucket": {k: _summ(v) for k, v in by_bucket.items()}}


def interval_calibration(engine, symbols=None):
    symbols = [s.upper() for s in (symbols or engine.symbols())]
    key = ("calibration", tuple(symbols), _engine_fingerprint(engine, symbols))
    hit = _memo_get(key)
    if hit is not None:
        return hit
    result = _interval_calibration_compute(engine, symbols)
    _memo_put(key, result)
    return result


def _interval_calibration_compute(engine, symbols=None):
    """Coverage of the nominal 80% forecast intervals at walk-forward
    origins, by horizon and by predicted confidence label."""
    by_h = {h: [] for h in HORIZONS}
    by_conf = {}
    for symbol in [s.upper() for s in (symbols or engine.symbols())]:
        dated = engine.dated_closes(symbol)
        if not dated:
            continue
        closes = [c for _, c in dated]
        start = max(MIN_TRAIN, len(closes) - LOOKBACK)
        for idx in range(start, len(closes) - max(HORIZONS), STEP):
            try:
                p = predict_symbol(symbol, closes[: idx + 1])
            except ValueError:
                continue
            for e in p["predictions"]:
                h = e["horizon_days"]
                covered = e["low"] <= closes[idx + h] <= e["high"]
                by_h[h].append(covered)
                by_conf.setdefault(p["confidence"], []).append(covered)

    def summ(items):
        return {"n": len(items),
                "coverage_pct": round(sum(items) / len(items) * 100, 1) if items else None}

    return {
        "by_horizon": {str(h): summ(by_h[h]) for h in HORIZONS},
        "by_confidence": {k: summ(v) for k, v in sorted(by_conf.items())},
        "overall": summ([c for h in HORIZONS for c in by_h[h]]),
        "target_pct": 80,
    }


def relative_bucket_accuracy(rows, dated_by_symbol, basket_by_symbol):
    """For matured logged rows with a relative signal: what did the stock
    actually do vs its peer basket, bucketed by the predicted bucket?"""
    buckets = {"Outperform": [], "Neutral": [], "Underperform": [], "Inconclusive": []}
    unlogged = 0
    for r in rows:
        if r.get("relative_change_pct") is None:
            unlogged += 1
            continue
        dated = dated_by_symbol.get(r["symbol"])
        basket = basket_by_symbol.get(r["symbol"])
        if not dated or not basket:
            continue
        dates = [d for d, _ in dated]
        bdates = [d for d, _ in basket]
        try:
            idx = dates.index(r["as_of_date"])
            bidx = bdates.index(r["as_of_date"])
        except ValueError:
            continue
        h = r["horizon_days"]
        if idx + h >= len(dated) or bidx + h >= len(basket):
            continue
        actual_rel = (((dated[idx + h][1] / r["base_price"])
                       / (basket[bidx + h][1] / basket[bidx][1])) - 1) * 100
        bucket = r.get("relative_signal") or "Neutral"
        buckets.setdefault(bucket, []).append(actual_rel)

    out = {}
    for name, vals in buckets.items():
        if not vals:
            out[name] = {"n": 0, "avg_actual_relative_pct": None, "hit_pct": None}
            continue
        if name == "Outperform":
            hits = sum(1 for v in vals if v > 1)
        elif name == "Underperform":
            hits = sum(1 for v in vals if v < -1)
        elif name == "Neutral":
            hits = sum(1 for v in vals if -1 <= v <= 1)
        else:  # Inconclusive: "hit" = actual was indeed within ±1 (no edge)
            hits = sum(1 for v in vals if -1 <= v <= 1)
        out[name] = {"n": len(vals),
                     "avg_actual_relative_pct": round(sum(vals) / len(vals), 2),
                     "hit_pct": round(hits / len(vals) * 100, 1)}
    return {"buckets": out, "without_relative": unlogged}


def earnings_reactions(engine, histories):
    """Reaction stats around historical earnings dates: the close-to-close
    move on the first trading day on/after each results date, and the
    following 5-trading-day drift."""
    import bisect as _bisect
    import statistics as _stats

    reactions, drifts = [], []
    by_market = {}
    for symbol, earn_dates in (histories or {}).items():
        symbol = symbol.upper()
        dated = engine.dated_closes(symbol)
        if not dated or not earn_dates:
            continue
        dates = [d for d, _ in dated]
        closes = [c for _, c in dated]
        q = engine.get(symbol)
        country = q["country"] if q else "?"
        for ed in sorted(earn_dates):
            ti = _bisect.bisect_left(dates, ed)
            if ti == 0 or ti >= len(closes):
                continue
            reaction = (closes[ti] / closes[ti - 1] - 1) * 100
            reactions.append(abs(reaction))
            by_market.setdefault(country, []).append(abs(reaction))
            if ti + 5 < len(closes):
                drifts.append((closes[ti + 5] / closes[ti] - 1) * 100)

    def _summ(vals):
        return {
            "n": len(vals),
            "avg_abs_reaction_pct": round(sum(vals) / len(vals), 2) if vals else None,
            "median_abs_reaction_pct": round(_stats.median(vals), 2) if vals else None,
        }

    return {
        "overall": _summ(reactions),
        "avg_5d_drift_pct": round(sum(drifts) / len(drifts), 2) if drifts else None,
        "drift_events": len(drifts),
        "by_market": {k: _summ(v) for k, v in sorted(by_market.items())},
    }


def _pearson(xs, ys):
    n = len(xs)
    if n < 10:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    dx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    dy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if dx == 0 or dy == 0:
        return None
    return round(max(-1.0, min(1.0, num / (dx * dy))), 3)


def correlation_matrix(engine, symbols=None, lookback=252):
    """Pairwise Pearson correlations of daily log-returns over the last
    `lookback` common trading days per pair."""
    symbols = _sample_symbols([s.upper() for s in (symbols or engine.symbols())])
    maps = {}
    for sym in symbols:
        maps[sym] = dict(engine.dated_closes(sym) or [])
    matrix = []
    for a in symbols:
        row = []
        for b in symbols:
            if a == b:
                row.append(1.0)
                continue
            common = sorted(set(maps[a]) & set(maps[b]))[-(lookback + 1):]
            if len(common) < 31:
                row.append(None)
                continue
            ra = [math.log(maps[a][common[i]] / maps[a][common[i - 1]])
                  for i in range(1, len(common))]
            rb = [math.log(maps[b][common[i]] / maps[b][common[i - 1]])
                  for i in range(1, len(common))]
            row.append(_pearson(ra, rb))
        matrix.append(row)
    return {"symbols": symbols, "matrix": matrix, "lookback": lookback}


def market_breadth(engine, symbols=None):
    """Breadth stats over a symbol set: % above SMA50/200, % with
    SMA50>SMA200, advancers today, sequential RSI average."""
    from prediction import _rsi, _sma

    symbols = [s.upper() for s in (symbols or engine.symbols())]
    above50 = above200 = golden = advancers = 0
    rsis = []
    for sym in symbols:
        dated = engine.dated_closes(sym)
        if not dated or len(dated) < 201:
            continue
        closes = [c for _, c in dated]
        sma50, sma200 = _sma(closes, 50), _sma(closes, 200)
        above50 += closes[-1] > sma50
        above200 += closes[-1] > sma200
        golden += sma50 > sma200
        advancers += closes[-1] > closes[-2]
        r = _rsi(closes)
        if r is not None:
            rsis.append(r)
    n = len(symbols) or 1
    pct = lambda k: round(k / n * 100, 1)
    return {
        "symbols": len(symbols),
        "pct_above_sma50": pct(above50),
        "pct_above_sma200": pct(above200),
        "pct_sma50_above_sma200": pct(golden),
        "pct_advancers_today": pct(advancers),
        "avg_rsi_14": round(sum(rsis) / len(rsis), 1) if rsis else None,
    }


def momentum_leaderboard(engine, symbols=None, horizons=(1, 7, 30, 90), top_n=10):
    """Top/bottom movers by trailing return over each horizon."""
    symbols = [s.upper() for s in (symbols or engine.symbols())]
    by_horizon = {}
    for h in horizons:
        rows = []
        for sym in symbols:
            dated = engine.dated_closes(sym)
            if not dated or len(dated) <= h:
                continue
            closes = [c for _, c in dated]
            q = engine.get(sym)
            rows.append({
                "symbol": sym, "name": q["name"] if q else "",
                "country": q["country"] if q else "",
                "sector": q["sector"] if q else "",
                "price": closes[-1],
                "return_pct": round((closes[-1] / closes[-1 - h] - 1) * 100, 2),
            })
        rows.sort(key=lambda r: r["return_pct"], reverse=True)
        by_horizon[str(h)] = {"top": rows[:top_n], "bottom": rows[-5:][::-1]}
    return {"by_horizon": by_horizon, "horizons": list(horizons)}


def most_correlated_peers(engine, symbol, lookback=252, top_n=5):
    symbol = symbol.upper()
    matrix = correlation_matrix(engine, engine.symbols(), lookback)
    symbols = matrix["symbols"]
    if symbol not in symbols:
        return {"symbol": symbol, "peers": []}
    i = symbols.index(symbol)
    peers = []
    for j, other in enumerate(symbols):
        if other == symbol:
            continue
        q = engine.get(other)
        peers.append({
            "symbol": other, "name": q["name"] if q else "",
            "country": q["country"] if q else "",
            "sector": q["sector"] if q else "",
            "correlation": matrix["matrix"][i][j],
        })
    peers.sort(key=lambda r: (r["correlation"] is None,
                              -(r["correlation"] or 0)))
    return {"symbol": symbol, "lookback": lookback,
            "peers": peers[:top_n]}


def portfolio_risk(engine, holdings):
    """Reconstruct each currency group's daily value from current quantities
    (constant-qty approximation) and compute return/vol/drawdown/beta vs an
    equal-weight country basket."""
    import statistics as _stats

    groups = {}
    for h in holdings:
        groups.setdefault(h["currency"], []).append(h)
    out = {}
    for currency, rows in groups.items():
        maps = []
        for h in rows:
            dated = engine.dated_closes(h["symbol"])
            if dated:
                maps.append((h["qty"], dict(dated)))
        if not maps:
            continue
        common = sorted(set.intersection(*[set(m) for _, m in maps]))
        if len(common) < 30:
            continue
        values = [sum(q * m[d] for q, m in maps) for d in common]
        rets = [values[i] / values[i - 1] - 1 for i in range(1, len(values))]
        peak, max_dd = values[0], 0.0
        for v in values:
            peak = max(peak, v)
            if peak > 0:
                max_dd = min(max_dd, (v / peak - 1) * 100)
        # Country basket (all symbols in this currency): aligned returns.
        country = "IN" if currency == "INR" else "US"
        basket_maps = []
        for sym in engine.symbols():
            q = engine.get(sym)
            if q and q["country"] == country:
                basket_maps.append(dict(engine.dated_closes(sym) or []))
        beta = None
        if basket_maps:
            bcommon = sorted(set.intersection(*[set(m) for m in basket_maps]))
            bbase = {i: m[bcommon[0]] for i, m in enumerate(basket_maps)}
            basket = {d: sum(m[d] / bbase[i] for i, m in enumerate(basket_maps))
                      / len(basket_maps) for d in bcommon}
            pairs = [(rets[i], basket[common[i + 1]] / basket[common[i]] - 1)
                     for i in range(len(rets)) if common[i] in basket and common[i + 1] in basket]
            if len(pairs) > 30:
                xs = [p[1] for p in pairs]
                ys = [p[0] for p in pairs]
                mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
                var = sum((x - mx) ** 2 for x in xs)
                beta = round(sum((x - mx) * (y - my) for x, y in pairs) / var, 3) if var else None
        step = max(1, len(common) // 400)
        curve = [{"date": common[i], "value": round(values[i], 2)}
                 for i in range(0, len(common), step)]
        if curve[-1]["date"] != common[-1]:
            curve.append({"date": common[-1], "value": round(values[-1], 2)})
        out[currency] = {
            "start": common[0], "end": common[-1], "points": len(common),
            "total_return_pct": round((values[-1] / values[0] - 1) * 100, 2),
            "ann_vol_pct": round(_pstdev(rets) * math.sqrt(252) * 100, 2) if rets else None,
            "max_drawdown_pct": round(max_dd, 2),
            "beta_vs_country_basket": beta,
            "current_value": round(values[-1], 2),
            "curve": curve,
        }
    return {"by_currency": out}


def portfolio_backtest(engine, holdings, fast=20, slow=50, fee_pct=0.1,
                       strategy="sma", period=14, oversold=30.0,
                       overbought=70.0, mult=2.0, signal=9, slippage_pct=0.0,
                       entry_expr="", exit_expr="", allow_short=False,
                       pyramiding=False, exec_mode="close",
                       stop_loss_pct=0.0, take_profit_pct=0.0, trailing_pct=0.0,
                       limit_entry_pct=0.0, commission_per_share=0.0):
    """Strategy backtest on each currency group's reconstructed
    constant-quantity value series (strategy: sma/rsi/macd/bollinger).
    exec_mode="open" (custom only) runs each holding through the
    OHLC-precision runner (next-open fills, intrabar SL/TP/trailing,
    limit entries, per-share commission) at equal weight and aligns
    the equity curves (forward-filled on the union of dates)."""
    from backtest import (bollinger_breakout, custom_strategy,
                          custom_strategy_ohlc, macd_strategy,
                          rsi_mean_reversion, sma_crossover)

    if exec_mode == "open" and strategy == "custom":
        groups = {}
        for h in holdings:
            groups.setdefault(h["currency"], []).append(h)
        out = {}
        for currency, rows in groups.items():
            if not rows:
                continue
            per = []
            for h in rows:
                bars = engine.dated_ohlcv(h["symbol"]) if hasattr(engine, "dated_ohlcv") else None
                if not bars:
                    continue
                try:
                    r = custom_strategy_ohlc(
                        bars, entry_expr, exit_expr, fee_pct=fee_pct,
                        initial=100.0 / len(rows), slippage_pct=slippage_pct,
                        allow_short=allow_short, pyramiding=pyramiding,
                        stop_loss_pct=stop_loss_pct,
                        take_profit_pct=take_profit_pct,
                        trailing_pct=trailing_pct,
                        limit_entry_pct=limit_entry_pct,
                        commission_per_share=commission_per_share)
                except ValueError:
                    continue
                per.append((h["symbol"], r))
            if not per:
                continue
            dates = sorted({p["date"] for _, r in per for p in r["equity"]})
            curves = [{p["date"]: p["value"] for p in r["equity"]} for _, r in per]
            bh_curves = [{p["date"]: p["buyhold"] for p in r["equity"]} for _, r in per]

            def _aligned(maps):
                vals, last = [], [0.0] * len(maps)
                for d in dates:
                    for i, m in enumerate(maps):
                        if d in m:
                            last[i] = m[d]
                    vals.append(sum(last))
                return vals

            totals, bhs = _aligned(curves), _aligned(bh_curves)
            trades = []
            for sym, r in per:
                for t in r["trades"]:
                    trades.append({**t, "symbol": sym})
            peak, max_dd = totals[0], 0.0
            for v in totals:
                peak = max(peak, v)
                if peak > 0:
                    max_dd = min(max_dd, (v / peak - 1) * 100)
            first = per[0][1]
            out[currency] = {
                "strategy": "custom", "execution": "next_open",
                "entry": entry_expr, "exit": exit_expr or "",
                "allow_short": allow_short, "pyramiding": pyramiding,
                "stop_loss_pct": stop_loss_pct,
                "take_profit_pct": take_profit_pct,
                "trailing_pct": trailing_pct,
                "limit_entry_pct": limit_entry_pct,
                "commission_per_share": commission_per_share,
                "fee_pct": fee_pct, "slippage_pct": slippage_pct,
                "initial": 100.0,
                "final_value": round(totals[-1], 2),
                "total_return_pct": round(totals[-1] - 100.0, 2),
                "buyhold_return_pct": round(bhs[-1] - 100.0, 2),
                "max_drawdown_pct": round(max_dd, 2),
                "closed_trades": sum(r["closed_trades"] for _, r in per),
                "n_trades": len(trades), "trades": trades,
                "equity": [{"date": d, "value": round(v, 2),
                            "buyhold": round(b, 2)}
                           for d, v, b in zip(dates, totals, bhs)],
                "current_value": round(totals[-1], 2),
                "holdings_run": [sym for sym, _ in per],
                "start_date": first.get("start_date"),
                "end_date": dates[-1] if dates else None,
            }
        return {"by_currency": out}

    runners = {
        "sma": lambda s: sma_crossover(s, fast=fast, slow=slow, fee_pct=fee_pct,
                                       slippage_pct=slippage_pct),
        "rsi": lambda s: rsi_mean_reversion(s, period=period, oversold=oversold,
                                            overbought=overbought, fee_pct=fee_pct,
                                            slippage_pct=slippage_pct),
        "macd": lambda s: macd_strategy(s, fast=fast, slow=slow, signal=signal,
                                        fee_pct=fee_pct,
                                        slippage_pct=slippage_pct),
        "bollinger": lambda s: bollinger_breakout(s, period=period, mult=mult,
                                                  fee_pct=fee_pct,
                                                  slippage_pct=slippage_pct),
        "custom": lambda s: custom_strategy(s, entry_expr, exit_expr,
                                            fee_pct=fee_pct,
                                            slippage_pct=slippage_pct,
                                            allow_short=allow_short,
                                            pyramiding=pyramiding),
    }
    if strategy not in runners:
        raise ValueError("unknown strategy")
    groups = {}
    for h in holdings:
        groups.setdefault(h["currency"], []).append(h)
    out = {}
    for currency, rows in groups.items():
        maps = []
        for h in rows:
            dated = engine.dated_closes(h["symbol"])
            if dated:
                maps.append((h["qty"], dict(dated)))
        if not maps:
            continue
        common = sorted(set.intersection(*[set(m) for _, m in maps]))
        series = [(d, sum(q * m[d] for q, m in maps)) for d in common]
        try:
            result = runners[strategy](series)
        except ValueError:
            continue  # history too short for this strategy's parameters
        result["current_value"] = round(series[-1][1], 2)
        out[currency] = result
    return {"by_currency": out}


def rebalance_backtest(engine, holdings, freq="monthly", fee_pct=0.1,
                       slippage_pct=0.0):
    """Periodic equal-weight rebalance backtest per currency group on the
    reconstructed constant-quantity series: at each rebalance date the
    portfolio is reset to equal weights across its holdings (fees +
    slippage charged on turnover). Buy-and-hold comparator = initial
    equal-weight basket held throughout. Value indexed to 100."""
    steps = {"monthly": 21, "quarterly": 63, "semiannual": 126, "annual": 252}
    if freq not in steps:
        raise ValueError("unknown freq")
    step = steps[freq]
    groups = {}
    for h in holdings:
        groups.setdefault(h["currency"], []).append(h)
    out = {}
    for currency, rows in groups.items():
        maps = []
        for h in rows:
            dated = engine.dated_closes(h["symbol"])
            if dated:
                maps.append((h["symbol"], dict(dated)))
        if len(maps) < 2:
            continue
        common = sorted(set.intersection(*[set(m) for _, m in maps]))
        if len(common) < 340:
            continue
        syms = [s for s, _ in maps]
        m_by_sym = {s: m for s, m in maps}
        n = len(syms)
        cost_rate = (fee_pct + slippage_pct) / 100
        # Initial equal-weight purchase at common[0] (fee on full turnover).
        value = 100.0 * (1 - cost_rate)
        units = {s: (value / n) / m_by_sym[s][common[0]] for s in syms}
        bh_units = {s: (100.0 / n) / m_by_sym[s][common[0]] for s in syms}
        rebal_idx = set(range(0, len(common), step))
        equity, rebalances = [], []
        for i, d in enumerate(common):
            if i in rebal_idx and i > 0:
                vals = {s: units[s] * m_by_sym[s][d] for s in syms}
                total = sum(vals.values())
                turnover = sum(abs(total / n - vals[s]) for s in syms)
                total *= (1 - cost_rate * turnover / total) if total > 0 else 1
                units = {s: (total / n) / m_by_sym[s][d] for s in syms}
                rebalances.append(d)
            val = sum(units[s] * m_by_sym[s][d] for s in syms)
            bh = sum(bh_units[s] * m_by_sym[s][d] for s in syms)
            equity.append({"date": d, "value": round(val, 2),
                           "buyhold": round(bh, 2)})
        if len(equity) > 500:
            step_n = (len(equity) + 499) // 500
            sampled = equity[::step_n]
            if sampled[-1] is not equity[-1]:
                sampled.append(equity[-1])
            equity = sampled
        final = equity[-1]["value"]
        out[currency] = {
            "final_value": final,
            "total_return_pct": round(final - 100.0, 2),
            "buyhold_return_pct": round(equity[-1]["buyhold"] - 100.0, 2),
            "n_rebalances": len(rebalances),
            "rebalances": rebalances,
            "current_value": round(sum(
                next(h["qty"] for h in rows if h["symbol"] == s)
                * m_by_sym[s][common[-1]] for s in syms), 2),
            "equity": equity,
        }
    return {"by_currency": out}


def portfolio_health(holdings):
    """Diversification health per currency group: Herfindahl index of
    value weights, effective number of positions, top holding, sectors."""
    groups = {}
    for h in holdings:
        groups.setdefault(h["currency"], []).append(h)
    out = {}
    for currency, rows in groups.items():
        total = sum(r["value"] for r in rows)
        if total <= 0:
            continue
        hhi = sum((r["value"] / total) ** 2 for r in rows)
        sectors = {}
        for r in rows:
            ent = sectors.setdefault(r["sector"], {"value": 0.0})
            ent["value"] = round(ent["value"] + r["value"], 2)
        for ent in sectors.values():
            ent["weight_pct"] = round(ent["value"] / total * 100, 2)
        top = max(rows, key=lambda r: r["value"])
        label = ("Highly diversified" if hhi < 0.15 else
                 "Moderately diversified" if hhi < 0.25 else "Concentrated")
        out[currency] = {
            "hhi": round(hhi, 4),
            "effective_positions": round(1 / hhi, 1) if hhi else None,
            "holdings_count": len(rows),
            "top_holding": {"symbol": top["symbol"],
                            "weight_pct": round(top["value"] / total * 100, 2)},
            "sectors": sectors,
            "label": label,
        }
    return {"by_currency": out}


def compare_series(engine, symbols, range_name="6M"):
    """Normalized (base 100) close series for symbols over common dates."""
    from market import RANGES

    days = RANGES.get((range_name or "6M").upper(), RANGES["6M"])
    maps = {s: dict(engine.dated_closes(s) or []) for s in symbols}
    common = sorted(set.intersection(*[set(m) for m in maps.values()]))[-days:]
    series, returns = {}, {}
    for sym in symbols:
        base = maps[sym][common[0]]
        series[sym] = [round(maps[sym][d] / base * 100, 2) for d in common]
        returns[sym] = round((maps[sym][common[-1]] / base - 1) * 100, 2)
    return {"symbols": symbols, "dates": common, "series": series,
            "returns": returns, "range": range_name.upper()}


def dividend_income(holdings, dividends_data, fund_data):
    """Estimated annual dividend income per holding/currency.

    Uses the cached per-share dividend_rate when available, else
    price × dividend_yield%. Upcoming ex-dates (<180d) listed per currency."""
    from datetime import datetime as _dt

    today = _dt.now().date()
    by_currency = {}
    for h in holdings:
        sym, cur = h["symbol"], h["currency"]
        div = dividends_data.get(sym) or {}
        fund = fund_data.get(sym) or {}
        rate = div.get("dividend_rate")
        if rate is not None:
            annual = h["qty"] * rate
        elif fund.get("dividend_yield") is not None:
            annual = h["value"] * fund["dividend_yield"] / 100
        else:
            annual = None
        bucket = by_currency.setdefault(cur, {"annual_income": 0.0, "upcoming": [],
                                              "holdings_with_income": 0})
        if annual is not None:
            bucket["annual_income"] = round(bucket["annual_income"] + annual, 2)
            bucket["holdings_with_income"] += 1
        ex = div.get("ex_date")
        if ex:
            try:
                days = (_dt.strptime(ex, "%Y-%m-%d").date() - today).days
            except ValueError:
                days = None
            if days is not None and 0 <= days <= 180:
                bucket["upcoming"].append({
                    "symbol": sym, "ex_date": ex, "days_to": days,
                    "next_income": round(h["qty"] * rate, 2) if rate is not None else None,
                })
    for bucket in by_currency.values():
        bucket["upcoming"].sort(key=lambda r: r["days_to"])
    return {"by_currency": by_currency}


def diversification_benefit(engine, holdings):
    """Per currency: average pairwise correlation among holdings and the
    volatility benefit vs the weighted average of individual volatilities."""
    import statistics as _stats

    groups = {}
    for h in holdings:
        groups.setdefault(h["currency"], []).append(h)
    out = {}
    for currency, rows in groups.items():
        symbols = [r["symbol"] for r in rows]
        if len(symbols) < 2:
            out[currency] = {"avg_pairwise_correlation": None,
                             "diversification_benefit_pct": None,
                             "holdings_count": len(symbols)}
            continue
        matrix = correlation_matrix(engine, symbols, lookback=252)
        vals = [matrix["matrix"][i][j]
                for i in range(len(symbols)) for j in range(i + 1, len(symbols))
                if matrix["matrix"][i][j] is not None]
        avg_corr = round(sum(vals) / len(vals), 3) if vals else None
        # Portfolio series (constant quantities) vs individual vols.
        maps = [(r["qty"], dict(engine.dated_closes(r["symbol"]) or [])) for r in rows]
        common = sorted(set.intersection(*[set(m) for _, m in maps])) if maps else []
        benefit = None
        port_vol = wavg_vol = None
        if len(common) > 30:
            values = [sum(q * m[d] for q, m in maps) for d in common]
            rets = [values[i] / values[i - 1] - 1 for i in range(1, len(values))]
            port_vol = round(_pstdev(rets) * math.sqrt(252) * 100, 2)
            total_value = sum(r["value"] for r in rows) or 1.0
            wavg_vol = 0.0
            for r, (q, m) in zip(rows, maps):
                cs = [m[d] for d in common]
                indiv = [_pstdev([cs[i] / cs[i - 1] - 1
                                        for i in range(1, len(cs))]) * math.sqrt(252) * 100]
                wavg_vol += (r["value"] / total_value) * indiv[0]
            wavg_vol = round(wavg_vol, 2)
            if wavg_vol:
                benefit = round((1 - port_vol / wavg_vol) * 100, 1)
        out[currency] = {
            "avg_pairwise_correlation": avg_corr,
            "portfolio_vol_pct": port_vol,
            "weighted_avg_vol_pct": wavg_vol,
            "diversification_benefit_pct": benefit,
            "holdings_count": len(symbols),
        }
    return {"by_currency": out}


def portfolio_optimize(engine, holdings, fee_pct=0.1, strategy="sma",
                       slippage_pct=0.0, sort_by="return"):
    """Split-half grid search per currency group on reconstructed
    constant-quantity portfolio value series."""
    from backtest import (optimize_bollinger, optimize_macd, optimize_rsi,
                          optimize_sma)

    optimizers = {"sma": optimize_sma, "rsi": optimize_rsi,
                  "macd": optimize_macd, "bollinger": optimize_bollinger}
    if strategy not in optimizers:
        raise ValueError("unknown strategy")

    groups = {}
    for h in holdings:
        groups.setdefault(h["currency"], []).append(h)
    out = {}
    for currency, rows in groups.items():
        maps = []
        for h in rows:
            dated = engine.dated_closes(h["symbol"])
            if dated:
                maps.append((h["qty"], dict(dated)))
        if not maps:
            continue
        common = sorted(set.intersection(*[set(m) for _, m in maps]))
        if len(common) <= 402:
            continue
        series = [(d, sum(q * m[d] for q, m in maps)) for d in common]
        out[currency] = optimizers[strategy](series, fee_pct=fee_pct,
                                              slippage_pct=slippage_pct,
                                              sort_by=sort_by)
    return {"by_currency": out}


def earnings_move(engine, symbol, earn_dates):
    """Historical average absolute earnings-day reaction (%) for a symbol
    and the implied currency move at the current price."""
    import bisect as _bisect

    dated = engine.dated_closes(symbol)
    if not dated or not earn_dates:
        return None
    dates = [d for d, _ in dated]
    closes = [c for _, c in dated]
    reactions = []
    for ed in sorted(earn_dates):
        ti = _bisect.bisect_left(dates, ed)
        if ti == 0 or ti >= len(closes):
            continue
        reactions.append(abs(closes[ti] / closes[ti - 1] - 1) * 100)
    if not reactions:
        return None
    avg_pct = round(sum(reactions) / len(reactions), 2)
    price = closes[-1]
    move = price * avg_pct / 100
    return {
        "avg_abs_reaction_pct": avg_pct,
        "events": len(reactions),
        "expected_move": round(move, 2),
        "range_low": round(price - move, 2),
        "range_high": round(price + move, 2),
    }


def prediction_history_rows(rows, horizon=30):
    """[{date, change_pct, predicted_price, signal, source}] from log rows."""
    out = []
    for r in sorted(rows, key=lambda x: x["as_of_date"]):
        if r["horizon_days"] != horizon or not r.get("base_price"):
            continue
        out.append({
            "date": r["as_of_date"],
            "change_pct": round((r["predicted_price"] / r["base_price"] - 1) * 100, 2),
            "predicted_price": r["predicted_price"],
            "signal": r.get("signal"),
            "source": r.get("source"),
        })
    return out


def _add_business_days(date_str, n):
    from datetime import datetime as _dt
    from datetime import timedelta as _td

    d = _dt.strptime(date_str, "%Y-%m-%d").date()
    added = 0
    while added < n:
        d += _td(days=1)
        if d.weekday() < 5:
            added += 1
    return d.isoformat()


def maturing_schedule(rows, dated_by_symbol, within_days=30):
    """Pending live predictions grouped by estimated maturity date
    (remaining trading days from the last available close, weekends
    skipped)."""
    from datetime import datetime as _dt

    today = _dt.now().date()
    groups = {}
    total = 0
    for r in rows:
        if r.get("source") != "live":
            continue
        dated = dated_by_symbol.get(r["symbol"])
        if not dated:
            continue
        dates = [d for d, _ in dated]
        try:
            idx = dates.index(r["as_of_date"])
        except ValueError:
            continue
        remaining = (idx + r["horizon_days"]) - (len(dates) - 1)
        if remaining <= 0:
            continue  # already matured (scored elsewhere)
        est = _add_business_days(dates[-1], remaining)
        days_away = (_dt.strptime(est, "%Y-%m-%d").date() - today).days
        if days_away > within_days:
            continue
        total += 1
        g = groups.setdefault(est, {"date": est, "count": 0, "symbols": set()})
        g["count"] += 1
        g["symbols"].add(r["symbol"])
    by_date = [{"date": d, "count": g["count"], "symbols": sorted(g["symbols"])}
               for d, g in sorted(groups.items())]
    return {"by_date": by_date, "total_pending": total, "within_days": within_days}


def portfolio_mean_variance(engine, holdings, samples=4000, seed=7):
    """Long-only mean-variance optimization per currency group via
    deterministic random sampling (current weights always a candidate, so
    the optimized Sharpe is never worse than current by construction)."""
    import random as _random
    import statistics as _stats

    groups = {}
    for h in holdings:
        groups.setdefault(h["currency"], []).append(h)
    out = {}
    for currency, rows in groups.items():
        symbols = [r["symbol"] for r in rows]
        maps = []
        for sym in symbols:
            dated = engine.dated_closes(sym)
            if not dated:
                maps = []
                break
            maps.append(dict(dated))
        if len(maps) == 1:
            cs = [maps[0][d] for d in sorted(maps[0])][-1000:]
            if len(cs) >= 100:
                r1 = [math.log(cs[i] / cs[i - 1]) for i in range(1, len(cs))]
                mu1 = math.expm1(_stats.mean(r1) * 252) * 100
                vol1 = _pstdev(r1) * math.sqrt(252) * 100
                m1 = {"weights": {symbols[0]: 1.0},
                      "expected_return_pct": round(mu1, 2),
                      "vol_pct": round(vol1, 2),
                      "sharpe": round((mu1 / 100) / (vol1 / 100), 3) if vol1 else None}
                out[currency] = {
                    "current": m1, "optimized": dict(m1),
                    "frontier": [{"vol_pct": m1["vol_pct"],
                                  "return_pct": m1["expected_return_pct"],
                                  "sharpe": m1["sharpe"]}],
                    "symbols": symbols,
                }
            continue
        if len(maps) < 2:
            continue
        common = sorted(set.intersection(*[set(m) for m in maps]))[-1000:]
        if len(common) < 100:
            continue
        # Daily log-return series per asset over common dates.
        rets = []
        for m in maps:
            cs = [m[d] for d in common]
            rets.append([math.log(cs[i] / cs[i - 1]) for i in range(1, len(cs))])
        mus = [math.expm1(_stats.mean(r) * 252) * 100 for r in rets]
        cov = []
        for i in range(len(symbols)):
            row = []
            for j in range(len(symbols)):
                xi, xj = rets[i], rets[j]
                mx, my = _stats.mean(xi), _stats.mean(xj)
                row.append(sum((a - mx) * (b - my) for a, b in zip(xi, xj)) / len(xi) * 252)
            cov.append(row)

        def metrics(w):
            ret = sum(wi * mu for wi, mu in zip(w, mus))
            var = sum(w[i] * w[j] * cov[i][j]
                      for i in range(len(w)) for j in range(len(w)))
            vol = math.sqrt(max(var, 0.0)) * 100
            return {"weights": {s: round(float(x), 4) for s, x in zip(symbols, w)},
                    "expected_return_pct": round(ret, 2),
                    "vol_pct": round(vol, 2),
                    "sharpe": round((ret / 100) / (vol / 100), 3) if vol > 0 else None}

        total_value = sum(r["value"] for r in rows) or 1.0
        current_w = [r["value"] / total_value for r in rows]
        candidates = [current_w]
        rng = _random.Random(seed)
        for _ in range(samples):
            draws = [rng.expovariate(1.0) for _ in symbols]
            tot = sum(draws) or 1.0
            candidates.append([d / tot for d in draws])
        scored = [(metrics(w), w) for w in candidates]
        current = metrics(current_w)
        best_metrics, _ = max(scored, key=lambda t: t[0]["sharpe"] or -1e9)
        # Efficient frontier: max return per volatility quintile.
        by_vol = sorted(scored, key=lambda t: t[0]["vol_pct"])
        frontier = []
        n = len(by_vol)
        for b in range(5):
            chunk = by_vol[b * n // 5:(b + 1) * n // 5] or by_vol[-1:]
            top = max(chunk, key=lambda t: t[0]["expected_return_pct"])
            frontier.append({"vol_pct": top[0]["vol_pct"],
                             "return_pct": top[0]["expected_return_pct"],
                             "sharpe": top[0]["sharpe"]})
        out[currency] = {"current": current, "optimized": best_metrics,
                         "frontier": frontier, "symbols": symbols}
    return {"by_currency": out}


def _sma_local(closes, n):
    return sum(closes[-n:]) / n if len(closes) >= n else None


def _tf_state(closes, fast, slow):
    if len(closes) < slow:
        return "Insufficient"
    f, s = _sma_local(closes, fast), _sma_local(closes, slow)
    if closes[-1] > f > s:
        return "Uptrend"
    if closes[-1] < f < s:
        return "Downtrend"
    return "Sideways"


def multi_timeframe(engine, symbol):
    """Trend state on daily (~50/200d), weekly (~10/26w) and monthly
    (~6/12m) closes, plus an alignment summary."""
    from datetime import datetime as _dt

    dated = engine.dated_closes(symbol) or []
    if len(dated) < 260:
        return None
    daily = [c for _, c in dated]
    weeks, months = {}, {}
    for d, c in dated:
        try:
            iso = _dt.strptime(d, "%Y-%m-%d").date().isocalendar()
            weeks[(iso[0], iso[1])] = c
        except ValueError:
            continue
        months[d[:7]] = c
    frames = {
        "daily": _tf_state(daily, 50, 200),
        "weekly": _tf_state(list(weeks.values()), 10, 26),
        "monthly": _tf_state(list(months.values()), 6, 12),
    }
    votes = [1 if v == "Uptrend" else -1 if v == "Downtrend" else 0
             for v in frames.values()]
    score = sum(votes)
    if all(v > 0 for v in votes):
        alignment = "Aligned bullish"
    elif all(v < 0 for v in votes):
        alignment = "Aligned bearish"
    elif any(v > 0 for v in votes) and any(v < 0 for v in votes):
        alignment = "Divergent"
    else:
        alignment = "Mixed"
    return {**{k: {"state": v} for k, v in frames.items()},
            "alignment": alignment, "score": score}


def trending_news(news_data, engine, days=7, top_n=10):
    """Rank symbols by recent headline count (then avg sentiment)."""
    from datetime import datetime as _dt
    from datetime import timedelta as _td

    today = _dt.now().date()
    rows = []
    for sym, row in (news_data or {}).items():
        items = (row or {}).get("items") or []
        recent = []
        for it in items:
            raw = str(it.get("published_at") or "")[:10]
            try:
                d = _dt.strptime(raw, "%Y-%m-%d").date()
            except ValueError:
                continue
            if 0 <= (today - d).days <= days:
                recent.append((d, it))
        if not recent:
            continue
        recent.sort(key=lambda x: x[0], reverse=True)
        sents = [i.get("sentiment") for _, i in recent if i.get("sentiment") is not None]
        q = engine.get(sym)
        rows.append({
            "symbol": sym, "name": q["name"] if q else "",
            "moves": len(recent),
            "mentions": len(recent),
            "avg_sentiment": round(sum(sents) / len(sents), 2) if sents else None,
            "latest_title": recent[0][1].get("title", ""),
            "latest_date": recent[0][0].isoformat(),
            "country": q["country"] if q else "",
        })
    rows.sort(key=lambda r: (r["mentions"], r["avg_sentiment"] or -2), reverse=True)
    return {"days": days, "trending": rows[:top_n]}


def parse_broker_csv(text):
    """Parse a broker holdings CSV (Zerodha/Upstox/generic headers).
    Returns [{symbol_raw, qty, avg_buy_price}] with float-or-None numerics.
    Raises ValueError if required columns are missing."""
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValueError("CSV has no header row")
    norm = {re.sub(r"[^a-z0-9]", "", (h or "").lower()): h for h in reader.fieldnames}

    def find(*aliases):
        for a in aliases:
            if a in norm:
                return norm[a]
        return None

    sym_col = find("tradingsymbol", "symbol", "instrument", "stock", "ticker", "scrip")
    qty_col = find("qty", "quantity", "shares", "units")
    avg_col = find("avgprice", "averageprice", "buyprice", "price",
                   "avgcost", "costprice", "netavgprice")
    if not (sym_col and qty_col and avg_col):
        raise ValueError("CSV must include symbol, qty and avg price columns")
    rows = []
    for raw in reader:
        def _f(col):
            try:
                return float(str(raw.get(col) or "").replace(",", ""))
            except ValueError:
                return None

        rows.append({
            "symbol_raw": str(raw.get(sym_col) or "").strip().upper(),
            "qty": _f(qty_col), "avg_buy_price": _f(avg_col),
        })
    return rows


def earnings_events(engine, symbol, earn_dates):
    """Per-event reactions: [{date, trading_date, reaction_pct, drift5_pct}]."""
    import bisect as _bisect

    dated = engine.dated_closes(symbol) or []
    if not dated or not earn_dates:
        return []
    dates = [d for d, _ in dated]
    closes = [c for _, c in dated]
    out = []
    for ed in sorted(earn_dates):
        ti = _bisect.bisect_left(dates, ed)
        if ti == 0 or ti >= len(closes):
            continue
        out.append({
            "date": ed, "trading_date": dates[ti],
            "reaction_pct": round((closes[ti] / closes[ti - 1] - 1) * 100, 2),
            "drift5_pct": round((closes[ti + 5] / closes[ti] - 1) * 100, 2)
            if ti + 5 < len(closes) else None,
        })
    return out


def realized_vol_pct(closes, window=30):
    """Annualized realized vol (%) from the last `window` daily log
    returns (same convention as prediction's volatility_30d)."""
    closes = [float(c) for c in (closes or []) if c]
    if len(closes) <= window:
        return None
    rets = [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes))]
    return round(_pstdev(rets[-window:]) * math.sqrt(252) * 100, 1)


def iv_stats(history):
    """Percentile/ratio stats over iv_snapshots rows (oldest->newest).
    Percentile = share of snapshots with IV <= the latest snapshot's IV."""
    history = history or []
    ivs = [h["iv_pct"] for h in history if h.get("iv_pct") is not None]
    if not ivs:
        return {"count": 0, "current_iv_pct": None, "iv_percentile_pct": None,
                "min_pct": None, "max_pct": None, "mean_pct": None,
                "current_rv_pct": None, "current_ratio": None}
    current = ivs[-1]
    rv = next((h["rv_pct"] for h in reversed(history)
               if h.get("rv_pct") is not None), None)
    return {
        "count": len(ivs),
        "current_iv_pct": current,
        "iv_percentile_pct": round(sum(1 for v in ivs if v <= current) / len(ivs) * 100, 1),
        "min_pct": min(ivs), "max_pct": max(ivs),
        "mean_pct": round(sum(ivs) / len(ivs), 1),
        "current_rv_pct": rv,
        "current_ratio": round(current / rv, 2) if rv else None,
    }


DSL_FIELDS = {
    "price", "change_pct", "day_change_pct", "rsi_14", "sma_50", "sma_200",
    "market_cap", "pe_ratio", "dividend_yield", "return_on_equity_pct",
    "debt_to_equity", "revenue_growth_pct", "profit_growth_pct",
    "gross_margin_pct", "operating_margin_pct", "profit_margin_pct",
    "target_upside_pct", "recommendation_mean", "analyst_count",
    "news_sentiment", "atm_iv_pct", "iv_percentile_pct",
    "earnings_avg_abs_reaction_pct", "earnings_avg_drift5_pct",
    "last_eps_surprise_pct", "eps_surprise_streak", "beta_vs_country",
    "volatility_percentile", "volatility_30d_annualized_pct", "mtf_score",
    "days_to_earnings", "days_to_ex_dividend", "pe_percentile",
    "sector_relative_change_pct", "pct_from_52w_high", "trend_strength",
}


def parse_screener_dsl(query):
    """Parse a screener query like
    `return_on_equity_pct > 15 AND (pe_ratio < 20 OR dividend_yield > 2)`
    into an AST of ('cmp'|'and'|'or'|'not', ...) tuples. Raises ValueError
    with a human-readable message on syntax/field errors."""
    import re as _re

    tokens = []
    pos = 0
    text = query or ""
    while pos < len(text):
        m = _re.match(r"\s*(<=|>=|==|!=|<|>|\(|\)|,|'[^']*'|-?\d+(?:\.\d+)?|[A-Za-z_][A-Za-z0-9_.]*)", text[pos:])
        if not m:
            raise ValueError(f"unexpected character at position {pos}")
        tok = m.group(1)
        pos += m.end()
        if tok in ("<=", ">=", "==", "!=", "<", ">", "(", ")", ","):
            tokens.append(tok)
        elif tok.startswith("'"):
            tokens.append(("str", tok[1:-1]))
        elif _re.fullmatch(r"-?\d+(?:\.\d+)?", tok):
            tokens.append(("num", float(tok)))
        else:
            upper = tok.upper()
            if upper in ("AND", "OR", "NOT"):
                tokens.append(upper)
            else:
                tokens.append(("id", tok.lower()))
    state = {"i": 0}

    def peek():
        return tokens[state["i"]] if state["i"] < len(tokens) else None

    def eat(kind=None):
        tk = peek()
        if tk is None:
            raise ValueError("unexpected end of query")
        if kind is not None and tk != kind:
            raise ValueError(f"expected {kind}, got {tk}")
        state["i"] += 1
        return tk

    def parse_or():
        node = parse_and()
        while peek() == "OR":
            eat("OR")
            node = ("or", node, parse_and())
        return node

    def parse_and():
        node = parse_not()
        while peek() == "AND":
            eat("AND")
            node = ("and", node, parse_not())
        return node

    def parse_not():
        if peek() == "NOT":
            eat("NOT")
            return ("not", parse_not())
        return parse_atom()

    def parse_atom():
        if peek() == "(":
            eat("(")
            node = parse_or()
            eat(")")
            return node
        tk = eat()
        if not (isinstance(tk, tuple) and tk[0] == "id"):
            raise ValueError(f"expected a field name, got {tk}")
        field = tk[1]
        if field not in DSL_FIELDS:
            raise ValueError(f"unknown field: {field}")
        op = eat()
        if op not in ("<", "<=", ">", ">=", "==", "!="):
            raise ValueError(f"expected comparison operator after {field}")
        val_tk = eat()
        if isinstance(val_tk, tuple) and val_tk[0] in ("num", "str"):
            return ("cmp", field, op, val_tk[1])
        raise ValueError("expected a number or 'quoted string' value")

    if not tokens:
        raise ValueError("empty query")
    ast = parse_or()
    if state["i"] != len(tokens):
        raise ValueError("trailing characters in query")
    return ast


def eval_screener_dsl(ast, row):
    kind = ast[0]
    if kind == "and":
        return eval_screener_dsl(ast[1], row) and eval_screener_dsl(ast[2], row)
    if kind == "or":
        return eval_screener_dsl(ast[1], row) or eval_screener_dsl(ast[2], row)
    if kind == "not":
        return not eval_screener_dsl(ast[1], row)
    _, field, op, val = ast
    actual = row.get(field)
    if actual is None:
        return op == "!="
    try:
        if op == "<":
            return actual < val
        if op == "<=":
            return actual <= val
        if op == ">":
            return actual > val
        if op == ">=":
            return actual >= val
        if op == "==":
            return actual == val
        return actual != val
    except TypeError:
        return False


def target_revision_pct(series, days=90):
    """Analyst target-price revision momentum: % change from the target
    recorded ~`days` before the latest reading to the latest target.
    series: [(fetched_at_iso, value)] ascending. None when unusable."""
    from datetime import datetime as _dt
    from datetime import timedelta as _td

    pts = [(ts, v) for ts, v in (series or []) if v]
    if len(pts) < 2:
        return None

    def _parse(ts):
        try:
            return _dt.fromisoformat(str(ts).replace("Z", ""))
        except Exception:
            return None

    latest_ts = _parse(pts[-1][0])
    if latest_ts is None:
        return None
    cutoff = latest_ts - _td(days=days)
    base = None
    for ts, v in pts:
        t = _parse(ts)
        if t is not None and t <= cutoff:
            base = v
    if base is None:
        base = pts[0][1]
    return round((pts[-1][1] / base - 1) * 100, 2) if base else None


def sector_rotation(engine, country="IN"):
    """RRG-style inputs per sector: RS-Ratio = latest weekly RS vs its
    12-week mean (x100), RS-Momentum = RS vs 10 weeks ago (x100), where
    RS = sector basket / country basket (weekly, equal-weight, base 100).
    The fallback "Other" sector and groups with <3 members are excluded;
    oversized groups are stride-sampled to 200 members for the basket."""
    from datetime import datetime as _dt

    country = (country or "IN").upper()
    bench = engine.country_basket_dated(country)
    if not bench:
        return {"market": country, "sectors": []}

    def _weekly(dated):
        out = {}
        for d, v in dated:
            try:
                iso = _dt.strptime(d, "%Y-%m-%d").date().isocalendar()
            except ValueError:
                continue
            out[(iso[0], iso[1])] = v
        return sorted(out.items())

    bench_w = dict(_weekly(bench))
    groups = {}
    for sym in engine.symbols():
        q = engine.get(sym)
        if q["country"] != country or q["sector"] == "Other":
            continue
        groups.setdefault(q["sector"], []).append(sym)
    sectors = []
    for sector, syms in sorted(groups.items()):
        if len(syms) < 3:
            continue
        if len(syms) > 200:
            stride = (len(syms) + 199) // 200
            syms = syms[::stride]
        maps = {s: dict(engine.dated_closes(s) or []) for s in syms}
        common = sorted(set.intersection(*[set(m) for m in maps.values()]))
        if len(common) < 340:
            continue
        base = {s: maps[s][common[0]] for s in syms}
        basket = [(d, round(sum(maps[s][d] / base[s] for s in syms) / len(syms) * 100, 4))
                  for d in common]
        rs = []
        for (wk, val) in _weekly(basket):
            if wk in bench_w and bench_w[wk]:
                rs.append(val / bench_w[wk] * 100)
        if len(rs) < 12:
            continue
        mean12 = sum(rs[-12:]) / 12
        x = rs[-1] / mean12 * 100 if mean12 else 100.0
        y = rs[-1] / rs[-11] * 100 if len(rs) >= 11 and rs[-11] else 100.0
        quadrant = ("Leading" if x >= 100 and y >= 100 else
                    "Weakening" if x >= 100 else
                    "Improving" if y >= 100 else "Lagging")
        sectors.append({"sector": sector, "country": country,
                        "symbols": len(syms), "rs": round(rs[-1], 2),
                        "rs_ratio": round(x, 2), "rs_momentum": round(y, 2),
                        "quadrant": quadrant})
    sectors.sort(key=lambda s: s["rs_ratio"], reverse=True)
    return {"market": country, "sectors": sectors}


def _corp_adjusted_trades(trades, corp_actions):
    """Restate paper trades for splits and accrue dividend cash.
    Pre-split trades are scaled to post-split shares/prices (qty x ratio,
    price / ratio); dividends accrue amount x signed shares held before
    the ex-date (in ex-date share units, shorts owe). Trade dates come
    from created_at/date; undated trades are treated as post-event and
    earn no dividend accrual. Returns (adjusted_trades, {symbol: cash})."""
    if not corp_actions:
        return list(trades or []), {}

    def _td(t):
        return str(t.get("created_at") or t.get("date") or "")[:10]

    def _ratio(s):
        try:
            return float(s.get("ratio") or 1)
        except (TypeError, ValueError):
            return 1.0

    out = []
    for t in trades or []:
        nt = dict(t)
        ca = corp_actions.get(t["symbol"]) or {}
        tdate = _td(t)
        factor = 1.0
        for s in ca.get("splits") or []:
            if tdate and (s.get("date") or "") > tdate:
                factor *= _ratio(s)
        if factor != 1.0:
            nt["qty"] = float(t["qty"]) * factor
            nt["price"] = float(t["price"]) / factor
        out.append(nt)
    div_cash = {}
    by_sym = {}
    for t in trades or []:
        by_sym.setdefault(t["symbol"], []).append(t)
    for sym, sts in by_sym.items():
        ca = corp_actions.get(sym) or {}
        splits = ca.get("splits") or []
        total = 0.0
        for d in ca.get("dividends") or []:
            ex = d.get("date") or ""
            if not ex:
                continue
            try:
                amt = float(d.get("amount") or 0)
            except (TypeError, ValueError):
                continue
            held = 0.0
            for t in sts:
                td = _td(t)
                if not td or td >= ex:
                    continue
                f = 1.0
                for s in splits:
                    sd = s.get("date") or ""
                    if td < sd <= ex:
                        f *= _ratio(s)
                held += float(t["qty"]) * (1 if t["side"] == "buy" else -1) * f
            total += held * amt
        if total:
            div_cash[sym] = round(total, 2)
    return out, div_cash


def paper_summary(trades, prices, corp_actions=None):
    """Average-cost paper positions from a trade list (oldest first).
    prices: {symbol: price} or {symbol: {price, currency}}.
    Returns per-symbol positions (signed qty, avg cost, unrealized +
    realized P&L) plus realized/unrealized totals grouped by currency.
    When corp_actions {symbol: {splits, dividends}} is supplied, trades
    are split-adjusted first and dividend cash accrues per position."""
    trades, div_cash = _corp_adjusted_trades(trades, corp_actions)
    positions = {}
    for t in trades or []:
        sym = t["symbol"]
        pos = positions.setdefault(sym, {"qty": 0.0, "avg_cost": 0.0,
                                         "realized": 0.0, "trades": 0})
        pos["trades"] += 1
        q = float(t["qty"]) * (1 if t["side"] == "buy" else -1)
        price = float(t["price"])
        cur = pos["qty"]
        if cur == 0:
            pos["qty"], pos["avg_cost"] = q, price
        elif (cur > 0) == (q > 0):  # adding in same direction
            pos["avg_cost"] = (pos["avg_cost"] * abs(cur) + price * abs(q)) / (abs(cur) + abs(q))
            pos["qty"] = cur + q
        else:  # closing / reversing
            close_q = min(abs(q), abs(cur))
            pos["realized"] += (price - pos["avg_cost"]) * close_q * (1 if cur > 0 else -1)
            new_qty = cur + q
            if new_qty == 0:
                pos["qty"], pos["avg_cost"] = 0.0, 0.0
            elif (new_qty > 0) == (cur > 0):
                pos["qty"] = new_qty  # avg_cost unchanged on partial close
            else:
                pos["qty"], pos["avg_cost"] = new_qty, price
    # FIFO realized P&L (lot-matching), reported alongside average-cost.
    fifo_realized = {}
    queues = {}
    for t in trades or []:
        sym = t["symbol"]
        queue = queues.setdefault(sym, [])
        remaining = float(t["qty"]) * (1 if t["side"] == "buy" else -1)
        price = float(t["price"])
        while remaining != 0 and queue and (queue[0][0] > 0) != (remaining > 0):
            lot_qty, lot_price = queue[0]
            dirn = 1 if lot_qty > 0 else -1
            close_q = min(abs(remaining), abs(lot_qty))
            fifo_realized[sym] = (fifo_realized.get(sym, 0.0)
                                  + (price - lot_price) * close_q * dirn)
            lot_qty -= dirn * close_q
            remaining -= (1 if remaining > 0 else -1) * close_q
            if lot_qty == 0:
                queue.pop(0)
            else:
                queue[0][0] = lot_qty
        if remaining != 0:
            queue.append([remaining, price])
    out, real_by_cur, unreal_by_cur, fifo_by_cur, div_by_cur = [], {}, {}, {}, {}
    for sym in sorted(positions):
        pos = positions[sym]
        raw = (prices or {}).get(sym)
        if isinstance(raw, dict):
            price, cur_code = raw.get("price"), raw.get("currency") or "?"
        else:
            price, cur_code = raw, "?"
        unreal = ((price - pos["avg_cost"]) * pos["qty"]
                  if price is not None and pos["qty"] else 0.0)
        pos.update({"symbol": sym, "current_price": price,
                    "currency": cur_code,
                    "avg_price": round(pos["avg_cost"], 2) if pos["qty"] else None,
                    "qty": pos["qty"],
                    "unrealized_pnl": round(unreal, 2),
                    "fifo_realized_pnl": round(fifo_realized.get(sym, 0.0), 2),
                    "dividends_cash": div_cash.get(sym, 0.0),
                    "realized_pnl": round(pos["realized"], 2)})
        real_by_cur[cur_code] = round(real_by_cur.get(cur_code, 0.0) + pos["realized"], 2)
        unreal_by_cur[cur_code] = round(unreal_by_cur.get(cur_code, 0.0) + unreal, 2)
        fifo_by_cur[cur_code] = round(
            fifo_by_cur.get(cur_code, 0.0) + fifo_realized.get(sym, 0.0), 2)
        div_by_cur[cur_code] = round(
            div_by_cur.get(cur_code, 0.0) + div_cash.get(sym, 0.0), 2)
        out.append(pos)
    return {"positions": out, "realized_by_currency": real_by_cur,
            "fifo_realized_by_currency": fifo_by_cur,
            "dividends_by_currency": div_by_cur,
            "unrealized_by_currency": unreal_by_cur}


def surprise_streak(surprises):
    """Trailing run of same-sign EPS surprises (oldest->newest input):
    +n for n consecutive beats, -n for n consecutive misses, 0 if the
    latest surprise is missing/zero."""
    vals = [s.get("surprise_pct") for s in (surprises or [])
            if s.get("surprise_pct")]
    if not vals:
        return 0
    sign = 1 if vals[-1] > 0 else -1
    n = 0
    for v in reversed(vals):
        if (v > 0) != (sign > 0):
            break
        n += 1
    return sign * n


def earnings_event_stats(events):
    """Aggregates over earnings_events(): average signed/absolute reaction,
    average 5d drift, and share of positive reactions."""
    events = events or []
    reactions = [e["reaction_pct"] for e in events if e.get("reaction_pct") is not None]
    drifts = [e["drift5_pct"] for e in events if e.get("drift5_pct") is not None]

    def _avg(vals):
        return round(sum(vals) / len(vals), 2) if vals else None

    return {
        "count": len(events),
        "avg_reaction_pct": _avg(reactions),
        "avg_abs_reaction_pct": _avg([abs(v) for v in reactions]),
        "avg_drift5_pct": _avg(drifts),
        "positive_rate_pct": (round(sum(1 for v in reactions if v > 0) / len(reactions) * 100, 1)
                              if reactions else None),
    }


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


def breadth_advance_decline(market, symbols=None):
    """Compute advance/decline counts and % above SMA50 / SMA200."""
    syms = list(symbols) if symbols is not None else list(market.symbols())[:200]
    adv = dec = unch = above50 = above200 = n_valid = 0
    for s in syms:
        dated = market.dated_closes(s) or []
        if len(dated) < 2:
            continue
        closes = [c for _, c in dated]
        n_valid += 1
        if closes[-1] > closes[-2]:
            adv += 1
        elif closes[-1] < closes[-2]:
            dec += 1
        else:
            unch += 1
        if len(closes) >= 50 and closes[-1] > sum(closes[-50:]) / 50.0:
            above50 += 1
        if len(closes) >= 200 and closes[-1] > sum(closes[-200:]) / 200.0:
            above200 += 1
    return {
        "total": n_valid,
        "advancers": adv,
        "decliners": dec,
        "unchanged": unch,
        "pct_above_sma50": round(above50 / n_valid * 100.0, 1) if n_valid else 0.0,
        "pct_above_sma200": round(above200 / n_valid * 100.0, 1) if n_valid else 0.0,
    }


# Named stress scenarios. Each is deterministic and documented: the market
# shock is propagated through each position's beta (scaled per scenario) plus a
# sector tilt. They are illustrative risk exercises, not forecasts.
STRESS_SCENARIOS = {
    "index_gap": {
        "label": "Index gap down (-5%)",
        "market_shock_pct": -5.0,
        "beta_scale": 1.0,
        "sector_tilt": {},
        "rationale": "A one-day index gap is close to a pure beta move; "
                     "this is the baseline scenario.",
    },
    "rate_shock": {
        "label": "Rate shock (+100bp)",
        "market_shock_pct": -4.0,
        "beta_scale": 1.0,
        "sector_tilt": {"Finance": -3.0, "Technology": -2.0,
                        "Real Estate": -4.0, "Consumer": -1.5},
        "rationale": "Higher discount rates compress multiples; long-duration "
                     "growth and rate-sensitive sectors fall most.",
    },
    "vol_spike": {
        "label": "Volatility spike (VIX +10)",
        "market_shock_pct": -6.0,
        "beta_scale": 1.25,
        "sector_tilt": {"Technology": -1.0, "Finance": -1.0},
        "rationale": "Risk-off de-risking hits high-beta names hardest, so "
                     "betas are amplified and cyclical sectors underperform.",
    },
    "sector_rotation": {
        "label": "Sector rotation (growth to defensives)",
        "market_shock_pct": 0.0,
        "beta_scale": 1.0,
        "sector_tilt": {"Technology": -6.0, "Consumer": 2.0, "Finance": -1.0,
                        "Energy": 2.0, "Healthcare": 2.0},
        "rationale": "Money rotates out of high-multiple growth into "
                     "defensives with the index roughly flat.",
    },
}


def beta_vs_benchmark(engine, symbol, benchmark=None, lookback=252):
    """Beta of ``symbol`` vs its country benchmark (SPY / NIFTY) from daily
    returns; defaults to 1.0 when there is not enough overlapping history."""
    q = engine.get(symbol)
    if not q:
        return 1.0
    bench = benchmark or ("NIFTY" if q.get("country") == "IN" else "SPY")
    a = dict((engine.dated_closes(symbol) or [])[-lookback:])
    b = dict((engine.dated_closes(bench) or [])[-lookback:])
    common = sorted(set(a) & set(b))
    if len(common) < 31:
        return 1.0
    ra = [a[common[i]] / a[common[i - 1]] - 1 for i in range(1, len(common))]
    rb = [b[common[i]] / b[common[i - 1]] - 1 for i in range(1, len(common))]
    mb = sum(rb) / len(rb)
    var = sum((x - mb) ** 2 for x in rb)
    if not var:
        return 1.0
    ma = sum(ra) / len(ra)
    return round(sum((x - mb) * (y - ma) for x, y in zip(rb, ra)) / var, 3)


def stress_test_portfolio(positions, market_shock_pct=None, betas=None,
                          scenario=None, scenarios=None):
    """Reproducible beta/sector stress test over portfolio positions.

    Without ``scenario`` this is the original beta-shock helper. With a
    scenario key it applies that scenario's market shock, beta amplifier and
    sector tilt (see STRESS_SCENARIOS). Returns per-position P&L, totals and
    the worst position; empty portfolios return zeros rather than errors.
    """
    betas = betas or {}
    scenarios = scenarios or STRESS_SCENARIOS
    if scenario is not None:
        spec = scenarios.get(scenario)
        if spec is None:
            raise ValueError(f"unknown scenario: {scenario}")
        shock = float(spec.get("market_shock_pct", 0.0))
        beta_scale = float(spec.get("beta_scale", 1.0))
        sector_tilt = spec.get("sector_tilt") or {}
        label, rationale = spec.get("label"), spec.get("rationale")
    else:
        shock = float(market_shock_pct or 0.0)
        beta_scale, sector_tilt = 1.0, {}
        label = rationale = None
    total_before = sum(abs(float(p.get("market_value") or 0.0)) for p in positions)
    stressed = []
    total_after = 0.0
    for p in positions:
        sym = p["symbol"]
        mv = abs(float(p.get("market_value") or 0.0))
        beta = float(betas.get(sym, 1.0))
        tilt = float(sector_tilt.get(p.get("sector") or "", 0.0))
        impact_pct = round(shock * beta * beta_scale + tilt, 2)
        after = round(mv * (1.0 + impact_pct / 100.0), 2)
        total_after += after
        stressed.append({"symbol": sym, "sector": p.get("sector"),
                         "beta": round(beta, 3), "impact_pct": impact_pct,
                         "before_value": round(mv, 2), "after_value": after,
                         "pnl": round(after - mv, 2)})
    worst = min(stressed, key=lambda r: r["pnl"]) if stressed else None
    return {
        "scenario": ({"key": scenario, "label": label, "rationale": rationale}
                     if scenario is not None else None),
        "market_shock_pct": shock,
        "total_before": round(total_before, 2),
        "total_after": round(total_after, 2),
        "total_pnl": round(total_after - total_before, 2),
        "portfolio_impact_pct": round((total_after / total_before - 1.0) * 100.0, 2) if total_before > 0 else 0.0,
        "worst_position": worst,
        "positions": stressed,
    }


def paper_portfolio_risk(market, store, user_id=None, confidence=0.95,
                         concentration_threshold=0.25):
    """Compute portfolio VaR (historical & parametric), correlation matrix,
    beta vs benchmark (SPY / ^NSEI), VaR backtest coverage, and concentration warnings."""
    import math as _math

    trades = store.list_paper_trades(user_id=user_id) if hasattr(store, "list_paper_trades") else store.paper_trades(user_id=user_id)
    quotes = {t["symbol"]: market.get(t["symbol"]) for t in trades if market.get(t["symbol"])}
    summary = paper_summary(trades, quotes)
    positions = []
    for p in (summary.get("positions") or []):
        qty = float(p.get("qty") or 0.0)
        px = float(p.get("current_price") or 0.0)
        mv = abs(qty) * px
        if mv > 0:
            p = dict(p, market_value=round(mv, 2))
            positions.append(p)
    total_mv = sum(float(p["market_value"]) for p in positions)
    if not positions or total_mv <= 0:
        return {
            "confidence": confidence,
            "positions": [],
            "var_1d_hist_pct": None,
            "var_10d_hist_pct": None,
            "var_1d_param_pct": None,
            "var_10d_param_pct": None,
            "var_coverage_pct": None,
            "correlation_matrix": {},
            "betas": {},
            "concentration_warnings": [],
        }

    weights = {p["symbol"]: float(p["market_value"]) / total_mv for p in positions}
    warnings = [
        {"symbol": s, "weight_pct": round(w * 100, 1)}
        for s, w in weights.items() if w > concentration_threshold
    ]

    # Build aligned daily log returns
    ret_by_sym = {}
    for sym in weights:
        dated = market.dated_closes(sym) or []
        if len(dated) >= 2:
            ret_by_sym[sym] = {
                dated[i][0]: _math.log(dated[i][1] / dated[i - 1][1])
                for i in range(1, len(dated)) if dated[i - 1][1] > 0 and dated[i][1] > 0
            }
    common_dates = sorted(set.intersection(*(set(d.keys()) for d in ret_by_sym.values()))) if ret_by_sym else []
    if len(common_dates) < 20:
        return {
            "confidence": confidence,
            "positions": [{"symbol": s, "weight_pct": round(w * 100, 1)} for s, w in weights.items()],
            "var_1d_hist_pct": None,
            "var_10d_hist_pct": None,
            "var_1d_param_pct": None,
            "var_10d_param_pct": None,
            "var_coverage_pct": None,
            "correlation_matrix": {s: {s: 1.0} for s in weights},
            "betas": {},
            "concentration_warnings": warnings,
        }

    syms = sorted(weights.keys())
    port_rets = [
        sum(weights[s] * ret_by_sym[s][d] for s in syms)
        for d in common_dates
    ]
    losses = sorted(-r * 100 for r in port_rets)
    idx = min(len(losses) - 1, max(0, int(_math.ceil(confidence * len(losses))) - 1))
    var_1d_hist = round(max(0.0, losses[idx]), 2)
    var_10d_hist = round(var_1d_hist * _math.sqrt(10), 2)

    mu_p = sum(port_rets) / len(port_rets)
    std_p = _math.sqrt(sum((r - mu_p) ** 2 for r in port_rets) / len(port_rets))
    z = 2.3263 if confidence >= 0.99 else 1.6449
    var_1d_param = round(max(0.0, (z * std_p - mu_p) * 100), 2)
    var_10d_param = round(var_1d_param * _math.sqrt(10), 2)

    covered = sum(1 for r in port_rets if (-r * 100) <= var_1d_hist + 1e-9)
    coverage_pct = round(covered / len(port_rets) * 100, 1)

    # Correlation matrix
    corr = {s: {} for s in syms}
    stats = {}
    for s in syms:
        xs = [ret_by_sym[s][d] for d in common_dates]
        mx = sum(xs) / len(xs)
        sd = _math.sqrt(sum((x - mx) ** 2 for x in xs) / len(xs))
        stats[s] = (xs, mx, sd)
    for s1 in syms:
        for s2 in syms:
            if s1 == s2:
                corr[s1][s2] = 1.0
            else:
                x1, m1, sd1 = stats[s1]
                x2, m2, sd2 = stats[s2]
                if sd1 > 0 and sd2 > 0:
                    cov = sum((a - m1) * (b - m2) for a, b in zip(x1, x2)) / len(x1)
                    corr[s1][s2] = round(max(-1.0, min(1.0, cov / (sd1 * sd2))), 3)
                else:
                    corr[s1][s2] = 0.0

    # Beta vs benchmark (SPY / ^NSEI)
    betas = {}
    bench_cache = {}
    for s in syms:
        meta = market.get(s) or {}
        b_sym = "^NSEI" if meta.get("country") == "IN" else "SPY"
        if b_sym not in bench_cache:
            bd = market.dated_closes(b_sym) or []
            bench_cache[b_sym] = {
                bd[i][0]: _math.log(bd[i][1] / bd[i - 1][1])
                for i in range(1, len(bd)) if bd[i - 1][1] > 0 and bd[i][1] > 0
            } if len(bd) >= 2 else {}
        brets = bench_cache[b_sym]
        bdates = [d for d in common_dates if d in brets]
        if len(bdates) >= 20:
            xs = [ret_by_sym[s][d] for d in bdates]
            ys = [brets[d] for d in bdates]
            mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
            vy = sum((y - my) ** 2 for y in ys) / len(ys)
            if vy > 0:
                cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / len(xs)
                betas[s] = round(cov / vy, 2)

    return {
        "confidence": confidence,
        "positions": [{"symbol": s, "weight_pct": round(weights[s] * 100, 1)} for s in syms],
        "var_1d_hist_pct": var_1d_hist,
        "var_10d_hist_pct": var_10d_hist,
        "var_1d_param_pct": var_1d_param,
        "var_10d_param_pct": var_10d_param,
        "var_coverage_pct": coverage_pct,
        "correlation_matrix": corr,
        "betas": betas,
        "concentration_warnings": warnings,
    }
