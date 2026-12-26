"""Real market data via Yahoo Finance (yfinance), when available.

US tickers trade as-is; Indian (NSE) tickers need the ``.NS`` suffix on
Yahoo, e.g. ``RELIANCE`` -> ``RELIANCE.NS``. Data may be delayed.

The fetcher returns, per symbol, daily rows::

    {"date": "YYYY-MM-DD", "open": float, "high": float,
     "low": float, "close": float, "volume": int}
"""

import math
import sqlite3
from datetime import datetime, timedelta

PERIOD = "2y"  # ~500 trading days - enough for the prediction backtest
REFRESH_PERIOD = "10d"  # short fetch used for periodic quote refreshes

INDEX_TICKERS = {
    "NIFTY 50": "^NSEI",
    "SENSEX": "^BSESN",
    "S&P 500": "^GSPC",
    "NASDAQ": "^IXIC",
    "USD/INR": "USDINR=X",
}


def fetch_indices():
    """Latest close + day change for headline indices (incl. USDINR rate)."""
    import yfinance as yf  # lazy

    out = []
    for name, ticker in INDEX_TICKERS.items():
        try:
            hist = yf.Ticker(ticker).history(period="10d", interval="1d")
            closes = [float(c) for c in hist["Close"].dropna()]
            if len(closes) < 2:
                continue
            out.append({
                "name": name, "symbol": ticker,
                "price": round(closes[-1], 2),
                "change_pct": round((closes[-1] / closes[-2] - 1) * 100, 2),
            })
        except Exception:
            continue
    return out


