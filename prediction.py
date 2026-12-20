"""Stock price prediction — pure-stdlib statistical ensemble.

Five models are fit on daily log-closes and combined with per-horizon
weights derived from a walk-forward backtest (inverse squared RMSE), so
whichever model has actually been most accurate at each horizon carries
the most weight there:

  drift     mean daily log-return over the last 252 sessions
  linear    least-squares trend line on log prices (last 252 sessions)
  ar1       AR(1) on daily log-returns (momentum mean-reverting to its mean)
  momentum  recent 20d mean log-return, decaying 5%/day
  fastmom   recent 5d mean log-return, decaying 20%/day (short-horizon)

(Holt smoothing was in the ensemble until v4: A/B on real data showed
removing it improved both directional accuracy and MAPE.)

Outputs per horizon (1/7/30/90 trading days): point forecast, an 80%
interval scaled from realised volatility and backtest error, a signal,
and technical indicators (RSI-14, SMA-50/200). Forecasts are clamped to
a volatility-based bound so no model can extrapolate absurdly.

This is a statistical estimate on (simulated) historical data — not
financial advice.
"""

import copy
import math
import statistics
from datetime import datetime


def _pstdev(vals):
    """Population stdev via float math.fsum. statistics.pstdev uses exact
    Fraction arithmetic, which is 10-50x slower on float series and was
    the bottleneck in walk-forward backtests over large universes."""
    vals = list(vals)
    n = len(vals)
    if n == 0:
        return 0.0
    mean = math.fsum(vals) / n
    return math.sqrt(math.fsum((v - mean) * (v - mean) for v in vals) / n)

HORIZONS = (1, 7, 30, 90)
MAX_HORIZON = max(HORIZONS)
MODEL_VERSION = "v7-conformal-blend-intervals"
# Magnitude shrinkage (A/B on 226 real-data origins, step=10): raw ensemble
# magnitudes overshoot at every horizon; scaling log-change toward zero
# preserves direction/sign while cutting MAPE. Factors are deliberately
# conservative vs the sample optimum (~0.3-0.5).
SHRINK_BY_BUCKET = {1: 0.8, 7: 0.7, 30: 0.7, 90: 0.5}
# Global interval scale: raw 80% intervals over-covered (~87-91% measured);
# 0.9 lands coverage at ~80-86% by horizon (scripts/ab_interval_scale.py).
INTERVAL_SCALE = 0.9


def widening_factor(avg_abs_surprise_pct):
    """Earnings-event interval widening factor from historical surprise
    magnitude (gentle slope, calibrated by scripts/ab_earn_width.py:
    coverage 88.9% at 17% narrower width than the previous steeper slope):
    ±5% avg surprise -> 1.25x, ±10%+ -> 1.5x, floor 1.25x; unknown -> 1.25x."""
    if avg_abs_surprise_pct is None:
        return 1.25
    return 1 + min(0.5, max(0.25, avg_abs_surprise_pct / 20))
WINDOW = 252          # training window (trading days ≈ 1 year)
BACKTEST_HORIZON = 30
MODEL_NAMES = ("drift", "linear", "ar1", "momentum", "fastmom")


# ----------------------------------------------------------------- helpers
def _mean(xs):
    return sum(xs) / len(xs)


def _log_returns(closes):
    return [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes))]


def _sma(xs, n):
    return _mean(xs[-n:]) if len(xs) >= n else None


def _rsi(closes, period=14):
    """Wilder's RSI over the full series (uses the most recent values)."""
    if len(closes) <= period:
        return None
    gains, losses = [], []
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        gains.append(max(d, 0.0))
        losses.append(max(-d, 0.0))
    avg_g, avg_l = _mean(gains[:period]), _mean(losses[:period])
    for i in range(period, len(gains)):
        avg_g = (avg_g * (period - 1) + gains[i]) / period
        avg_l = (avg_l * (period - 1) + losses[i]) / period
    if avg_l == 0:
        return 100.0
    return 100 - 100 / (1 + avg_g / avg_l)


# ------------------------------------------------------------------- models
def _clamp_path(path_log, last_log, sigma, horizon):
    limit = 3.5 * sigma * math.sqrt(horizon) + 0.05
    return [last_log + max(-limit, min(limit, v - last_log)) for v in path_log]


