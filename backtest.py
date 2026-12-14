"""SMA-crossover backtest simulator on daily closes.

Signals are computed at each close (fast SMA vs slow SMA) and executed at
the *next* close, so there is no look-ahead. Fractional shares, fee as a
percentage of traded value. Buy-and-hold from the first computable signal
bar is reported for comparison.
"""

import math
import statistics


def _pstdev(vals):
    """Float population stdev (statistics.pstdev's exact-Fraction path is
    far too slow on float series in hot loops)."""
    vals = list(vals)
    n = len(vals)
    if n == 0:
        return 0.0
    mean = math.fsum(vals) / n
    return math.sqrt(math.fsum((v - mean) * (v - mean) for v in vals) / n)


def _sma(closes, period):
    out = [None] * len(closes)
    window = 0.0
    for i, c in enumerate(closes):
        window += c
        if i >= period:
            window -= closes[i - period]
        if i >= period - 1:
            out[i] = window / period
    return out


def _simulate(dated_closes, signal_at, start, fee_pct=0.1, initial=100.0,
              max_points=500, insufficient="Insufficient history",
              slippage_pct=0.0):
    """Run a long-only strategy: signal_at(i, position) is evaluated at
    each close from `start` and executed at the NEXT close (no look-ahead).
    Returns the shared result shape (callers add strategy parameters)."""
    if slippage_pct < 0:
        raise ValueError("slippage_pct must be >= 0")
    dates = [d for d, _ in dated_closes]
    closes = [float(c) for _, c in dated_closes]
    if len(closes) <= start + 1:
        raise ValueError(insufficient)

    cash, shares, position = initial, 0.0, False
    pending = None
    trades, equity = [], []
    exposed_bars = 0
    entry_cost, closed_pnls = 0.0, []
    bh_base = closes[start]
    for i in range(start, len(closes)):
        price = closes[i]
        if pending == "buy" and not position:
            exec_price = price * (1 + slippage_pct / 100)
            shares = cash * (1 - fee_pct / 100) / exec_price
            entry_cost = cash
            cash = 0.0
            position = True
            trades.append({"date": dates[i], "action": "buy",
                           "price": round(exec_price, 2)})
        elif pending == "sell" and position:
            exec_price = price * (1 - slippage_pct / 100)
            cash = shares * exec_price * (1 - fee_pct / 100)
            shares = 0.0
            position = False
            trades.append({"date": dates[i], "action": "sell",
                           "price": round(exec_price, 2)})
            if entry_cost > 0:
                closed_pnls.append((cash / entry_cost - 1) * 100)
                entry_cost = 0.0
        pending = None
        want = signal_at(i, position)
        if want == "buy" and not position:
            pending = "buy"
        elif want == "sell" and position:
            pending = "sell"
        if position:
            exposed_bars += 1
        equity.append({
            "date": dates[i],
            "value": round(cash + shares * price, 2),
            "buyhold": round(initial * price / bh_base, 2),
        })

    _vals = [p["value"] for p in equity]
    _rets = [_vals[i] / _vals[i - 1] - 1 for i in range(1, len(_vals)) if _vals[i - 1] > 0]
    sharpe = sortino = None
    if len(_rets) >= 20:
        _sd = _pstdev(_rets)
        if _sd > 1e-4:  # below this, return variance is rounding noise
            sharpe = round(statistics.mean(_rets) / _sd * (252 ** 0.5), 2)
        _down = [min(r, 0.0) for r in _rets]
        _dsd = _pstdev(_down) if len(_down) >= 20 else 0.0
        if _dsd > 1e-4:
            sortino = round(statistics.mean(_rets) / _dsd * (252 ** 0.5), 2)
    peak, peak_i, max_dd, max_dd_bars = equity[0]["value"], 0, 0.0, 0
    for i, point in enumerate(equity):
        if point["value"] > peak:
            peak, peak_i = point["value"], i
        if peak > 0:
            dd_now = (point["value"] / peak - 1) * 100
            if dd_now < max_dd:
                max_dd, max_dd_bars = dd_now, i - peak_i
    if len(equity) > max_points:
        step = (len(equity) + max_points - 1) // max_points
        equity = equity[::step] + ([equity[-1]] if (len(equity) - 1) % step else [])
    final = equity[-1]["value"]
    wins = [p for p in closed_pnls if p > 0]
    losses = [p for p in closed_pnls if p < 0]
    return {
        "fee_pct": fee_pct, "slippage_pct": slippage_pct, "initial": initial,
        "closed_trades": len(closed_pnls),
        "win_rate_pct": (round(len(wins) / len(closed_pnls) * 100, 1)
                         if closed_pnls else None),
        "avg_win_pct": round(sum(wins) / len(wins), 2) if wins else None,
        "avg_loss_pct": round(sum(losses) / len(losses), 2) if losses else None,
        "start_date": dates[start], "end_date": dates[-1],
        "final_value": final,
        "total_return_pct": round((final / initial - 1) * 100, 2),
        "buyhold_return_pct": round((closes[-1] / bh_base - 1) * 100, 2),
        "max_drawdown_pct": round(max_dd, 2),
        "max_dd_duration_bars": max_dd_bars,
        "exposure_pct": round(exposed_bars / max(1, len(dates) - start) * 100, 1),
        "sharpe_ratio": sharpe,
        "sortino_ratio": sortino,
        "cagr_pct": (round(((final / initial) ** (252 / (len(dates) - start)) - 1) * 100, 2)
                     if len(dates) - start >= 252 and final > 0 else None),
        "n_trades": len(trades),
        "trades": trades,
        "equity": equity,
    }


