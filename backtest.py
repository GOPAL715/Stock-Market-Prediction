"""SMA-crossover backtest simulator on daily closes.

Signals are computed at each close (fast SMA vs slow SMA) and executed at
the *next* close, so there is no look-ahead. Fractional shares, fee as a
percentage of traded value. Buy-and-hold from the first computable signal
bar is reported for comparison.
"""

import math
import re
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


def _finalize(equity, closed_pnls, exposed_bars, trades, dates, closes,
              bh_base, start, fee_pct, slippage_pct, initial, max_points):
    """Shared stats/return-shape for the close-based and OHLC simulators."""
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
    mc_p5 = mc_p50 = mc_p95 = None
    if len(closed_pnls) >= 5:
        import random as _random

        _rng = _random.Random(42)
        _mults = [1 + p / 100 for p in closed_pnls]
        _finals = []
        for _ in range(1000):
            _v = initial
            for _i in range(len(_mults)):
                _v *= _mults[_rng.randrange(len(_mults))]
            _finals.append(_v)
        _finals.sort()
        mc_p5 = round(_finals[50], 2)
        mc_p50 = round(_finals[500], 2)
        mc_p95 = round(_finals[950], 2)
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
        "mc_final_p5": mc_p5, "mc_final_p50": mc_p50, "mc_final_p95": mc_p95,
        "cagr_pct": (round(((final / initial) ** (252 / (len(dates) - start)) - 1) * 100, 2)
                     if len(dates) - start >= 252 and final > 0 else None),
        "n_trades": len(trades),
        "trades": trades,
        "equity": equity,
    }


def _simulate(dated_closes, signal_at, start, fee_pct=0.1, initial=100.0,
              max_points=500, insufficient="Insufficient history",
              slippage_pct=0.0, allow_short=False, pyramiding=False):
    """Run a strategy: signal_at(i, position) is evaluated at each close
    from `start` and executed at the NEXT close (no look-ahead).
    Long-only by default. allow_short lets sell signals open a short
    (covered by the next buy); pyramiding lets repeated buy signals add
    half-cash tranches to a long. Returns the shared result shape
    (callers add strategy parameters)."""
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
        if pending == "buy":
            exec_price = price * (1 + slippage_pct / 100)
            if shares < 0:  # cover short in full
                cost = (-shares) * exec_price / max(1e-9, 1 - fee_pct / 100)
                cash = entry_cost - cost
                trades.append({"date": dates[i], "action": "buy",
                               "price": round(exec_price, 2)})
                if entry_cost > 0:
                    closed_pnls.append((cash / entry_cost - 1) * 100)
                shares, entry_cost = 0.0, 0.0
            elif shares == 0 or pyramiding:
                invest = cash * 0.5 if pyramiding else cash
                if invest > 0:
                    shares += invest * (1 - fee_pct / 100) / exec_price
                    entry_cost += invest
                    cash -= invest
                    trades.append({"date": dates[i], "action": "buy",
                                   "price": round(exec_price, 2)})
        elif pending == "sell":
            exec_price = price * (1 - slippage_pct / 100)
            if shares > 0:
                cash += shares * exec_price * (1 - fee_pct / 100)
                shares = 0.0
                trades.append({"date": dates[i], "action": "sell",
                               "price": round(exec_price, 2)})
                if entry_cost > 0:
                    closed_pnls.append((cash / entry_cost - 1) * 100)
                    entry_cost = 0.0
            elif shares == 0 and allow_short:
                qty = cash * (1 - fee_pct / 100) / exec_price
                if qty > 0:
                    shares = -qty
                    entry_cost = cash
                    cash = 0.0
                    trades.append({"date": dates[i], "action": "sell",
                                   "price": round(exec_price, 2)})
        position = shares > 0
        pending = None
        want = signal_at(i, position)
        if want == "buy" and (shares <= 0 or pyramiding):
            pending = "buy"
        elif want == "sell" and (shares > 0 or (shares == 0 and allow_short)):
            pending = "sell"
        if shares != 0:
            exposed_bars += 1
        equity.append({
            "date": dates[i],
            "value": round(cash + shares * price + (entry_cost if shares < 0 else 0.0), 2),
            "buyhold": round(initial * price / bh_base, 2),
        })
    return _finalize(equity, closed_pnls, exposed_bars, trades, dates,
                     closes, bh_base, start, fee_pct, slippage_pct,
                     initial, max_points)