class PriceCache:
    """On-disk SQLite cache of daily OHLCV rows, shared with the app DB.

    Lets startup apply yesterday's downloaded history instantly and only
    hit Yahoo for a short refresh window. Rows older than ~3 years are
    pruned on save.
    """

    SCHEMA = """
    CREATE TABLE IF NOT EXISTS price_history (
        symbol TEXT NOT NULL, date TEXT NOT NULL,
        open REAL, high REAL, low REAL, close REAL NOT NULL, volume INTEGER,
        PRIMARY KEY (symbol, date)
    );
    CREATE TABLE IF NOT EXISTS price_cache_meta (
        symbol TEXT PRIMARY KEY, fetched_at TEXT NOT NULL
    );
    """

    def __init__(self, path="stock.db"):
        self.path = str(path)
        with self._connect() as conn:
            conn.executescript(self.SCHEMA)

    def _connect(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def load_all(self, min_rows=340):
        """{symbol: rows} for symbols with at least min_rows cached days."""
        out = {}
        with self._connect() as conn:
            symbols = [r[0] for r in conn.execute(
                "SELECT DISTINCT symbol FROM price_history")]
            for symbol in symbols:
                rows = [dict(r) for r in conn.execute(
                    "SELECT date, open, high, low, close, volume "
                    "FROM price_history WHERE symbol = ? ORDER BY date", (symbol,))]
                if len(rows) >= min_rows:
                    out[symbol] = rows
        return out

    def save_all(self, data):
        now = datetime.now().isoformat(timespec="seconds")
        cutoff = (datetime.now().date() - timedelta(days=365 * 3)).isoformat()
        with self._connect() as conn:
            for symbol, rows in (data or {}).items():
                conn.executemany(
                    "INSERT OR REPLACE INTO price_history "
                    "(symbol, date, open, high, low, close, volume) "
                    "VALUES (:symbol, :date, :open, :high, :low, :close, :volume)",
                    [{"symbol": symbol.upper(), **r} for r in rows])
                conn.execute(
                    "INSERT OR REPLACE INTO price_cache_meta (symbol, fetched_at) "
                    "VALUES (?, ?)", (symbol.upper(), now))
            conn.execute("DELETE FROM price_history WHERE date < ?", (cutoff,))

    def count_symbols(self, min_rows=340):
        with self._connect() as conn:
            return conn.execute(
                "SELECT COUNT(*) FROM (SELECT symbol FROM price_history "
                "GROUP BY symbol HAVING COUNT(*) >= ?)", (min_rows,)).fetchone()[0]

    def fetched_at(self, symbol):
        with self._connect() as conn:
            row = conn.execute(
                "SELECT fetched_at FROM price_cache_meta WHERE symbol = ?",
                (symbol.upper(),)).fetchone()
        return row[0] if row else None

    def is_stale(self, symbol, max_age_hours=12):
        stamp = self.fetched_at(symbol)
        if not stamp:
            return True
        try:
            fetched = datetime.fromisoformat(stamp)
        except ValueError:
            return True
        return datetime.now() - fetched > timedelta(hours=max_age_hours)


# --- NSE/BSE bhavcopy (official free EOD files) -----------------------------

def _bhav_num(v):
    try:
        f = float(str(v).replace(",", "").strip())
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def parse_bhavcopy_csv(text):
    """NSE equity bhavcopy CSV -> {symbol: OHLCV row} (EQ/BE series).
    Columns: SYMBOL,SERIES,DATE1,PREVCLOSE,OPEN,HIGH,LOW,CLOSE,..."""
    import csv as _csv
    import io as _io

    out = {}
    for raw in _csv.DictReader(_io.StringIO(text or "")):
        row = {(k or "").strip().upper(): v for k, v in raw.items()}
        sym = str(row.get("SYMBOL") or "").strip().upper()
        series = str(row.get("SERIES") or "").strip().upper()
        if not sym or series not in ("EQ", "BE"):
            continue
        close = _bhav_num(row.get("CLOSE"))
        if close is None:
            continue
        d_raw = str(row.get("DATE1") or "").strip()
        try:
            d_iso = datetime.strptime(d_raw, "%d-%b-%Y").date().isoformat()
        except ValueError:
            d_iso = d_raw[:10]
        vol = _bhav_num(row.get("TOTTRDVOL")) or _bhav_num(row.get("NO_OF_SHRS")) or 0
        out[sym] = {"date": d_iso, "open": _bhav_num(row.get("OPEN")),
                    "high": _bhav_num(row.get("HIGH")), "low": _bhav_num(row.get("LOW")),
                    "close": close, "volume": int(vol)}
    return out


def parse_bse_bhavcopy_csv(text, name_to_symbol=None):
    """BSE equity bhavcopy CSV -> {symbol: OHLCV row}. BSE rows carry
    SC_NAME (company name) rather than the trading symbol; map names via
    name_to_symbol {NORMALIZED_NAME: symbol} when provided, else key by
    the normalized name itself (best-effort)."""
    import csv as _csv
    import io as _io
    import re as _re

    def _norm(s):
        return _re.sub(r"[^A-Z0-9]", "", str(s or "").upper())

    out = {}
    for raw in _csv.DictReader(_io.StringIO(text or "")):
        row = {(k or "").strip().upper(): v for k, v in raw.items()}
        name = str(row.get("SC_NAME") or "").strip()
        close = _bhav_num(row.get("CLOSE"))
        if not name or close is None:
            continue
        sym = (name_to_symbol or {}).get(_norm(name))
        if not sym:
            continue  # unmapped BSE-only names are skipped (no symbol key)
        vol = _bhav_num(row.get("NO_OF_SHRS")) or _bhav_num(row.get("TOTTRDVOL")) or 0
        out[sym] = {"date": None, "open": _bhav_num(row.get("OPEN")),
                    "high": _bhav_num(row.get("HIGH")), "low": _bhav_num(row.get("LOW")),
                    "close": close, "volume": int(vol)}
    return out


def _fetch_zip_csv(url, inner_suffix, opener=None):
    if opener is not None:
        blob = opener(url)
    else:
        import requests

        resp = requests.get(url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
            timeout=30)
        resp.raise_for_status()
        blob = resp.content
    import io as _io
    import zipfile as _zip

    with _zip.ZipFile(_io.BytesIO(blob)) as zf:
        for name in zf.namelist():
            if name.lower().endswith(inner_suffix):
                return zf.read(name).decode("utf-8", "replace")
    return ""


def fetch_bhavcopy_nse(date_iso, opener=None):
    """{symbol: row} from NSE's official equity bhavcopy for a date
    (YYYY-MM-DD). {} when the file is unavailable (holiday/404)."""
    d = datetime.strptime(date_iso, "%Y-%m-%d").date()
    mon = d.strftime("%b").upper()
    fname = f"cm{d.strftime('%d%b%Y').upper()}bhav.csv"
    url = (f"https://archives.nseindia.com/content/historical/EQUITIES/"
           f"{d.year}/{mon}/{fname}.zip")
    try:
        text = _fetch_zip_csv(url, ".csv", opener=opener)
    except Exception:
        return {}
    return parse_bhavcopy_csv(text)


def fetch_bhavcopy_bse(date_iso, name_to_symbol=None, opener=None):
    """{symbol: row} from BSE's equity bhavcopy (best-effort name map)."""
    d = datetime.strptime(date_iso, "%Y-%m-%d").date()
    url = f"https://www.bseindia.com/download/BhavCopy/Equity/EQ{d.strftime('%d%m%y')}_CSV.ZIP"
    try:
        text = _fetch_zip_csv(url, ".csv", opener=opener)
    except Exception:
        return {}
    rows = parse_bse_bhavcopy_csv(text, name_to_symbol=name_to_symbol)
    for r in rows.values():
        r["date"] = date_iso
    return rows


def import_bhavcopy(cache, date_iso, name_to_symbol=None, opener=None):
    """Merge one day's NSE (+BSE where mappable) bhavcopy into the price
    cache. NSE rows win on symbol conflicts. Returns counts."""
    bse = fetch_bhavcopy_bse(date_iso, name_to_symbol=name_to_symbol, opener=opener)
    nse = fetch_bhavcopy_nse(date_iso, opener=opener)
    merged = dict(bse)
    merged.update(nse)
    if merged:
        cache.save_all({s: [r] for s, r in merged.items()})
    return {"date": date_iso, "nse": len(nse), "bse": len(bse),
            "imported_symbols": len(merged)}


# Post-demerger renames on Yahoo (app symbol stays the familiar one).
YAHOO_OVERRIDES = {
    "TATAMOTORS": "TMPV.NS",  # Tata Motors Passenger Vehicles
    # Crypto / forex (app symbol -> Yahoo ticker)
    "BTCUSD": "BTC-USD", "ETHUSD": "ETH-USD", "SOLUSD": "SOL-USD",
    "XRPUSD": "XRP-USD", "ADAUSD": "ADA-USD", "DOGEUSD": "DOGE-USD",
    "BNBUSD": "BNB-USD", "LINKUSD": "LINK-USD", "LTCUSD": "LTC-USD",
    "BCHUSD": "BCH-USD", "DOTUSD": "DOT-USD", "AVAXUSD": "AVAX-USD",
    "NEARUSD": "NEAR-USD", "ATOMUSD": "ATOM-USD", "TRXUSD": "TRX-USD",
    "XLMUSD": "XLM-USD", "HBARUSD": "HBAR-USD", "FILUSD": "FIL-USD",
    "AAVEUSD": "AAVE-USD", "UNIUSD": "UNI-USD", "ETCUSD": "ETC-USD",
    "VETUSD": "VET-USD",
    "EURUSD": "EURUSD=X", "GBPUSD": "GBPUSD=X", "USDJPY": "USDJPY=X",
    "AUDUSD": "AUDUSD=X", "USDCHF": "USDCHF=X", "USDCAD": "USDCAD=X",
    "USDINR": "USDINR=X", "NZDUSD": "NZDUSD=X", "EURGBP": "EURGBP=X",
    "EURJPY": "EURJPY=X", "GBPJPY": "GBPJPY=X", "USDSEK": "USDSEK=X",
    "USDNOK": "USDNOK=X",
    # Futures front-month (app symbol -> Yahoo =F ticker)
    "ES1": "ES=F", "NQ1": "NQ=F", "YM1": "YM=F", "GC1": "GC=F", "SI1": "SI=F",
    "CL1": "CL=F", "BZ1": "BZ=F", "NG1": "NG=F", "HG1": "HG=F", "ZC1": "ZC=F",
    # MCX continuous futures on Yahoo (best-effort tickers)
    "MCXGOLD": "GOLD1.NS", "MCXSILVER": "SILVER1.NS", "MCXCRUDE": "CRUDEOIL1.NS",
    "MCXNGAS": "NATURALGAS1.NS", "MCXCOPPER": "COPPER1.NS",
}

# Index -> Yahoo ticker (index options where Yahoo lists them; best-effort).
INDEX_OPTIONS = {
    "NIFTY": {"yahoo": "^NSEI", "currency": "INR", "name": "NIFTY 50"},
    "BANKNIFTY": {"yahoo": "^NSEBANK", "currency": "INR", "name": "NIFTY Bank"},
    "FINNIFTY": {"yahoo": "^CNXFIN", "currency": "INR",
                 "name": "NIFTY Financial Services"},
    "SENSEX": {"yahoo": "^BSESN", "currency": "INR", "name": "BSE SENSEX"},
    "SPX": {"yahoo": "^GSPC", "currency": "USD", "name": "S&P 500"},
    "NDX": {"yahoo": "^IXIC", "currency": "USD", "name": "Nasdaq Composite"},
    "DJI": {"yahoo": "^DJI", "currency": "USD", "name": "Dow Jones"},
    "VIX": {"yahoo": "^VIX", "currency": "USD", "name": "CBOE VIX"},
}


def yahoo_symbol(symbol, currency):
    if symbol in YAHOO_OVERRIDES:
        return YAHOO_OVERRIDES[symbol]
    if symbol in INDEX_OPTIONS:
        return INDEX_OPTIONS[symbol]["yahoo"]
    return f"{symbol}.NS" if currency == "INR" else symbol


def _num(row, field, fallback):
    try:
        v = float(row[field])
    except (KeyError, TypeError, ValueError):
        return fallback
    return v if math.isfinite(v) and v > 0 else fallback


def _scaled_ohlc(row, close):
    """(open, high, low, close) scaled by Adj Close/Close when the frame
    carries an 'Adj Close' column (auto_adjust=False); else unscaled."""
    adj = _num(row, "Adj Close", close)
    f = adj / close if close else 1.0
    o = _num(row, "Open", close) * f
    h = _num(row, "High", close) * f
    l = _num(row, "Low", close) * f
    c = close * f
    if f != 1.0:
        o, h, l, c = round(o, 4), round(h, 4), round(l, 4), round(c, 4)
    return o, h, l, c


def _rows_from_frame(frame):
    """Daily bars from a Yahoo frame (assumes auto_adjust=False so an
    'Adj Close' column exists). Prices are scaled by adj/close per bar so
    history is split/dividend-adjusted (consistent OHLC), which keeps
    returns/indicators/backtests correct across corporate actions.
    Frames without 'Adj Close' pass through unscaled."""
    rows = []
    for idx, row in frame.iterrows():
        close = _num(row, "Close", None)
        if close is None:
            continue
        o, h, l, c = _scaled_ohlc(row, close)
        rows.append({
            "date": idx.date().isoformat() if hasattr(idx, "date") else str(idx)[:10],
            "open": o,
            "high": h,
            "low": l,
            "close": c,
            "volume": int(_num(row, "Volume", 0) or 0),
        })
    return rows


def fetch_intraday(symbol_currency):
    """5-minute bars for today (last session in the 5d window).
    Returns {symbol: [{date: 'YYYY-MM-DDTHH:MM:SS', open, high, low, close, volume}]}."""
    import yfinance as yf  # lazy

    out = {}
    for symbol, currency in symbol_currency.items():
        ticker = yahoo_symbol(symbol, currency)
        try:
            frame = yf.Ticker(ticker).history(period="5d", interval="5m",
                                               auto_adjust=False, prepost=True)
        except Exception:
            continue
        if frame is None or len(frame) == 0:
            continue
        frame = frame.dropna(subset=["Close"])
        if len(frame) == 0:
            continue
        last_day = frame.index[-1].strftime("%Y-%m-%d")
        rows = []
        for idx, row in frame.iterrows():
            if idx.strftime("%Y-%m-%d") != last_day:
                continue
            close = _num(row, "Close", None)
            if close is None:
                continue
            o, h, l, c = _scaled_ohlc(row, close)
            rows.append({
                "date": idx.strftime("%Y-%m-%dT%H:%M:%S"),
                "open": o, "high": h, "low": l, "close": c,
                "volume": int(_num(row, "Volume", 0) or 0),
            })
        if rows:
            out[symbol.upper()] = rows
    return out


def fetch_intraday_range(symbol_currency, interval="15m", days=5):
    """Intraday bars over the last `days` calendar days at `interval`.
    Returns {symbol: [{date: 'YYYY-MM-DDTHH:MM', open, high, low, close, volume}]}."""
    import yfinance as yf  # lazy

    if interval not in ("1m", "5m", "15m", "30m", "60m"):
        interval = "15m"
    days = max(1, min(30, int(days)))
    out = {}
    for symbol, currency in symbol_currency.items():
        ticker = yahoo_symbol(symbol, currency)
        try:
            frame = yf.Ticker(ticker).history(period=f"{days}d", interval=interval,
                                                auto_adjust=False, prepost=True)
        except Exception:
            continue
        if frame is None or len(frame) == 0:
            continue
        frame = frame.dropna(subset=["Close"])
        rows = []
        for idx, row in frame.iterrows():
            close = _num(row, "Close", None)
            if close is None:
                continue
            o, h, l, c = _scaled_ohlc(row, close)
            rows.append({
                "date": idx.strftime("%Y-%m-%dT%H:%M"),
                "open": o, "high": h, "low": l, "close": c,
                "volume": int(_num(row, "Volume", 0) or 0),
            })
        if rows:
            out[symbol.upper()] = rows
    return out


def fetch_all_daily(symbol_currency, period=PERIOD):
    """Batch-download daily OHLCV for {symbol: currency}.

    Returns {symbol: rows}. Symbols that fail simply come back empty -
    the caller falls back to simulated data for those.
    """
    import yfinance as yf  # lazy: only needed in real/auto mode

    tickers = {s: yahoo_symbol(s, c) for s, c in symbol_currency.items()}
    frame = yf.download(
        list(tickers.values()), period=period, interval="1d",
        group_by="ticker", auto_adjust=False, threads=False, progress=False,
    )
    out = {}
    for symbol, ticker in tickers.items():
        try:
            sub = frame[ticker] if ticker in frame.columns.get_level_values(0) else frame
            sub = sub.dropna(subset=["Close"])
            rows = _rows_from_frame(sub)
        except Exception:
            rows = []
        if not rows:  # batch hiccup for one symbol - retry it on its own
            try:
                hist = yf.Ticker(ticker).history(
                    period=period, interval="1d", auto_adjust=False)
                rows = _rows_from_frame(hist.dropna(subset=["Close"]))
            except Exception:
                rows = []
        if rows:
            out[symbol] = rows
    return out