def sma_crossover(dated_closes, fast=20, slow=50, fee_pct=0.1, initial=100.0,
                  max_points=500, slippage_pct=0.0):
    closes = [float(c) for _, c in dated_closes]
    fast_sma = _sma(closes, fast)
    slow_sma = _sma(closes, slow)

    def signal_at(i, position):
        if fast_sma[i] > slow_sma[i]:
            return "buy"
        if fast_sma[i] < slow_sma[i]:
            return "sell"
        return None

    result = _simulate(dated_closes, signal_at, slow - 1, fee_pct, initial,
                       max_points, "Insufficient history for these SMA periods",
                       slippage_pct=slippage_pct)
    return {"strategy": "sma", "fast": fast, "slow": slow, **result}


def _rsi_series(closes, period):
    """Wilder's RSI per bar (None until `period` closes exist), matching
    prediction._rsi's smoothing."""
    out = [None] * len(closes)
    if len(closes) <= period:
        return out
    gains = [max(closes[i] - closes[i - 1], 0.0) for i in range(1, len(closes))]
    losses = [max(closes[i - 1] - closes[i], 0.0) for i in range(1, len(closes))]
    avg_g = sum(gains[:period]) / period
    avg_l = sum(losses[:period]) / period
    for i in range(period, len(closes)):
        if i > period:
            avg_g = (avg_g * (period - 1) + gains[i - 1]) / period
            avg_l = (avg_l * (period - 1) + losses[i - 1]) / period
        out[i] = 100.0 if avg_l == 0 else 100 - 100 / (1 + avg_g / avg_l)
    return out


def rsi_mean_reversion(dated_closes, period=14, oversold=30.0, overbought=70.0,
                       fee_pct=0.1, initial=100.0, max_points=500,
                       slippage_pct=0.0):
    """Buy when RSI < oversold, sell when RSI > overbought (executed at the
    next close like sma_crossover)."""
    if period < 2:
        raise ValueError("RSI period must be >= 2")
    if not 0 < oversold < overbought < 100:
        raise ValueError("Require 0 < oversold < overbought < 100")
    closes = [float(c) for _, c in dated_closes]
    rsi = _rsi_series(closes, period)

    def signal_at(i, position):
        if rsi[i] is None:
            return None
        if rsi[i] < oversold:
            return "buy"
        if rsi[i] > overbought:
            return "sell"
        return None

    result = _simulate(dated_closes, signal_at, period, fee_pct, initial,
                       max_points, "Insufficient history for this RSI period",
                       slippage_pct=slippage_pct)
    return {"strategy": "rsi", "period": period, "oversold": oversold,
            "overbought": overbought, **result}