def _simulate_ohlc(dated_ohlc, signal_at, start=1, fee_pct=0.1, initial=100.0,
                   max_points=500, insufficient="Insufficient history",
                   slippage_pct=0.0, allow_short=False, pyramiding=False,
                   stop_loss_pct=0.0, take_profit_pct=0.0, trailing_pct=0.0,
                   limit_entry_pct=0.0, commission_per_share=0.0,
                   margin_pct=100.0, borrow_rate_annual_pct=0.0):
    """OHLC-precision variant: signals at close i execute at the OPEN of
    bar i+1. Optional stop-loss / take-profit / trailing-stop exits are
    checked intrabar against high/low; if SL and TP both trigger on the
    same bar the stop wins (conservative). Gap-through fills use the open.
    limit_entry_pct>0 turns entries into next-bar-only limit orders at
    signal_close*(1-/+pct) (buy fills at min(open, limit) if the bar's low
    reaches it; unfilled orders expire). commission_per_share adds a
    flat per-share fee on every fill (on top of fee_pct).
    dated_ohlc: [(date, open, high, low, close), ...]. Same result shape
    as _simulate, plus per-trade "reason" on protective exits."""
    for name, v in (("stop_loss_pct", stop_loss_pct),
                    ("take_profit_pct", take_profit_pct),
                    ("trailing_pct", trailing_pct),
                    ("limit_entry_pct", limit_entry_pct)):
        if v < 0 or v >= 100:
            raise ValueError(f"{name} must be in [0, 100)")
    if slippage_pct < 0:
        raise ValueError("slippage_pct must be >= 0")
    if commission_per_share < 0:
        raise ValueError("commission_per_share must be >= 0")
    if not 0 < margin_pct <= 100:
        raise ValueError("margin_pct must be in (0, 100]")
    if borrow_rate_annual_pct < 0:
        raise ValueError("borrow_rate_annual_pct must be >= 0")
    dates = [r[0] for r in dated_ohlc]
    opens = [float(r[1]) for r in dated_ohlc]
    highs = [float(r[2]) for r in dated_ohlc]
    lows = [float(r[3]) for r in dated_ohlc]
    closes = [float(r[4]) for r in dated_ohlc]
    if len(closes) <= start + 1:
        raise ValueError(insufficient)

    cash, shares = initial, 0.0
    pending = None
    pending_limit = None
    trades, equity, closed_pnls = [], [], []
    exposed_bars = 0
    entry_cost = 0.0
    peak = None  # highest high (long) / lowest low (short) since entry
    bh_base = closes[start]
    peak_margin_used = 0.0
    margin_blocked = 0
    oco_cancellations = 0
    borrow_cost_total = 0.0

    def _close_long(fill, reason):
        nonlocal cash, shares, entry_cost, peak, oco_cancellations
        adj = fill * (1 - slippage_pct / 100)
        cash += shares * adj * (1 - fee_pct / 100) - shares * commission_per_share
        trades.append({"date": dates[i], "action": "sell",
                       "price": round(adj, 2), "reason": reason})
        if reason in ("stop_loss", "trailing_stop", "take_profit") and (
                (stop_loss_pct > 0 or trailing_pct > 0) and take_profit_pct > 0):
            oco_cancellations += 1
        if entry_cost > 0:
            closed_pnls.append((cash / entry_cost - 1) * 100)
        shares, entry_cost, peak = 0.0, 0.0, None

    def _cover_short(fill, reason):
        nonlocal cash, shares, entry_cost, peak, oco_cancellations
        adj = fill * (1 + slippage_pct / 100)
        cost = ((-shares) * adj / max(1e-9, 1 - fee_pct / 100)
                + (-shares) * commission_per_share)
        cash = entry_cost - cost
        trades.append({"date": dates[i], "action": "buy",
                       "price": round(adj, 2), "reason": reason})
        if reason in ("stop_loss", "trailing_stop", "take_profit") and (
                (stop_loss_pct > 0 or trailing_pct > 0) and take_profit_pct > 0):
            oco_cancellations += 1
        if entry_cost > 0:
            closed_pnls.append((cash / entry_cost - 1) * 100)
        shares, entry_cost, peak = 0.0, 0.0, None

    for i in range(start, len(closes)):
        o, h, l, c = opens[i], highs[i], lows[i], closes[i]
        if pending == "buy":
            if shares < 0:
                _cover_short(o, "signal")
            elif shares == 0 or pyramiding:
                fill = o
                if pending_limit is not None:
                    fill = min(o, pending_limit) if l <= pending_limit else None
                if fill is not None:
                    exec_price = fill * (1 + slippage_pct / 100)
                    invest = cash * 0.5 if pyramiding else cash
                    req_margin = invest * (margin_pct / 100.0)
                    free_margin = max(0.0, cash)
                    if invest > 0 and req_margin <= free_margin + 1e-9:
                        shares += (invest * (1 - fee_pct / 100)
                                   / (exec_price + commission_per_share))
                        entry_cost += invest
                        cash -= invest
                        trades.append({"date": dates[i], "action": "buy",
                                       "price": round(exec_price, 2),
                                       "reason": "signal"})
                        if peak is None:
                            peak = exec_price
                    elif invest <= 0 or req_margin > free_margin + 1e-9:
                        margin_blocked += 1
        elif pending == "sell":
            if shares > 0:
                _close_long(o, "signal")
            elif shares == 0 and allow_short:
                fill = o
                if pending_limit is not None:
                    fill = max(o, pending_limit) if h >= pending_limit else None
                if fill is not None:
                    exec_price = fill * (1 - slippage_pct / 100)
                    qty = (cash * (1 - fee_pct / 100)
                           / (exec_price + commission_per_share))
                    if qty > 0:
                        shares = -qty
                        entry_cost = cash
                        cash = 0.0
                        peak = exec_price
                        trades.append({"date": dates[i], "action": "sell",
                                       "price": round(exec_price, 2),
                                       "reason": "signal"})
        pending = None
        pending_limit = None
        # Intrabar protective exits (SL before TP when both hit).
        if shares > 0 and entry_cost > 0:
            avg = entry_cost / shares
            if stop_loss_pct and l <= avg * (1 - stop_loss_pct / 100):
                lvl = avg * (1 - stop_loss_pct / 100)
                _close_long(o if o < lvl else lvl, "stop_loss")
            elif trailing_pct and peak is not None and l <= peak * (1 - trailing_pct / 100):
                lvl = peak * (1 - trailing_pct / 100)
                _close_long(o if o < lvl else lvl, "trailing_stop")
            elif take_profit_pct and h >= avg * (1 + take_profit_pct / 100):
                lvl = avg * (1 + take_profit_pct / 100)
                _close_long(o if o > lvl else lvl, "take_profit")
        elif shares < 0 and entry_cost > 0:
            avg = entry_cost / (-shares)
            if stop_loss_pct and h >= avg * (1 + stop_loss_pct / 100):
                lvl = avg * (1 + stop_loss_pct / 100)
                _cover_short(o if o > lvl else lvl, "stop_loss")
            elif trailing_pct and peak is not None and h >= peak * (1 + trailing_pct / 100):
                lvl = peak * (1 + trailing_pct / 100)
                _cover_short(o if o > lvl else lvl, "trailing_stop")
            elif take_profit_pct and l <= avg * (1 - take_profit_pct / 100):
                lvl = avg * (1 - take_profit_pct / 100)
                _cover_short(o if o < lvl else lvl, "take_profit")
        if shares > 0:
            peak = h if peak is None else max(peak, h)
        elif shares < 0:
            peak = l if peak is None else min(peak, l)
        want = signal_at(i, shares > 0)
        if want == "buy" and (shares <= 0 or pyramiding):
            pending = "buy"
            if limit_entry_pct and shares >= 0:  # entry (not a cover)
                pending_limit = c * (1 - limit_entry_pct / 100)
        elif want == "sell" and (shares > 0 or (shares == 0 and allow_short)):
            pending = "sell"
            if limit_entry_pct and shares == 0 and allow_short:
                pending_limit = c * (1 + limit_entry_pct / 100)
        if shares != 0:
            exposed_bars += 1
        if shares < 0 and borrow_rate_annual_pct > 0:
            b_cost = (-shares) * c * (borrow_rate_annual_pct / 100.0 / 252.0)
            borrow_cost_total += b_cost
            cash -= b_cost
        cur_margin = abs(shares) * c * (margin_pct / 100.0)
        if cur_margin > peak_margin_used:
            peak_margin_used = cur_margin
        equity.append({
            "date": dates[i],
            "value": round(cash + shares * c + (entry_cost if shares < 0 else 0.0), 2),
            "buyhold": round(initial * c / bh_base, 2),
        })
    res = _finalize(equity, closed_pnls, exposed_bars, trades, dates,
                    closes, bh_base, start, fee_pct, slippage_pct,
                    initial, max_points)
    res.update({
        "margin_used": round(peak_margin_used, 2),
        "margin_blocked": margin_blocked,
        "oco_cancellations": oco_cancellations,
        "borrow_cost": round(borrow_cost_total, 2),
    })
    return res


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


