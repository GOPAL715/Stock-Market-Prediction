"""Fundamentals (market cap, P/E, dividend yield) via Yahoo Finance.

Fetched on demand (per-symbol refresh, or a bulk refresh) and cached in
SQLite for 24h+ so pages and the screener stay fast and work offline.
Values are in each symbol's listing currency (USD for US, INR for India);
dividend_yield is a percentage (e.g. 1.81 means 1.81%).
"""

import sqlite3
from datetime import datetime


def fetch_fundamentals(symbol_currency):
    """{symbol: currency} -> {symbol: {market_cap, pe_ratio, dividend_yield}}.
    Symbols that fail are simply absent from the result."""
    import yfinance as yf  # lazy: only needed when refreshing

    from realdata import yahoo_symbol

    out = {}
    for symbol, currency in symbol_currency.items():
        ticker = yf.Ticker(yahoo_symbol(symbol, currency))
        try:
            info = ticker.info or {}
        except Exception:
            info = {}
        market_cap = info.get("marketCap")
        if market_cap is None:
            try:
                market_cap = ticker.fast_info.market_cap
            except Exception:
                market_cap = None
        row = {
            "market_cap": float(market_cap) if market_cap else None,
            "pe_ratio": float(info["trailingPE"]) if info.get("trailingPE") else None,
            "dividend_yield": float(info["dividendYield"]) if info.get("dividendYield") else None,
        }
        if any(v is not None for v in row.values()):
            out[symbol.upper()] = row
    return out


class FundamentalsCache:
    """SQLite-backed fundamentals cache (shares the app DB file)."""

    def __init__(self, path="stock.db"):
        self.path = str(path)
        with self._connect() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS fundamentals ("
                "symbol TEXT PRIMARY KEY, market_cap REAL, pe_ratio REAL, "
                "dividend_yield REAL, fetched_at TEXT NOT NULL)")

    def _connect(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def load_all(self):
        with self._connect() as conn:
            return {r["symbol"]: dict(r) for r in conn.execute(
                "SELECT symbol, market_cap, pe_ratio, dividend_yield, fetched_at "
                "FROM fundamentals")}

    def load(self, symbol):
        with self._connect() as conn:
            row = conn.execute(
                "SELECT symbol, market_cap, pe_ratio, dividend_yield, fetched_at "
                "FROM fundamentals WHERE symbol = ?", (symbol.upper(),)).fetchone()
        return dict(row) if row else None

    def save(self, symbol, row):
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO fundamentals "
                "(symbol, market_cap, pe_ratio, dividend_yield, fetched_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (symbol.upper(), row.get("market_cap"), row.get("pe_ratio"),
                 row.get("dividend_yield"), now))
        return self.load(symbol)