def _model_paths(closes, horizon=MAX_HORIZON):
    """Return {model: [predicted close for day 1..horizon]}."""
    window = closes[-WINDOW:]
    logs = [math.log(c) for c in window]
    rets = _log_returns(window)
    last_log = logs[-1]
    sigma = _pstdev(rets) if len(rets) > 1 else 0.02
    if sigma <= 0:
        sigma = 0.02
    paths = {}

    # drift: last log price + horizon * mean log-return
    mu = _mean(rets)
    paths["drift"] = [last_log + mu * h for h in range(1, horizon + 1)]

    # linear trend on log prices
    n = len(logs)
    sx, sy = n * (n - 1) / 2, sum(logs)
    sxx = (n - 1) * n * (2 * n - 1) / 6
    slope = (n * sum(i * y for i, y in enumerate(logs)) - sx * sy) / (n * sxx - sx * sx)
    intercept = (sy - slope * sx) / n
    paths["linear"] = [intercept + slope * (n - 1 + h) for h in range(1, horizon + 1)]

    # AR(1) on log-returns, iterated
    mu_r = _mean(rets)
    num = sum((rets[i] - mu_r) * (rets[i - 1] - mu_r) for i in range(1, len(rets)))
    den = sum((r - mu_r) ** 2 for r in rets) or 1.0
    phi = max(-0.9, min(0.9, num / den))
    path, r_prev, acc = [], rets[-1], 0.0
    for _ in range(horizon):
        r_prev = mu_r + phi * (r_prev - mu_r)
        acc += r_prev
        path.append(last_log + acc)
    paths["ar1"] = path

    # momentum: recent 20d mean log-return, decaying 5%/day into the future
    mu20 = _mean(rets[-20:])
    path, acc = [], 0.0
    for h in range(1, horizon + 1):
        acc += mu20 * (0.95 ** (h - 1))
        path.append(last_log + acc)
    paths["momentum"] = path

    # fast momentum: recent 5d mean log-return, decaying 20%/day (short-horizon specialist)
    mu5 = _mean(rets[-5:])
    path, acc = [], 0.0
    for h in range(1, horizon + 1):
        acc += mu5 * (0.80 ** (h - 1))
        path.append(last_log + acc)
    paths["fastmom"] = path

    return {
        name: [math.exp(v) for v in _clamp_path(path, last_log, sigma, horizon)]
        for name, path in paths.items()
    }