def eval_strategy_expr(expr, fields, params=None):
    """Evaluate a strategy expression over per-bar field arrays.

    Grammar: OR < AND < NOT < comparison < additive < multiplicative <
    unary < atom. Fields: close/open/high/low/volume (lists). Functions:
    sma(x,n), ema(x,n), rsi(x,n), highest(x,n), lowest(x,n), abs(x),
    crossover(a,b), crossunder(a,b). Returns a list (or scalar)."""
    import re as _re

    text = (expr or "").strip()
    if not text or len(text) > 500:
        raise ValueError("expression must be 1..500 chars")
    if params:
        if not isinstance(params, dict):
            raise ValueError("params must be a dict")
        merged = dict(fields)
        for k, v in params.items():
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                raise ValueError(f"param '{k}' must be numeric")
            merged[str(k).lower()] = float(v)
        fields = merged
    n = len(next((v for v in fields.values() if isinstance(v, list)), [])) if fields else 0
    toks = []
    pos = 0
    while pos < len(text):
        m = _re.match(r"\s*(<=|>=|==|!=|<|>|\(|\)|,|\+|-|\*|/|-?\d+(?:\.\d+)?|[A-Za-z_][A-Za-z0-9_]*)", text[pos:])
        if not m:
            raise ValueError(f"unexpected character at {pos}")
        tok = m.group(1)
        pos += m.end()
        if tok in ("<=", ">=", "==", "!=", "<", ">", "(", ")", ",", "+", "-", "*", "/"):
            toks.append(tok)
        elif _re.fullmatch(r"-?\d+(?:\.\d+)?", tok):
            toks.append(("num", float(tok)))
        else:
            up = tok.upper()
            toks.append(up if up in ("AND", "OR", "NOT") else ("id", tok.lower()))
    # A '-' directly before a number was tokenized as part of the number when
    # it follows an operator/open-paren/comma/start; a '-' after a value is
    # binary minus. The regex above is greedy, so "a-1" tokenizes a, -1 ->
    # normalize: if a num token is negative and previous token is a value
    # (id/num/)'), treat as binary minus of its absolute value.
    norm = []
    for tk in toks:
        if (isinstance(tk, tuple) and tk[0] == "num" and tk[1] < 0 and norm
                and (norm[-1] == ")" or isinstance(norm[-1], tuple))):
            norm.append("-")
            norm.append(("num", -tk[1]))
        else:
            norm.append(tk)
    toks = norm
    state = {"i": 0}

    def peek():
        return toks[state["i"]] if state["i"] < len(toks) else None

    def eat(kind=None):
        tk = peek()
        if tk is None:
            raise ValueError("unexpected end of expression")
        if kind is not None and tk != kind:
            raise ValueError(f"expected {kind}, got {tk}")
        state["i"] += 1
        return tk

    def as_arr(v):
        return list(v) if isinstance(v, list) else [v] * n

    def binop(a, b, f):
        A, B = as_arr(a), as_arr(b)
        out = []
        for x, y in zip(A, B):
            if x is None or y is None:
                out.append(None)
                continue
            try:
                r = f(x, y)
            except Exception:
                r = None
            out.append(r if r is None or isinstance(r, bool) or (isinstance(r, (int, float)) and math.isfinite(r)) else None)
        return out

    def _truth(v):
        if v is None:
            return False
        if isinstance(v, bool):
            return v
        if isinstance(v, (int, float)):
            return v != 0
        return bool(v)

    def _sma_arr(vals, period):
        out = [None] * len(vals)
        for i in range(period - 1, len(vals)):
            window = vals[i - period + 1:i + 1]
            if any(v is None for v in window):
                continue
            out[i] = sum(window) / period
        return out

    def _ema_arr(vals, period):
        kk = 2 / (period + 1)
        out = [None] * len(vals)
        seed, cnt, total = None, 0, 0.0
        for i, v in enumerate(vals):
            if v is None:
                continue
            if seed is None:
                total += v
                cnt += 1
                if cnt == period:
                    seed = total / period
                    out[i] = seed
            else:
                seed = v * kk + seed * (1 - kk)
                out[i] = seed
        return out

    def _rsi_arr(vals, period):
        out = [None] * len(vals)
        g = l = 0.0
        cnt = 0
        seeded = False
        prev = None
        for i, v in enumerate(vals):
            if v is None or prev is None:
                prev = v
                continue
            d = v - prev
            prev = v
            if not seeded:
                g += max(d, 0.0)
                l += max(-d, 0.0)
                cnt += 1
                if cnt == period:
                    g /= period
                    l /= period
                    seeded = True
                    out[i] = 100.0 if l == 0 else 100 - 100 / (1 + g / l)
            else:
                g = (g * (period - 1) + max(d, 0.0)) / period
                l = (l * (period - 1) + max(-d, 0.0)) / period
                out[i] = 100.0 if l == 0 else 100 - 100 / (1 + g / l)
        return out

    def _roll(vals, period, fn):
        out = [None] * len(vals)
        for i in range(period - 1, len(vals)):
            window = vals[i - period + 1:i + 1]
            if any(v is None for v in window):
                continue
            out[i] = fn(window)
        return out

    def _roc_arr(vals, period):
        out = [None] * len(vals)
        for i in range(period, len(vals)):
            if vals[i] is None or vals[i - period] is None or vals[i - period] == 0:
                continue
            out[i] = (vals[i] / vals[i - period] - 1) * 100
        return out

    def _stdev_arr(vals, period):
        out = [None] * len(vals)
        for i in range(period - 1, len(vals)):
            window = vals[i - period + 1:i + 1]
            if any(v is None for v in window):
                continue
            out[i] = _pstdev(window)
        return out

    def _delay_arr(vals, period):
        if period >= len(vals):
            return [None] * len(vals)
        return [None] * period + list(vals[:len(vals) - period])

    def _stoch_arr(k_period):
        highs, lows, closes_ = fields.get("high"), fields.get("low"), fields.get("close")
        if highs is None or lows is None or closes_ is None:
            raise ValueError("stoch needs high/low/close fields")
        out = [None] * n
        for i in range(k_period - 1, n):
            window_h = highs[i - k_period + 1:i + 1]
            window_l = lows[i - k_period + 1:i + 1]
            if closes_[i] is None or any(v is None for v in window_h + window_l):
                continue
            hh, ll = max(window_h), min(window_l)
            out[i] = 50.0 if hh == ll else (closes_[i] - ll) / (hh - ll) * 100
        return out

    def _atr_arr(period):
        highs, lows, closes_ = fields.get("high"), fields.get("low"), fields.get("close")
        if highs is None or lows is None or closes_ is None:
            raise ValueError("atr needs high/low/close fields")
        trs = []
        for i in range(n):
            if highs[i] is None or lows[i] is None:
                trs.append(None)
            elif i == 0 or closes_[i - 1] is None:
                trs.append(highs[i] - lows[i])
            else:
                trs.append(max(highs[i] - lows[i],
                               abs(highs[i] - closes_[i - 1]),
                               abs(lows[i] - closes_[i - 1])))
        return _ema_arr(trs, period)

    def parse_expr():
        return parse_or()

    def parse_or():
        node = parse_and()
        while peek() == "OR":
            eat("OR")
            rhs = parse_and()
            node = binop(node, rhs, lambda a, b: _truth(a) or _truth(b))
        return node

    def parse_and():
        node = parse_not()
        while peek() == "AND":
            eat("AND")
            rhs = parse_not()
            node = binop(node, rhs, lambda a, b: _truth(a) and _truth(b))
        return node

    def parse_not():
        if peek() == "NOT":
            eat("NOT")
            return binop(parse_not(), False, lambda a, b: not _truth(a))
        return parse_cmp()

    def parse_cmp():
        left = parse_add()
        if peek() in ("<", "<=", ">", ">=", "==", "!="):
            op = eat()
            right = parse_add()
            f = {"<": lambda a, b: a < b, "<=": lambda a, b: a <= b,
                 ">": lambda a, b: a > b, ">=": lambda a, b: a >= b,
                 "==": lambda a, b: a == b, "!=": lambda a, b: a != b}[op]
            return binop(left, right, f)
        return left

    def parse_add():
        node = parse_mul()
        while peek() in ("+", "-"):
            op = eat()
            rhs = parse_mul()
            node = binop(node, rhs, (lambda a, b: a + b) if op == "+" else (lambda a, b: a - b))
        return node

    def parse_mul():
        node = parse_factor()
        while peek() in ("*", "/"):
            op = eat()
            rhs = parse_factor()
            node = binop(node, rhs, (lambda a, b: a * b) if op == "*" else (lambda a, b: a / b if b != 0 else None))
        return node

    def parse_factor():
        tk = peek()
        if tk is None:
            raise ValueError("unexpected end of expression")
        if tk == "-":
            eat("-")
            return binop(parse_factor(), -1, lambda a, b: a * b)
        if tk == "(":
            eat("(")
            v = parse_expr()
            eat(")")
            return v
        if isinstance(tk, tuple) and tk[0] == "num":
            eat()
            return tk[1]
        if isinstance(tk, tuple) and tk[0] == "id":
            eat()
            name = tk[1]
            if peek() == "(":
                eat("(")
                args = []
                if peek() != ")":
                    args.append(parse_expr())
                    while peek() == ",":
                        eat(",")
                        args.append(parse_expr())
                eat(")")
                return _apply_fn(name, args)
            if name not in fields:
                raise ValueError(f"unknown field: {name}")
            return fields[name]
        raise ValueError(f"unexpected token: {tk}")

    def _apply_fn(name, args):
        if name in ("crossover", "crossunder"):
            if len(args) != 2:
                raise ValueError(f"{name} needs 2 arguments")
            A, B = as_arr(args[0]), as_arr(args[1])
            out = []
            for i in range(n):
                if A[i] is None or B[i] is None:
                    out.append(None)
                elif i == 0 or A[i - 1] is None or B[i - 1] is None:
                    # First valid pair: a cross that happened during warmup
                    # (e.g. slow SMA's first bars) counts at this bar.
                    out.append(A[i] > B[i] if name == "crossover" else A[i] < B[i])
                elif name == "crossover":
                    out.append(A[i] > B[i] and A[i - 1] <= B[i - 1])
                else:
                    out.append(A[i] < B[i] and A[i - 1] >= B[i - 1])
            return out
        if name == "vwap":
            highs, lows = fields.get("high"), fields.get("low")
            closes_, vols = fields.get("close"), fields.get("volume")
            if highs is None or lows is None or closes_ is None or vols is None:
                raise ValueError("vwap needs high/low/close/volume fields")
            out, cpv, cv = [], 0.0, 0.0
            for i in range(n):
                if highs[i] is None or lows[i] is None or closes_[i] is None or vols[i] is None:
                    out.append(None)
                    continue
                tp = (highs[i] + lows[i] + closes_[i]) / 3
                cpv += tp * vols[i]
                cv += vols[i]
                out.append(cpv / cv if cv > 0 else None)
            return out
        if name == "stoch":
            k_period = 14
            if args and isinstance(args[0], (int, float)) and not isinstance(args[0], bool):
                if not float(args[0]).is_integer() or not 1 <= args[0] <= 500:
                    raise ValueError("stoch period must be an integer 1..500")
                k_period = int(args[0])
            elif args and isinstance(args[0], list):
                raise ValueError("stoch takes periods, not a series (uses high/low/close fields)")
            return _stoch_arr(k_period)
        if name in ("sma", "ema", "rsi", "atr") and (
                not args or (isinstance(args[0], (int, float)) and not isinstance(args[0], bool))):
            defaults = {"sma": 20, "ema": 20, "rsi": 14, "atr": 14}
            if len(args) > 1:
                raise ValueError(f"{name} shorthand takes at most 1 period argument")
            period = defaults[name] if not args else args[0]
            if not float(period).is_integer() or not 1 <= period <= 500:
                raise ValueError(f"{name} period must be an integer 1..500")
            period = int(period)
            if name == "atr":
                return _atr_arr(period)
            arr = fields.get("close")
            if arr is None:
                raise ValueError(f"{name} needs a series or close field")
            if name == "sma":
                return _sma_arr(arr, period)
            if name == "ema":
                return _ema_arr(arr, period)
            return _rsi_arr(arr, period)
        if not args or not isinstance(args[0], list):
            raise ValueError(f"{name} needs a series argument")
        arr = args[0]
        if name == "abs":
            return [None if v is None else abs(v) for v in arr]
        if len(args) < 2 or not isinstance(args[1], (int, float)) or isinstance(args[1], bool):
            raise ValueError(f"{name} needs a numeric period")
        period = args[1]
        if not float(period).is_integer() or not 1 <= period <= 500:
            raise ValueError(f"{name} period must be an integer 1..500")
        period = int(period)
        if name == "sma":
            return _sma_arr(arr, period)
        if name == "ema":
            return _ema_arr(arr, period)
        if name == "rsi":
            return _rsi_arr(arr, period)
        if name == "highest":
            return _roll(arr, period, max)
        if name == "lowest":
            return _roll(arr, period, min)
        if name == "roc":
            return _roc_arr(arr, period)
        if name == "stdev":
            return _stdev_arr(arr, period)
        if name == "delay":
            return _delay_arr(arr, period)
        if name == "macd":
            if len(args) < 3 or not isinstance(args[2], (int, float)) or isinstance(args[2], bool):
                raise ValueError("macd needs fast and slow periods")
            if not float(args[2]).is_integer() or not 1 <= args[2] <= 500:
                raise ValueError("macd slow period must be an integer 1..500")
            fast_e, slow_e = _ema_arr(arr, period), _ema_arr(arr, int(args[2]))
            return [None if a is None or b is None else a - b
                    for a, b in zip(fast_e, slow_e)]
        if name == "atr":
            return _atr_arr(period)
        raise ValueError(f"unknown function: {name}")

    result = parse_expr()
    if state["i"] != len(toks):
        raise ValueError("trailing characters in expression")
    return result