def _ema_series(values, period):
    """EMA per bar (None until `period` values exist; SMA-seeded)."""
    out = [None] * len(values)
    if len(values) < period:
        return out
    k = 2 / (period + 1)
    ema = sum(values[:period]) / period
    out[period - 1] = ema
    for i in range(period, len(values)):
        ema = values[i] * k + ema * (1 - k)
        out[i] = ema
    return out


def macd_strategy(dated_closes, fast=12, slow=26, signal=9, fee_pct=0.1,
                  initial=100.0, max_points=500, slippage_pct=0.0):
    """MACD momentum: buy when MACD crosses above its signal line, sell
    when it crosses below (evaluated at close, executed next close)."""
    if not 2 <= fast < slow:
        raise ValueError("Require 2 <= fast < slow")
    if not 2 <= signal <= 50:
        raise ValueError("signal must be between 2 and 50")
    closes = [float(c) for _, c in dated_closes]
    ema_fast = _ema_series(closes, fast)
    ema_slow = _ema_series(closes, slow)
    macd_raw = [(f - s) if (f is not None and s is not None) else None
                for f, s in zip(ema_fast, ema_slow)]
    first = slow - 1  # first index with a MACD value
    sig_series = [None] * len(closes)
    if first + signal <= len(closes):
        seg = macd_raw[first:first + signal]
        k = 2 / (signal + 1)
        line = sum(seg) / signal
        sig_series[first + signal - 1] = line
        for i in range(first + signal, len(closes)):
            line = macd_raw[i] * k + line * (1 - k)
            sig_series[i] = line
    start = first + signal - 1

    def signal_at(i, position):
        if macd_raw[i] is None or sig_series[i] is None:
            return None
        if macd_raw[i] > sig_series[i]:
            return "buy"
        if macd_raw[i] < sig_series[i]:
            return "sell"
        return None

    result = _simulate(dated_closes, signal_at, start, fee_pct, initial,
                       max_points, "Insufficient history for these MACD periods",
                       slippage_pct=slippage_pct)
    return {"strategy": "macd", "fast": fast, "slow": slow, "signal": signal,
            **result}


def bollinger_breakout(dated_closes, period=20, mult=2.0, fee_pct=0.1,
                       initial=100.0, max_points=500, slippage_pct=0.0):
    """Breakout: buy when close > SMA(period) + mult*sigma(period),
    sell when close falls below the SMA."""
    import statistics

    if period < 2:
        raise ValueError("period must be >= 2")
    if mult <= 0:
        raise ValueError("mult must be > 0")
    closes = [float(c) for _, c in dated_closes]
    sma = _sma(closes, period)
    upper = [None] * len(closes)
    for i in range(period - 1, len(closes)):
        upper[i] = sma[i] + mult * _pstdev(closes[i - period + 1:i + 1])

    def signal_at(i, position):
        if upper[i] is None:
            return None
        if closes[i] > upper[i]:
            return "buy"
        if closes[i] < sma[i]:
            return "sell"
        return None

    result = _simulate(dated_closes, signal_at, period - 1, fee_pct, initial,
                       max_points, "Insufficient history for this Bollinger period",
                       slippage_pct=slippage_pct)
    return {"strategy": "bollinger", "period": period, "mult": mult, **result}