def _backtest(closes):
    """Walk-forward test at several origins in the past ~2 years.

    Returns per-model 30d metrics, the 30d weights/ensemble stats (back-compat),
    plus horizon-specific ensemble weights and signed bias per horizon —
    a model that is best at 1d need not be best at 90d. (A damped bias
    correction was A/B-tested and dropped: it cost more MAPE than it gained.)
    """
    n = len(closes)
    origins = list(range(max(260, n - 460), n - MAX_HORIZON, 30))
    equal = {m: 1.0 / len(MODEL_NAMES) for m in MODEL_NAMES}
    if not origins:
        metrics = {m: {"rmse_pct": 0.0, "directional_accuracy_pct": 50.0}
                   for m in MODEL_NAMES}
        extra = {
            "weights_by_horizon": {h: dict(equal) for h in HORIZONS},
            "ensemble_by_horizon": {h: {"rmse_pct": 0.0, "directional_accuracy_pct": 50.0}
                                    for h in HORIZONS},
            "bias_frac_by_horizon": {h: 0.0 for h in HORIZONS},
            "conformal_q_by_horizon": {h: None for h in HORIZONS},
        }
        return metrics, dict(equal), (0.0, 50.0), extra

    origin_data = []  # (base, {h: actual}, paths90)
    for idx in origins:
        base = closes[idx]
        actuals = {h: closes[idx + h] for h in HORIZONS}
        paths = _model_paths(closes[: idx + 1], horizon=MAX_HORIZON)
        origin_data.append((base, actuals, paths))

    weights_by_h, ensemble_by_h, bias_by_h, conformal_q = {}, {}, {}, {}
    for h in HORIZONS:
        rmse = {}
        for m in MODEL_NAMES:
            errs = [paths[m][h - 1] - actuals[h] for _, actuals, paths in origin_data]
            rmse[m] = math.sqrt(_mean([e * e for e in errs]))
        w = {m: 1.0 / (rmse[m] ** 2 or 1e-12) for m in MODEL_NAMES}
        tot = sum(w.values())
        w = {m: x / tot for m, x in w.items()}
        weights_by_h[h] = w
        ens_errs, ens_pct, correct = [], [], 0
        resid = []
        _shrink = SHRINK_BY_BUCKET.get(h, 1.0)
        for base, actuals, paths in origin_data:
            pred = math.exp(sum(w[m] * math.log(paths[m][h - 1]) for m in MODEL_NAMES))
            ens_errs.append(pred - actuals[h])
            ens_pct.append((pred - actuals[h]) / actuals[h])
            correct += (pred >= base) == (actuals[h] >= base)
            pred_shrunk = math.exp(math.log(base)
                                   + _shrink * (math.log(pred) - math.log(base)))
            resid.append(abs(math.log(actuals[h] / pred_shrunk)))
        if len(resid) >= 4:
            _sorted = sorted(resid)
            _k = min(len(_sorted), max(1, math.ceil((len(_sorted) + 1) * 0.8)))
            conformal_q[h] = _sorted[_k - 1]
        else:
            conformal_q[h] = None
        mean_actual = _mean([a[h] for _, a, _ in origin_data])
        ensemble_by_h[h] = {
            "rmse_pct": round(math.sqrt(_mean([e * e for e in ens_errs])) / mean_actual * 100, 2),
            "directional_accuracy_pct": round(correct / len(origins) * 100, 1),
        }
        bias_by_h[h] = _mean(ens_pct)  # signed fraction: + means we overshoot

    h0 = BACKTEST_HORIZON
    metrics = {}
    for m in MODEL_NAMES:
        errs = [paths[m][h0 - 1] - actuals[h0] for _, actuals, paths in origin_data]
        correct = sum((paths[m][h0 - 1] >= base) == (actuals[h0] >= base)
                      for base, actuals, paths in origin_data)
        metrics[m] = {
            "rmse_pct": round(math.sqrt(_mean([e * e for e in errs]))
                              / _mean(closes[-BACKTEST_HORIZON:]) * 100, 2),
            "directional_accuracy_pct": round(correct / len(origins) * 100, 1),
        }
    ens30 = ensemble_by_h[h0]
    extra = {
        "weights_by_horizon": weights_by_h,
        "ensemble_by_horizon": ensemble_by_h,
        "bias_frac_by_horizon": bias_by_h,
        "conformal_q_by_horizon": conformal_q,
    }
    return metrics, weights_by_h[h0], (ens30["rmse_pct"], ens30["directional_accuracy_pct"]), extra


_MC_CACHE = {}


def monte_carlo_fan(closes, days=90, paths=200, seed=1234):
    """Percentile fan from geometric Brownian motion fitted to the last
    252 daily log-returns. Deterministic for a given history (fixed seed).
    Memoized per process (pure function of the closes series)."""
    import random as _random

    _key = (len(closes), round(closes[0], 2) if closes else 0,
            round(closes[-1], 2) if closes else 0,
            round(sum(closes), 2), days, paths, seed)
    if _key in _MC_CACHE:
        return copy.deepcopy(_MC_CACHE[_key])

    rets = _log_returns(closes)[-252:]
    if len(rets) < 60:
        raise ValueError("Insufficient history for Monte Carlo fan")
    mu = _mean(rets)
    sigma = _pstdev(rets) or 0.02
    rng = _random.Random(seed)
    last = float(closes[-1])
    sims = [[last] for _ in range(paths)]
    for p in range(paths):
        price = last
        for _ in range(days):
            price *= math.exp(rng.gauss(mu, sigma))
            sims[p].append(price)
    out = []
    for d in range(1, days + 1):
        col = sorted(s[d] for s in sims)
        def pct(q):
            return round(col[min(paths - 1, max(0, int(q * paths)))], 2)
        out.append({"day": d, "p10": pct(0.10), "p25": pct(0.25),
                    "p50": pct(0.50), "p75": pct(0.75), "p90": pct(0.90)})
    if len(_MC_CACHE) >= 1024:
        _MC_CACHE.pop(next(iter(_MC_CACHE)))
    _MC_CACHE[_key] = copy.deepcopy(out)
    return out