_ASSIGN_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*=(?![=<>])\s*(.+)$")


def eval_strategy_script(script, fields, params=None):
    """Multi-statement strategy script (Pine-lite): lines separated by
    newlines or ';' — `name = expr` assignments into a variable env,
    plus `entry: expr` and optional `exit: expr` lines. Returns
    (entry, exit_or_None, env) with series/scalar values.
    Example:
        fast = sma(close, 5)
        slow = sma(close, 20)
        entry: crossover(fast, slow)
        exit: crossunder(fast, slow)"""
    env = dict(fields)
    entry = exit_ = None
    for raw in re.split(r"[;\n]", script or ""):
        line = raw.strip()
        if not line:
            continue
        low = line.lower()
        if low.startswith("entry:"):
            entry = eval_strategy_expr(line[6:].strip(), env, params=params)
        elif low.startswith("exit:"):
            exit_ = eval_strategy_expr(line[5:].strip(), env, params=params)
        else:
            m = _ASSIGN_RE.match(line)
            if not m:
                raise ValueError(f"Unsupported script line: {line[:40]}")
            env[m.group(1).lower()] = eval_strategy_expr(m.group(2).strip(), env, params=params)
    if entry is None:
        raise ValueError("script needs an 'entry:' line")
    return entry, exit_, env


