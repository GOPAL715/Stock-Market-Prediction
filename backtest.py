"""SMA-crossover backtest simulator on daily closes.

Signals are computed at each close (fast SMA vs slow SMA) and executed at
the *next* close, so there is no look-ahead. Fractional shares, fee as a
percentage of traded value. Buy-and-hold from the first computable signal
bar is reported for comparison.
"""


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


def sma_crossover(dated_closes, fast=20, slow=50, fee_pct=0.1, initial=100.0,
                  max_points=500):
    dates = [d for d, _ in dated_closes]
    closes = [float(c) for _, c in dated_closes]
    fast_sma = _sma(closes, fast)
    slow_sma = _sma(closes, slow)
    start = slow - 1
    if len(closes) <= start + 1:
        raise ValueError("Insufficient history for these SMA periods")

    cash, shares, position = initial, 0.0, False
    pending = None
    trades, equity = [], []
    bh_base = closes[start]
    for i in range(start, len(closes)):
        price = closes[i]
        if pending == "buy" and not position:
            shares = cash * (1 - fee_pct / 100) / price
            cash = 0.0
            position = True
            trades.append({"date": dates[i], "action": "buy", "price": round(price, 2)})
        elif pending == "sell" and position:
            cash = shares * price * (1 - fee_pct / 100)
            shares = 0.0
            position = False
            trades.append({"date": dates[i], "action": "sell", "price": round(price, 2)})
        pending = None
        if fast_sma[i] > slow_sma[i] and not position:
            pending = "buy"
        elif fast_sma[i] < slow_sma[i] and position:
            pending = "sell"
        equity.append({
            "date": dates[i],
            "value": round(cash + shares * price, 2),
            "buyhold": round(initial * price / bh_base, 2),
        })

    peak, max_dd = equity[0]["value"], 0.0
    for point in equity:
        peak = max(peak, point["value"])
        if peak > 0:
            max_dd = min(max_dd, (point["value"] / peak - 1) * 100)
    if len(equity) > max_points:
        step = (len(equity) + max_points - 1) // max_points
        equity = equity[::step] + ([equity[-1]] if (len(equity) - 1) % step else [])
    final = equity[-1]["value"]
    return {
        "fast": fast, "slow": slow, "fee_pct": fee_pct, "initial": initial,
        "start_date": dates[start], "end_date": dates[-1],
        "final_value": final,
        "total_return_pct": round((final / initial - 1) * 100, 2),
        "buyhold_return_pct": round((closes[-1] / bh_base - 1) * 100, 2),
        "max_drawdown_pct": round(max_dd, 2),
        "n_trades": len(trades),
        "trades": trades,
        "equity": equity,
    }


def optimize_sma(dated_closes, fee_pct=0.1,
                 fasts=(5, 10, 20, 30), slows=(20, 50, 100, 200)):
    """Grid-search SMA pairs on the first half (train), then report the
    top-5 by train return with their second-half (test) and full-history
    returns. Split-half validation exposes overfit parameter choices."""
    mid = len(dated_closes) // 2
    train, test = dated_closes[:mid], dated_closes[mid:]
    results = []
    for fast in fasts:
        for slow in slows:
            if fast >= slow or len(train) <= slow + 1 or len(test) <= slow + 1:
                continue
            tr = sma_crossover(train, fast=fast, slow=slow, fee_pct=fee_pct, max_points=10)
            te = sma_crossover(test, fast=fast, slow=slow, fee_pct=fee_pct, max_points=10)
            full = sma_crossover(dated_closes, fast=fast, slow=slow,
                                 fee_pct=fee_pct, max_points=2)
            results.append({
                "fast": fast, "slow": slow,
                "train_return_pct": tr["total_return_pct"],
                "test_return_pct": te["total_return_pct"],
                "full_return_pct": full["total_return_pct"],
                "max_drawdown_pct": full["max_drawdown_pct"],
            })
    results.sort(key=lambda r: r["train_return_pct"], reverse=True)
    return {
        "evaluated": len(results),
        "best_train": results[0] if results else None,
        "top": results[:5],
        "warning": "Only parameters that also held up on the second half "
                   "(test) deserve trust; train-only winners are overfit.",
    }