# ------------------------------------------------------------------- public
_PREDICT_CACHE = {}
_PREDICT_CACHE_MAX = 4096


def predict_symbol(symbol, closes, current_price=None, quote=None):
    """Memoized wrapper: predict_symbol is a pure function of the closes
    series, and backfills/accuracy jobs recompute the same origins many
    times within a process. Cache key fingerprints the series cheaply."""
    closes = list(closes)
    if current_price:
        closes[-1] = float(current_price)
    if len(closes) < WINDOW + BACKTEST_HORIZON + 30:
        return _predict_symbol_uncached(symbol, closes, None, quote)
    key = (symbol.upper(), len(closes), round(closes[0], 2),
           round(closes[len(closes) // 2], 2), round(closes[-1], 2),
           round(sum(closes), 2))
    cached = _PREDICT_CACHE.get(key)
    if cached is not None:
        payload = copy.deepcopy(cached)
    else:
        payload = _predict_symbol_uncached(symbol, closes, None, None)
        if len(_PREDICT_CACHE) >= _PREDICT_CACHE_MAX:
            _PREDICT_CACHE.pop(next(iter(_PREDICT_CACHE)))
        _PREDICT_CACHE[key] = copy.deepcopy(payload)
    if quote:
        payload.update({
            "name": quote["name"], "currency": quote["currency"],
            "market": quote.get("market", ""), "country": quote.get("country", ""),
        })
    return payload


def _predict_symbol_uncached(symbol, closes, current_price=None, quote=None):
    """Full prediction payload for one symbol from its daily closes."""
    closes = list(closes)
    if current_price:
        closes[-1] = float(current_price)
    if len(closes) < WINDOW + BACKTEST_HORIZON + 30:
        raise ValueError("Insufficient history for a reliable prediction")

    paths = _model_paths(closes)
    metrics, weights, ens_stats, bt_extra = _backtest(closes)
    ens_rmse_pct, ens_dir_pct = ens_stats
    weights_by_h = bt_extra["weights_by_horizon"]
    bias_by_h = bt_extra["bias_frac_by_horizon"]

    last = closes[-1]
    rets = _log_returns(closes)
    sigma_daily = _pstdev(rets[-252:]) or 0.02
    vol30 = _pstdev(rets[-30:]) if len(rets) >= 30 else sigma_daily
    rmse30_frac = ens_rmse_pct / 100.0

    def _bucket(day):  # nearest modelled horizon for a given forecast day
        return 1 if day <= 3 else 7 if day <= 14 else 30 if day <= 45 else 90

    ensemble_path = []
    for day in range(1, MAX_HORIZON + 1):
        hb = _bucket(day)
        w = weights_by_h[hb]
        pred = math.exp(sum(w[m] * math.log(paths[m][day - 1]) for m in MODEL_NAMES))
        shrink = SHRINK_BY_BUCKET.get(hb, 1.0)
        if shrink != 1.0:
            pred = math.exp(math.log(last) + (math.log(pred) - math.log(last)) * shrink)
        ensemble_path.append(pred)

    predictions = []
    for h in HORIZONS:
        pred = ensemble_path[h - 1]
        sigma_h = min(max(sigma_daily * math.sqrt(h), rmse30_frac * math.sqrt(h / BACKTEST_HORIZON)), 0.6) * INTERVAL_SCALE
        # Conformal blend (A/B winner, scripts/ab_conformal_intervals.py):
        # geometric mean of sigma halfwidth and per-symbol conformal q,
        # clamped to [0.25x, 4x] of the sigma halfwidth for safety.
        hw = 1.2816 * sigma_h
        q_conf = (bt_extra.get("conformal_q_by_horizon") or {}).get(h)
        if q_conf and q_conf > 0 and hw > 0:
            eff_hw = math.exp(0.5 * (math.log(hw) + math.log(q_conf)))
            eff_hw = min(max(eff_hw, 0.25 * hw), 4.0 * hw)
        else:
            eff_hw = hw
        predictions.append({
            "horizon_days": h,
            "predicted_price": round(pred, 2),
            "change_pct": round((pred / last - 1) * 100, 2),
            "low": round(pred * math.exp(-eff_hw), 2),   # 80% interval
            "high": round(pred * math.exp(eff_hw), 2),
        })

    def signal_for(h):
        pred = ensemble_path[h - 1]
        change = (pred / last - 1)
        threshold = 0.5 * sigma_daily * math.sqrt(h)
        if change > threshold:
            return "Bullish"
        if change < -threshold:
            return "Bearish"
        return "Neutral"

    p30 = next(p for p in predictions if p["horizon_days"] == 30)
    agree = sum(
        1 for m in MODEL_NAMES
        if (paths[m][29] >= last) == (p30["predicted_price"] >= last)
    )
    agreement_pct = agree / len(MODEL_NAMES) * 100
    if ens_dir_pct >= 55 and agreement_pct >= 75:
        confidence = "High"
    elif ens_dir_pct >= 50 or agreement_pct >= 50:
        confidence = "Medium"
    else:
        confidence = "Low"

    sma50, sma200 = _sma(closes, 50), _sma(closes, 200)
    rsi = _rsi(closes)
    # Volatility regime: percentile of current 20d realized vol within its
    # own last-year distribution of rolling 20d vols.
    _rv = [_pstdev(rets[i - 20:i])
           for i in range(20, len(rets))][-252:]
    vol_pctile = (round(sum(1 for v in _rv if v <= _rv[-1]) / len(_rv) * 100, 1)
                  if _rv else None)
    vol_regime = ("Low" if vol_pctile is not None and vol_pctile < 33 else
                  "Normal" if vol_pctile is not None and vol_pctile < 67 else
                  "Elevated" if vol_pctile is not None and vol_pctile < 85 else
                  "High" if vol_pctile is not None else "Unknown")
    if sma50 and sma200 and last > sma50 > sma200:
        trend = "Uptrend"
    elif sma50 and sma200 and last < sma50 < sma200:
        trend = "Downtrend"
    else:
        trend = "Sideways / mixed"

    # Trend strength 0-100: alignment of price/SMA50/SMA200, SMA50 slope,
    # 20d momentum sign, and RSI distance from 50.
    strength = 50.0
    if sma50 and sma200:
        strength += 10 if last > sma50 else -10
        strength += 15 if sma50 > sma200 else -15
        sma50_20ago = _sma(closes[:-20], 50) if len(closes) > 70 else None
        if sma50_20ago:
            strength += 10 if sma50 > sma50_20ago else -10
    if len(closes) > 21:
        mom20 = closes[-1] / closes[-21] - 1
        strength += max(-10, min(10, mom20 * 200))
    if rsi is not None:
        strength += max(-15, min(15, (rsi - 50) / 5))
    trend_strength = round(max(0.0, min(100.0, strength)), 1)
    trend_strength_label = ("Strong bullish" if trend_strength >= 70 else
                            "Bullish" if trend_strength >= 55 else
                            "Neutral" if trend_strength > 45 else
                            "Bearish" if trend_strength >= 30 else
                            "Strong bearish")

    payload = {
        "symbol": symbol.upper(),
        "model_version": MODEL_VERSION,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "current_price": round(last, 2),
        "predictions": predictions,
        "forecast_path": [round(v, 2) for v in ensemble_path],
        "signal": signal_for(30),
        "signals": {str(h): signal_for(h) for h in HORIZONS},
        "confidence": confidence,
        "model_agreement_pct": round(agreement_pct, 1),
        "backtest": {
            "horizon_days": BACKTEST_HORIZON,
            "ensemble": {"rmse_pct": ens_rmse_pct, "directional_accuracy_pct": ens_dir_pct},
            "models": metrics,
            "weights": {m: round(w, 3) for m, w in weights.items()},
            "weights_by_horizon": {
                str(h): {m: round(x, 3) for m, x in weights_by_h[h].items()}
                for h in HORIZONS},
            "ensemble_by_horizon": {
                str(h): bt_extra["ensemble_by_horizon"][h] for h in HORIZONS},
            "bias_pct_by_horizon": {  # diagnostic: signed mean backtest error %
                str(h): round(bias_by_h[h] * 100, 2) for h in HORIZONS},
        },
        "indicators": {
            "rsi_14": round(rsi, 1) if rsi is not None else None,
            "sma_50": round(sma50, 2) if sma50 else None,
            "sma_200": round(sma200, 2) if sma200 else None,
            "volatility_30d_annualized_pct": round(vol30 * math.sqrt(252) * 100, 1),
            "volatility_regime": vol_regime,
            "volatility_percentile": vol_pctile,
            "trend": trend,
            "trend_strength": trend_strength,
            "trend_strength_label": trend_strength_label,
            "high_52w": round(max(closes[-252:]), 2),
            "low_52w": round(min(closes[-252:]), 2),
            "pct_from_52w_high": round((last / max(closes[-252:]) - 1) * 100, 2),
        },
        "method": "Ensemble of drift, linear-trend, AR(1) and decaying 20d/5d "
                  "momentum on daily log-prices; per-horizon weights from a walk-forward "
                  f"backtest (inverse-RMSE). Model {MODEL_VERSION}.",
        "disclaimer": "Statistical forecast on historical data — not financial advice.",
    }
    payload["drivers"] = compute_driver_attributions(
        closes, p30["change_pct"], horizon_days=30)
    if quote:
        payload.update({
            "name": quote["name"], "currency": quote["currency"],
            "market": quote.get("market", ""), "country": quote.get("country", ""),
        })
    return payload


DRIVER_NAMES = ("momentum", "volatility", "rsi", "ma_distance", "volume", "regime")
_DRIVER_WEIGHTS = {
    "momentum": 1.0, "volatility": 0.6, "rsi": 0.8,
    "ma_distance": 0.8, "volume": 0.4, "regime": 0.5,
}


def _clip01(x, bound=1.0):
    return max(-bound, min(bound, float(x)))


def _driver_features(closes, volumes=None):
    """Compute normalised driver features from closes (+ optional volumes).
    Every driver degrades to score 0/value None when its input is missing."""
    feats = {name: {"value": None, "score": 0.0} for name in DRIVER_NAMES}
    try:
        cs = [float(c) for c in closes if c is not None]
    except (TypeError, ValueError):
        cs = []
    if len(cs) < 2 or cs[-1] <= 0:
        return feats
    last = cs[-1]
    rets = _log_returns(cs)
    # Momentum: 20-session log-return scaled by recent realised volatility.
    if len(cs) > 21:
        mom = (last / cs[-21] - 1.0) * 100.0
        vol_daily = _pstdev(rets[-20:]) if len(rets) >= 20 else None
        scale = max(2.0, (vol_daily or 0.01) * math.sqrt(20) * 100.0)
        feats["momentum"] = {"value": round(mom, 3),
                             "score": _clip01(mom / scale)}
    # Volatility: recent 30d annualised vs 252d baseline (high vol = negative).
    if len(rets) >= 5:
        vol30 = _pstdev(rets[-30:]) if len(rets) >= 5 else 0.0
        vol_long = _pstdev(rets[-252:]) or vol30
        ann = vol30 * math.sqrt(252) * 100.0
        ratio = (vol30 / vol_long) if vol_long > 0 else 1.0
        feats["volatility"] = {"value": round(ann, 2),
                               "score": _clip01(-(ratio - 1.0))}
    # RSI: distance from neutral 50.
    if len(cs) >= 15:
        rsi = _rsi(cs)
        if rsi is not None:
            feats["rsi"] = {"value": round(rsi, 2),
                            "score": _clip01((rsi - 50.0) / 25.0)}
    # MA distance: price vs SMA-50.
    sma50 = _sma(cs, 50)
    if sma50:
        dist = (last / sma50 - 1.0) * 100.0
        feats["ma_distance"] = {"value": round(dist, 3),
                                "score": _clip01(dist / 10.0)}
    # Volume: 5d average vs 20d average when volumes are supplied.
    try:
        vols = [float(v) for v in (volumes or []) if v is not None]
    except (TypeError, ValueError):
        vols = []
    if len(vols) >= 20 and sum(vols[-20:]) > 0:
        v5 = sum(vols[-5:]) / 5.0
        v20 = sum(vols[-20:]) / 20.0
        ratio = v5 / v20 - 1.0
        feats["volume"] = {"value": round(ratio * 100.0, 2),
                           "score": _clip01(ratio)}
    # Regime: SMA alignment / trend regime.
    sma200 = _sma(cs, 200)
    if sma50 and sma200:
        if last > sma50 > sma200:
            trend_score = 1.0
        elif last < sma50 < sma200:
            trend_score = -1.0
        else:
            trend_score = _clip01((last / sma50 - 1.0) * 5.0)
        feats["regime"] = {"value": "Uptrend" if trend_score > 0.25 else
                           "Downtrend" if trend_score < -0.25 else "Sideways",
                           "score": trend_score}
    return feats


def compute_driver_attributions(closes, predicted_change_pct, horizon_days=30,
                                volumes=None):
    """Attribute a predicted % change across the fixed driver set.

    Feature scores are signed pressure estimates in [-1, 1]; weights turn
    them into raw pressures, which are normalised so the rounded
    contributions sum exactly to ``predicted_change_pct``. Deterministic,
    and missing inputs fall back to score 0 (never raises / NaN)."""
    try:
        delta = float(predicted_change_pct)
    except (TypeError, ValueError):
        delta = 0.0
    if not math.isfinite(delta):
        delta = 0.0
    feats = _driver_features(closes, volumes=volumes)
    raw = {name: _DRIVER_WEIGHTS[name] * float(feats[name]["score"] or 0.0)
           for name in DRIVER_NAMES}
    total_raw = sum(raw.values())
    if abs(total_raw) < 1e-9:
        raw = {name: _DRIVER_WEIGHTS[name] for name in DRIVER_NAMES}
        total_raw = sum(raw.values())
    contrib = {}
    running = 0.0
    for idx, name in enumerate(DRIVER_NAMES):
        if idx == len(DRIVER_NAMES) - 1:
            contrib[name] = round(delta - running, 4)
        else:
            c = round(delta * raw[name] / total_raw, 4)
            contrib[name] = c
            running += c
    items = []
    for name in DRIVER_NAMES:
        f = feats[name]
        items.append({
            "driver": name,
            "name": name,
            "contribution_pct": contrib[name],
            "value": f["value"],
            "score": round(float(f["score"] or 0.0), 4),
        })
    return {
        "horizon_days": horizon_days,
        "total_change_pct": round(delta, 4),
        "contributions_pct": contrib,
        "items": items,
        "features": {name: feats[name] for name in DRIVER_NAMES},
        "method": "signed driver sensitivity attribution, normalised to the "
                  f"{horizon_days}d predicted change",
    }


def explain_forecast(symbol, closes, horizon_days=30, volumes=None):
    """Decompose predicted log-delta into per-model weighted contributions
    so that sum(contributions) == predicted_change_pct (within rounding),
    plus a feature-driver breakdown (momentum, volatility, RSI, MA distance,
    volume, regime) that sums to the same predicted delta."""
    payload = predict_symbol(symbol, closes)
    last = float(closes[-1])
    pred_row = next((p for p in payload["predictions"] if p["horizon_days"] == horizon_days),
                    payload["predictions"][0])
    total_delta_pct = float(pred_row["change_pct"])
    weights = payload.get("weights_by_horizon", {}).get(horizon_days) or payload.get("model_weights") or {}
    if not weights:
        weights = {m: 1.0 / len(MODEL_NAMES) for m in MODEL_NAMES}
    tot_w = sum(weights.values()) or 1.0
    contributions = {}
    running = 0.0
    items = list(weights.items())
    for idx, (m, w) in enumerate(items):
        if idx == len(items) - 1:
            contributions[m] = round(total_delta_pct - running, 4)
        else:
            c = round(total_delta_pct * (w / tot_w), 4)
            contributions[m] = c
            running += c
    return {
        "symbol": symbol.upper(),
        "horizon_days": horizon_days,
        "last_price": round(last, 2),
        "predicted_price": pred_row["predicted_price"],
        "predicted_change_pct": total_delta_pct,
        "contributions_pct": contributions,
        "drivers": compute_driver_attributions(
            closes, total_delta_pct, horizon_days=horizon_days, volumes=volumes),
        "disclaimer": "Attribution is a descriptive decomposition, not financial advice.",
    }