def _to_bool_series(value, n):
    arr = list(value) if isinstance(value, list) else [value] * n
    out = []
    for v in arr:
        if v is None:
            out.append(False)
        elif isinstance(v, bool):
            out.append(v)
        elif isinstance(v, (int, float)):
            out.append(v != 0)
        else:
            out.append(bool(v))
    return out


def _entry_exit_series(entry_expr, exit_expr, fields, n, params=None):
    """(entry, exit) bool series from a single expression pair, or from a
    multi-statement script when entry_expr contains 'entry:' lines."""
    if "entry:" in (entry_expr or "").lower():
        entry_raw, exit_raw, env = eval_strategy_script(entry_expr, fields, params=params)
        entry = _to_bool_series(entry_raw, n)
        if exit_raw is not None:
            exit_ = _to_bool_series(exit_raw, n)
        elif (exit_expr or "").strip():
            exit_ = _to_bool_series(eval_strategy_expr(exit_expr, env, params=params), n)
        else:
            exit_ = [not e for e in entry]
        return entry, exit_
    entry = _to_bool_series(eval_strategy_expr(entry_expr, fields, params=params), n)
    if (exit_expr or "").strip():
        exit_ = _to_bool_series(eval_strategy_expr(exit_expr, fields, params=params), n)
    else:
        exit_ = [not e for e in entry]
    return entry, exit_