def _split_half(dated_closes, param_sets, runner, fee_pct=0.1, slippage_pct=0.0,
                sort_by="return"):
    """Run `runner(series, fee_pct=, max_points=, **params)` on train/test/
    full halves for each param dict; combos raising ValueError (insufficient
    history for the split) are skipped. Top-5 by train return."""
    mid = len(dated_closes) // 2
    train, test = dated_closes[:mid], dated_closes[mid:]
    results = []
    for params in param_sets:
        try:
            tr = runner(train, fee_pct=fee_pct, max_points=10,
                        slippage_pct=slippage_pct, **params)
            te = runner(test, fee_pct=fee_pct, max_points=10,
                        slippage_pct=slippage_pct, **params)
            full = runner(dated_closes, fee_pct=fee_pct, max_points=2,
                          slippage_pct=slippage_pct, **params)
        except ValueError:
            continue
        results.append({
            **params,
            "train_return_pct": tr["total_return_pct"],
            "test_return_pct": te["total_return_pct"],
            "full_return_pct": full["total_return_pct"],
            "max_drawdown_pct": full["max_drawdown_pct"],
            "train_sharpe": tr.get("sharpe_ratio"),
            "test_sharpe": te.get("sharpe_ratio"),
            "full_sharpe": full.get("sharpe_ratio"),
            "train_sortino": tr.get("sortino_ratio"),
            "test_sortino": te.get("sortino_ratio"),
            "full_sortino": full.get("sortino_ratio"),
        })
        for _prefix, _res in (("train", tr), ("test", te), ("full", full)):
            _cagr, _dd = _res.get("cagr_pct"), _res.get("max_drawdown_pct")
            results[-1][_prefix + "_calmar"] = (
                round(_cagr / abs(_dd), 3) if _cagr is not None and _dd and _dd < 0 else None)
    if sort_by in ("sharpe", "sortino", "calmar"):
        _key = "train_" + sort_by
        results.sort(key=lambda r: r[_key] if r[_key] is not None else -1e9,
                     reverse=True)
    elif sort_by == "robust":
        results.sort(key=lambda r: min(r["train_return_pct"], r["test_return_pct"]),
                     reverse=True)
    else:
        results.sort(key=lambda r: r["train_return_pct"], reverse=True)
    return {
        "evaluated": len(results),
        "best_train": results[0] if results else None,
        "top": results[:5],
        "warning": "Only parameters that also held up on the second half "
                   "(test) deserve trust; train-only winners are overfit.",
    }


def optimize_sma(dated_closes, fee_pct=0.1, slippage_pct=0.0, sort_by="return",
                 fasts=(5, 10, 20, 30), slows=(20, 50, 100, 200)):
    """Grid-search SMA pairs on the first half (train), then report the
    top-5 by train return with their second-half (test) and full-history
    returns. Split-half validation exposes overfit parameter choices."""
    combos = [{"fast": f, "slow": s} for f in fasts for s in slows if f < s]
    return _split_half(dated_closes, combos, sma_crossover, fee_pct, slippage_pct,
                       sort_by=sort_by)


def optimize_rsi(dated_closes, fee_pct=0.1, slippage_pct=0.0, sort_by="return",
                 periods=(7, 14, 21), oversolds=(25, 30), overbought=70.0):
    combos = [{"period": p, "oversold": o, "overbought": overbought}
              for p in periods for o in oversolds]
    return _split_half(dated_closes, combos, rsi_mean_reversion, fee_pct,
                       slippage_pct, sort_by=sort_by)


def optimize_macd(dated_closes, fee_pct=0.1, slippage_pct=0.0, sort_by="return",
                  pairs=((8, 21), (12, 26), (19, 39)), signal=9):
    combos = [{"fast": f, "slow": s, "signal": signal} for f, s in pairs]
    return _split_half(dated_closes, combos, macd_strategy, fee_pct, slippage_pct,
                       sort_by=sort_by)


def optimize_bollinger(dated_closes, fee_pct=0.1, slippage_pct=0.0, sort_by="return",
                       periods=(15, 20, 30), mults=(1.5, 2.0, 2.5)):
    combos = [{"period": p, "mult": m} for p in periods for m in mults]
    return _split_half(dated_closes, combos, bollinger_breakout, fee_pct,
                       slippage_pct, sort_by=sort_by)
