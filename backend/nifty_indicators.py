"""Unified indicator & strategy engine for charts, alerts, screeners, and backtests (#192)."""

from collections.abc import Sequence


def compute_ema(prices: Sequence[float], period: int) -> list[float | None]:
    """Compute Exponential Moving Average; returns None until `period` bars exist."""
    if period <= 0:
        raise ValueError("period must be positive")
    out: list[float | None] = [None] * len(prices)
    if len(prices) < period:
        return out
    sma = sum(prices[:period]) / period
    out[period - 1] = round(sma, 4)
    k = 2.0 / (period + 1)
    prev = sma
    for i in range(period, len(prices)):
        prev = (prices[i] - prev) * k + prev
        out[i] = round(prev, 4)
    return out


def compute_rsi(prices: Sequence[float], period: int = 14) -> list[float | None]:
    """Compute Wilder's RSI; returns None until `period` changes exist."""
    if period <= 0:
        raise ValueError("period must be positive")
    out: list[float | None] = [None] * len(prices)
    if len(prices) <= period:
        return out
    gains = []
    losses = []
    for i in range(1, period + 1):
        diff = prices[i] - prices[i - 1]
        gains.append(max(diff, 0.0))
        losses.append(max(-diff, 0.0))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    rs = avg_gain / avg_loss if avg_loss > 0 else float("inf")
    out[period] = round(100.0 - (100.0 / (1.0 + rs)), 2) if avg_loss > 0 else 100.0
    for i in range(period + 1, len(prices)):
        diff = prices[i] - prices[i - 1]
        avg_gain = (avg_gain * (period - 1) + max(diff, 0.0)) / period
        avg_loss = (avg_loss * (period - 1) + max(-diff, 0.0)) / period
        out[i] = round(100.0 - (100.0 / (1.0 + avg_gain / avg_loss)), 2) if avg_loss > 0 else 100.0
    return out


def simulate_trade_with_costs(
    entry_price: float,
    exit_price: float,
    *,
    qty: int = 1,
    commission_per_side: float = 20.0,
    slippage_bps: float = 5.0,
) -> dict:
    """Replay a single trade with explicit commission and slippage assumptions."""
    slip = slippage_bps / 10000.0
    eff_entry = entry_price * (1.0 + slip)
    eff_exit = exit_price * (1.0 - slip)
    gross_pnl = (eff_exit - eff_entry) * qty
    net_pnl = gross_pnl - (2.0 * commission_per_side)
    return {
        "entry_price": round(eff_entry, 2),
        "exit_price": round(eff_exit, 2),
        "gross_pnl": round(gross_pnl, 2),
        "net_pnl": round(net_pnl, 2),
        "assumptions": {
            "commission_per_side": commission_per_side,
            "slippage_bps": slippage_bps,
        },
    }