def _custom_signal(entry, exit_, allow_short=False, pyramiding=False):
    def signal_at(i, position):
        if position and pyramiding and entry[i] and not exit_[i]:
            return "buy"  # add a tranche to the long
        if position:
            return "sell" if exit_[i] else None
        if entry[i]:
            return "buy"  # open long, or cover a short
        if allow_short and exit_[i]:
            return "sell"  # open a short from flat
        return None
    return signal_at


def custom_strategy(dated_closes, entry_expr, exit_expr="", fee_pct=0.1,
                    initial=100.0, max_points=500, slippage_pct=0.0,
                    allow_short=False, pyramiding=False, params=None):
    """Buy when entry_expr is true, sell when exit_expr is true (default:
    entry false), evaluated at close and executed next close. Expressions
    use fields close/open/high/low/volume (=close, no OHLCV in dated
    tuples) and sma/ema/rsi/highest/lowest/abs/crossover/crossunder."""
    if not (entry_expr or "").strip():
        raise ValueError("entry expression is required")
    closes = [float(c) for _, c in dated_closes]
    fields = {"close": closes, "open": list(closes), "high": list(closes),
              "low": list(closes), "volume": [0.0] * len(closes)}
    entry, exit_ = _entry_exit_series(entry_expr, exit_expr, fields, len(closes), params=params)

    signal_at = _custom_signal(entry, exit_, allow_short, pyramiding)

    result = _simulate(dated_closes, signal_at, 1, fee_pct, initial,
                       max_points, "Insufficient history for custom strategy",
                       slippage_pct=slippage_pct, allow_short=allow_short,
                       pyramiding=pyramiding)
    return {"strategy": "custom", "entry": entry_expr, "exit": exit_expr or "",
            "allow_short": allow_short, "pyramiding": pyramiding, **result}


def custom_strategy_ohlc(dated_ohlc, entry_expr, exit_expr="", fee_pct=0.1,
                         initial=100.0, max_points=500, slippage_pct=0.0,
                         allow_short=False, pyramiding=False,
                         stop_loss_pct=0.0, take_profit_pct=0.0,
                         trailing_pct=0.0, limit_entry_pct=0.0,
                         commission_per_share=0.0, params=None,
                         margin_pct=100.0, borrow_rate_annual_pct=0.0):
    """Custom DSL strategy on real OHLC bars: signals at close execute at
    the next bar's open; optional intrabar SL/TP/trailing exits. Fields
    open/high/low/close/volume(=close in tuple input) are true fields."""
    if not (entry_expr or "").strip():
        raise ValueError("entry expression is required")
    fields = {
        "open": [float(r[1]) for r in dated_ohlc],
        "high": [float(r[2]) for r in dated_ohlc],
        "low": [float(r[3]) for r in dated_ohlc],
        "close": [float(r[4]) for r in dated_ohlc],
        "volume": [float(r[5]) if len(r) > 5 else 0.0 for r in dated_ohlc],
    }
    n = len(dated_ohlc)
    entry, exit_ = _entry_exit_series(entry_expr, exit_expr, fields, n, params=params)
    signal_at = _custom_signal(entry, exit_, allow_short, pyramiding)
    result = _simulate_ohlc(
        dated_ohlc, signal_at, 1, fee_pct, initial, max_points,
        "Insufficient history for custom strategy",
        slippage_pct=slippage_pct, allow_short=allow_short,
        pyramiding=pyramiding, stop_loss_pct=stop_loss_pct,
        take_profit_pct=take_profit_pct, trailing_pct=trailing_pct,
        limit_entry_pct=limit_entry_pct,
        commission_per_share=commission_per_share,
        margin_pct=margin_pct,
        borrow_rate_annual_pct=borrow_rate_annual_pct)
    return {"strategy": "custom", "entry": entry_expr, "exit": exit_expr or "",
            "execution": "next_open", "allow_short": allow_short,
            "pyramiding": pyramiding, "stop_loss_pct": stop_loss_pct,
            "take_profit_pct": take_profit_pct, "trailing_pct": trailing_pct,
            "limit_entry_pct": limit_entry_pct,
            "commission_per_share": commission_per_share,
            **result}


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


