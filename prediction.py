"""Stock price prediction — pure-stdlib statistical ensemble.

Four models are fit on daily log-closes and combined with weights derived
from a walk-forward backtest (inverse squared RMSE), so whichever model
has actually been most accurate recently carries the most weight:

  drift   mean daily log-return over the last 252 sessions
  linear  least-squares trend line on log prices (last 252 sessions)
  holt    Holt's linear-trend exponential smoothing on log prices
  ar1     AR(1) on daily log-returns (momentum mean-reverting to its mean)

Outputs per horizon (1/7/30/90 trading days): point forecast, an 80%
interval scaled from realised volatility and backtest error, a signal,
and technical indicators (RSI-14, SMA-50/200). Forecasts are clamped to
a volatility-based bound so no model can extrapolate absurdly.

This is a statistical estimate on (simulated) historical data — not
financial advice.
"""

import math
import statistics
from datetime import datetime

HORIZONS = (1, 7, 30, 90)
MAX_HORIZON = max(HORIZONS)
WINDOW = 252          # training window (trading days ≈ 1 year)
BACKTEST_HORIZON = 30
MODEL_NAMES = ("drift", "linear", "holt", "ar1")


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
    sigma = statistics.pstdev(rets) if len(rets) > 1 else 0.02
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

    # Holt's exponential smoothing (level + trend) on log prices
    alpha, beta = 0.2, 0.05
    level, trend = logs[0], logs[1] - logs[0]
    for x in logs[1:]:
        prev_level, prev_trend = level, trend
        level = alpha * x + (1 - alpha) * (level + trend)
        trend = beta * (level - prev_level) + (1 - beta) * prev_trend
    paths["holt"] = [level + trend * h for h in range(1, horizon + 1)]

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

    return {
        name: [math.exp(v) for v in _clamp_path(path, last_log, sigma, horizon)]
        for name, path in paths.items()
    }


def _backtest(closes):
    """Walk-forward test: forecast BACKTEST_HORIZON days ahead from several
    origins in the past year, training only on data available at each origin."""
    n = len(closes)
    origins = list(range(n - 370, n - BACKTEST_HORIZON, 30))
    errors = {m: [] for m in MODEL_NAMES}
    correct = {m: 0 for m in MODEL_NAMES}
    ensemble_errors = []  # filled in after weights are known (second pass)
    origin_data = []
    for idx in origins:
        base = closes[idx]
        actual = closes[idx + BACKTEST_HORIZON]
        paths = _model_paths(closes[: idx + 1], horizon=BACKTEST_HORIZON)
        origin_data.append((base, actual, paths))
        for m in MODEL_NAMES:
            pred = paths[m][BACKTEST_HORIZON - 1]
            errors[m].append(pred - actual)
            if (pred >= base) == (actual >= base):
                correct[m] += 1
    if not origins:
        return {m: {"rmse_pct": 0.0, "directional_accuracy_pct": 50.0} for m in MODEL_NAMES}, \
            {m: 1.0 / len(MODEL_NAMES) for m in MODEL_NAMES}, 50.0
    rmse = {m: math.sqrt(_mean([e * e for e in errors[m]])) for m in MODEL_NAMES}
    weights = {m: 1.0 / (rmse[m] ** 2 or 1e-12) for m in MODEL_NAMES}
    total = sum(weights.values())
    weights = {m: w / total for m, w in weights.items()}
    ens_correct = 0
    for base, actual, paths in origin_data:
        pred = math.exp(sum(weights[m] * math.log(paths[m][-1]) for m in MODEL_NAMES))
        ensemble_errors.append(pred - actual)
        if (pred >= base) == (actual >= base):
            ens_correct += 1
    metrics = {
        m: {
            "rmse_pct": round(rmse[m] / _mean(closes[-BACKTEST_HORIZON:]) * 100, 2),
            "directional_accuracy_pct": round(correct[m] / len(origins) * 100, 1),
        }
        for m in MODEL_NAMES
    }
    ens_rmse_pct = round(
        math.sqrt(_mean([e * e for e in ensemble_errors]))
        / _mean(closes[-BACKTEST_HORIZON:]) * 100, 2)
    ens_dir = round(ens_correct / len(origins) * 100, 1)
    return metrics, weights, (ens_rmse_pct, ens_dir)


# ------------------------------------------------------------------- public
def predict_symbol(symbol, closes, current_price=None, quote=None):
    """Full prediction payload for one symbol from its daily closes."""
    closes = list(closes)
    if current_price:
        closes[-1] = float(current_price)
    if len(closes) < WINDOW + BACKTEST_HORIZON + 30:
        raise ValueError("Insufficient history for a reliable prediction")

    paths = _model_paths(closes)
    metrics, weights, ens_stats = _backtest(closes)
    ens_rmse_pct, ens_dir_pct = ens_stats

    last = closes[-1]
    rets = _log_returns(closes)
    sigma_daily = statistics.pstdev(rets[-252:]) or 0.02
    vol30 = statistics.pstdev(rets[-30:]) if len(rets) >= 30 else sigma_daily
    rmse30_frac = ens_rmse_pct / 100.0

    ensemble_path = [
        math.exp(sum(weights[m] * math.log(paths[m][h]) for m in MODEL_NAMES))
        for h in range(MAX_HORIZON)
    ]

    predictions = []
    for h in HORIZONS:
        pred = ensemble_path[h - 1]
        sigma_h = min(max(sigma_daily * math.sqrt(h), rmse30_frac * math.sqrt(h / BACKTEST_HORIZON)), 0.6)
        predictions.append({
            "horizon_days": h,
            "predicted_price": round(pred, 2),
            "change_pct": round((pred / last - 1) * 100, 2),
            "low": round(pred * math.exp(-1.2816 * sigma_h), 2),   # 80% interval
            "high": round(pred * math.exp(1.2816 * sigma_h), 2),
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
    if sma50 and sma200 and last > sma50 > sma200:
        trend = "Uptrend"
    elif sma50 and sma200 and last < sma50 < sma200:
        trend = "Downtrend"
    else:
        trend = "Sideways / mixed"

    payload = {
        "symbol": symbol.upper(),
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
        },
        "indicators": {
            "rsi_14": round(rsi, 1) if rsi is not None else None,
            "sma_50": round(sma50, 2) if sma50 else None,
            "sma_200": round(sma200, 2) if sma200 else None,
            "volatility_30d_annualized_pct": round(vol30 * math.sqrt(252) * 100, 1),
            "trend": trend,
        },
        "method": "Ensemble of drift, linear-trend, Holt smoothing and AR(1) "
                  "on daily log-prices; weights from a walk-forward 30-day "
                  "backtest (inverse-RMSE).",
        "disclaimer": "Statistical forecast on historical data — not financial advice.",
    }
    if quote:
        payload.update({
            "name": quote["name"], "currency": quote["currency"],
            "market": quote.get("market", ""), "country": quote.get("country", ""),
        })
    return payload