def _walk_forward(dated_closes, param_sets, runner, fee_pct=0.1,
                  slippage_pct=0.0, windows=5):
    """Expanding-window walk-forward: the series is cut into windows+1
    blocks; window w trains on blocks [0..w) and tests on block w.
    Reports (a) fixed-parameter rankings by mean out-of-sample return
    across windows and (b) the adaptive result: re-pick the best
    train performer each window and measure its test block — the honest
    estimate of what parameter re-optimization actually earns."""
    n = len(dated_closes)
    windows = max(2, min(int(windows or 5), 10))
    block = n // (windows + 1)
    if block < 30:
        raise ValueError("Insufficient history for walk-forward")
    spans = []
    for w in range(1, windows + 1):
        start = w * block
        end = (w + 1) * block if w < windows else n
        spans.append((1, start, start, end))  # (unused, train_end, test_start, test_end)
    per_param = []
    for params in param_sets:
        trains, tests = [], []
        ok = True
        for _, train_end, test_start, test_end in spans:
            try:
                tr = runner(dated_closes[:train_end], fee_pct=fee_pct,
                            max_points=10, slippage_pct=slippage_pct, **params)
                te = runner(dated_closes[test_start:test_end],
                            fee_pct=fee_pct, max_points=10,
                            slippage_pct=slippage_pct, **params)
            except ValueError:
                ok = False
                break
            trains.append(tr["total_return_pct"])
            tests.append({"return_pct": te["total_return_pct"],
                          "sharpe": te.get("sharpe_ratio")})
        if not ok or len(tests) < windows:
            continue
        rets = sorted(t["return_pct"] for t in tests)
        mid = len(rets) // 2
        median = rets[mid] if len(rets) % 2 else (rets[mid - 1] + rets[mid]) / 2
        per_param.append({
            **params,
            "mean_test_return_pct": round(sum(rets) / len(rets), 2),
            "median_test_return_pct": round(median, 2),
            "worst_test_return_pct": round(rets[0], 2),
            "positive_windows": sum(1 for r in rets if r > 0),
            "_trains": trains, "_tests": tests,
        })
    if not per_param:
        raise ValueError("Insufficient history for walk-forward")
    adaptive_windows = []
    for wi, (_, train_end, test_start, test_end) in enumerate(spans):
        best = max(per_param, key=lambda p: p["_trains"][wi])
        adaptive_windows.append({
            "window": wi + 1,
            "train_end_date": dated_closes[train_end - 1][0],
            "test_start_date": dated_closes[test_start][0],
            "test_end_date": dated_closes[test_end - 1][0],
            "chosen": {k: v for k, v in best.items() if not k.startswith("_")},
            "train_return_pct": best["_trains"][wi],
            "test_return_pct": best["_tests"][wi]["return_pct"],
            "test_sharpe": best["_tests"][wi]["sharpe"],
        })
    arets = sorted(w["test_return_pct"] for w in adaptive_windows)
    amid = len(arets) // 2
    amedian = arets[amid] if len(arets) % 2 else (arets[amid - 1] + arets[amid]) / 2
    fixed_top = []
    for p in sorted(per_param, key=lambda r: r["mean_test_return_pct"],
                    reverse=True)[:5]:
        fixed_top.append({k: v for k, v in p.items() if not k.startswith("_")})
    return {
        "evaluated": len(per_param),
        "windows_evaluated": windows,
        "adaptive_windows": adaptive_windows,
        "adaptive_summary": {
            "mean_test_return_pct": round(sum(arets) / len(arets), 2),
            "median_test_return_pct": round(amedian, 2),
            "worst_test_return_pct": round(arets[0], 2),
            "positive_windows": sum(1 for r in arets if r > 0),
        },
        "fixed_top": fixed_top,
        "warning": "Adaptive (re-picked each window) is the honest number; "
                   "a fixed parameter set that only wins in one window is fragile.",
    }


def walk_forward_sma(dated_closes, fee_pct=0.1, slippage_pct=0.0, windows=5,
                     fasts=(5, 10, 20, 30), slows=(20, 50, 100, 200)):
    combos = [{"fast": f, "slow": s} for f in fasts for s in slows if f < s]
    return _walk_forward(dated_closes, combos, sma_crossover, fee_pct,
                         slippage_pct, windows=windows)


def walk_forward_rsi(dated_closes, fee_pct=0.1, slippage_pct=0.0, windows=5,
                     periods=(7, 14, 21), oversolds=(25, 30), overbought=70.0):
    combos = [{"period": p, "oversold": o, "overbought": overbought}
              for p in periods for o in oversolds]
    return _walk_forward(dated_closes, combos, rsi_mean_reversion, fee_pct,
                         slippage_pct, windows=windows)


def walk_forward_macd(dated_closes, fee_pct=0.1, slippage_pct=0.0, windows=5,
                      pairs=((8, 21), (12, 26), (19, 39)), signal=9):
    combos = [{"fast": f, "slow": s, "signal": signal} for f, s in pairs]
    return _walk_forward(dated_closes, combos, macd_strategy, fee_pct,
                         slippage_pct, windows=windows)


def walk_forward_bollinger(dated_closes, fee_pct=0.1, slippage_pct=0.0,
                           windows=5, periods=(15, 20, 30), mults=(1.5, 2.0, 2.5)):
    combos = [{"period": p, "mult": m} for p in periods for m in mults]
    return _walk_forward(dated_closes, combos, bollinger_breakout, fee_pct,
                         slippage_pct, windows=windows)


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


def walk_forward_custom(dated_closes, entry_expr, exit_expr="", param_grid=None,
                        fee_pct=0.1, slippage_pct=0.0, sort_by="return",
                        allow_short=False, pyramiding=False):
    """Sweep parameterised custom strategies with split-half OOS-only ranking.

    Fits/evaluates each param set on the first half (train) for contrast only,
    scores independently on the second half (OOS), and ranks strictly by OOS.
    """
    import itertools as _itertools

    if len(dated_closes) < 60:
        raise ValueError("Insufficient history for custom walk-forward sweep")
    if not param_grid:
        raise ValueError("param_grid is required")
    if isinstance(param_grid, dict):
        keys = [str(k).strip() for k in param_grid.keys()]
        if not keys or any(not k for k in keys):
            raise ValueError("param_grid keys must be non-empty")
        lists = []
        for k in keys:
            vals = param_grid[k]
            if not isinstance(vals, (list, tuple)) or not vals:
                raise ValueError(f"param_grid['{k}'] must be a non-empty list")
            for v in vals:
                if isinstance(v, bool) or not isinstance(v, (int, float)):
                    raise ValueError(f"param '{k}' values must be numeric")
            lists.append(vals)
        combos = [dict(zip(keys, prod)) for prod in _itertools.product(*lists)]
    elif isinstance(param_grid, list):
        combos = []
        for item in param_grid:
            if not isinstance(item, dict) or not item:
                raise ValueError("each param_grid item must be a non-empty dict")
            for k, v in item.items():
                if isinstance(v, bool) or not isinstance(v, (int, float)):
                    raise ValueError(f"param '{k}' values must be numeric")
            combos.append(dict(item))
    else:
        raise ValueError("param_grid must be a dict of lists or a list of dicts")

    if len(combos) > 64:
        raise ValueError("param_grid exceeds maximum of 64 combinations")

    mid = len(dated_closes) // 2
    train_data, oos_data = dated_closes[:mid], dated_closes[mid:]
    key = "sharpe_ratio" if sort_by == "sharpe" else "total_return_pct"

    results = []
    for p in combos:
        tr = custom_strategy(train_data, entry_expr, exit_expr, fee_pct=fee_pct,
                             slippage_pct=slippage_pct, allow_short=allow_short,
                             pyramiding=pyramiding, params=p)
        oos = custom_strategy(oos_data, entry_expr, exit_expr, fee_pct=fee_pct,
                              slippage_pct=slippage_pct, allow_short=allow_short,
                              pyramiding=pyramiding, params=p)
        results.append({
            "params": p,
            "oos_return_pct": oos["total_return_pct"],
            "oos_sharpe": oos["sharpe_ratio"],
            "oos_max_drawdown_pct": oos["max_drawdown_pct"],
            "oos_trades": oos["trades"],
            "train_return_pct": tr["total_return_pct"],
            "train_sharpe": tr["sharpe_ratio"],
            "_sort": oos[key],
        })

    results.sort(key=lambda r: r["_sort"], reverse=True)
    for r in results:
        r.pop("_sort", None)

    return {
        "strategy": "custom",
        "sort_by": sort_by,
        "split_date": dated_closes[mid][0],
        "best_oos": results[0] if results else None,
        "results": results,
    }


def apply_corporate_events(dated_ohlc, splits=None, dividends=None):
    """Adjust OHLC bars for splits (ratio) and dividends (cash per share) on ex-dates."""
    splits = dict(splits or {})
    dividends = dict(dividends or {})
    out = []
    for row in dated_ohlc:
        d, o, h, l, c = row[0], float(row[1]), float(row[2]), float(row[3]), float(row[4])
        ratio = float(splits.get(d, 1.0))
        div = float(dividends.get(d, 0.0))
        if ratio != 1.0 and ratio > 0:
            o, h, l, c = o / ratio, h / ratio, l / ratio, c / ratio
        if div != 0.0:
            c += div
        out.append((d, round(o, 4), round(h, 4), round(l, 4), round(c, 4)))
    return out


STRATEGY_SCHEMA_VERSION = "strategy-v1"


def export_strategy_json(name, entry_expr, exit_expr="", params=None, config=None):
    """Export a strategy definition as a versioned strategy-v1 JSON dict."""
    payload = {
        "schema_version": STRATEGY_SCHEMA_VERSION,
        "name": str(name or "custom").strip() or "custom",
        "entry": str(entry_expr or "").strip(),
        "exit": str(exit_expr or "").strip(),
        "params": dict(params or {}),
        "config": dict(config or {}),
    }
    return validate_strategy_json(payload)


def validate_strategy_json(payload):
    """Validate a strategy-v1 JSON payload; raises ValueError with field errors."""
    if not isinstance(payload, dict):
        raise ValueError("payload must be a JSON object")
    ver = payload.get("schema_version")
    if ver != STRATEGY_SCHEMA_VERSION:
        raise ValueError(f"schema_version must be '{STRATEGY_SCHEMA_VERSION}', got {ver!r}")
    entry = (payload.get("entry") or "").strip() if isinstance(payload.get("entry"), str) else ""
    if not entry:
        raise ValueError("entry must be a non-empty string")
    exit_ = payload.get("exit", "")
    if not isinstance(exit_, str):
        raise ValueError("exit must be a string")
    params = payload.get("params") or {}
    if not isinstance(params, dict):
        raise ValueError("params must be an object")
    for k, v in params.items():
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError(f"params.{k} must be numeric")
    config = payload.get("config") or {}
    if not isinstance(config, dict):
        raise ValueError("config must be an object")
    return {
        "schema_version": STRATEGY_SCHEMA_VERSION,
        "name": str(payload.get("name") or "custom").strip() or "custom",
        "entry": entry,
        "exit": exit_.strip(),
        "params": dict(params),
        "config": dict(config),
    }
