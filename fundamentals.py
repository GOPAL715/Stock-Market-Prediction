"""Fundamentals (market cap, P/E, dividend yield) via Yahoo Finance.

Fetched on demand (per-symbol refresh, or a bulk refresh) and cached in
SQLite for 24h+ so pages and the screener stay fast and work offline.
Values are in each symbol's listing currency (USD for US, INR for India);
dividend_yield is a percentage (e.g. 1.81 means 1.81%).
"""

import json
import math
import sqlite3
from datetime import date, datetime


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
        def _f(key):
            v = info.get(key)
            return float(v) if v is not None else None

        def _pct(key):
            v = _f(key)
            return round(v * 100, 2) if v is not None else None

        _debt = _f("debtToEquity")
        row = {
            "market_cap": float(market_cap) if market_cap else None,
            "pe_ratio": _f("trailingPE"),
            "dividend_yield": _f("dividendYield"),
            "target_mean": _f("targetMeanPrice"),
            "target_high": _f("targetHighPrice"),
            "target_low": _f("targetLowPrice"),
            "recommendation_mean": _f("recommendationMean"),
            "analyst_count": int(info["numberOfAnalystOpinions"])
            if info.get("numberOfAnalystOpinions") else None,
            "return_on_equity_pct": _pct("returnOnEquity"),
            "debt_to_equity": round(_debt, 2) if _debt is not None else None,
            "revenue_growth_pct": _pct("revenueGrowth"),
            "profit_growth_pct": _pct("earningsGrowth"),
            "gross_margin_pct": _pct("grossMargins"),
            "operating_margin_pct": _pct("operatingMargins"),
            "profit_margin_pct": _pct("profitMargins"),
            "industry": info.get("industry"),
        }
        if any(v is not None for v in row.values()):
            out[symbol.upper()] = row
    return out


def fetch_nse_supplement(symbol_currency):
    """Best-effort NSE industry classification for INR symbols.
    NSE's quote API needs a session cookie (warm-up request first);
    any failure simply skips the symbol. Yahoo remains the primary
    fundamentals source — this only fills the industry label."""
    out = {}
    try:
        import requests
    except Exception:
        return out
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                             "AppleWebKit/537.36 (KHTML, like Gecko) "
                             "Chrome/124.0 Safari/537.36",
               "Accept-Language": "en-US,en;q=0.9"}
    sess = requests.Session()
    sess.headers.update(headers)
    try:
        sess.get("https://www.nseindia.com/", timeout=6)
    except Exception:
        pass
    for symbol, currency in (symbol_currency or {}).items():
        if currency != "INR":
            continue
        try:
            resp = sess.get(
                "https://www.nseindia.com/api/quote-equity",
                params={"symbol": symbol.upper()}, timeout=6)
            if resp.status_code != 200:
                continue
            data = resp.json() or {}
            industry = ((data.get("industryInfo") or {}).get("industry")
                        or (data.get("metadata") or {}).get("industry"))
            if industry:
                out[symbol.upper()] = {"industry": str(industry)}
        except Exception:
            continue
    return out


_POS_WORDS = ("beat", "beats", "surge", "soar", "upgrade", "raises", "raise",
              "增长", "profit", "growth", "record", "strong", "bullish", "outperform")
_NEG_WORDS = ("miss", "misses", "plunge", "downgrade", "cuts", "cut", "fall",
              "falls", "decline", "weak", "bearish", "underperform", "probe",
              "lawsuit", "drop")


def sentiment_score(text):
    """Crude keyword sentiment in [-1, 1] (display aid, not a model)."""
    t = (text or "").lower()
    pos = sum(t.count(w) for w in _POS_WORDS)
    neg = sum(t.count(w) for w in _NEG_WORDS)
    if pos + neg == 0:
        return 0.0
    return round((pos - neg) / (pos + neg), 2)


def fetch_news(symbol_currency):
    """{symbol: currency} -> {symbol: [ {title, publisher, link, published_at,
    summary, sentiment} ]} (latest 8)."""
    import yfinance as yf  # lazy

    from realdata import yahoo_symbol

    out = {}
    for symbol, currency in symbol_currency.items():
        try:
            items = yf.Ticker(yahoo_symbol(symbol, currency)).news or []
        except Exception:
            continue
        norm = []
        for it in items[:8]:
            if not isinstance(it, dict):
                continue
            # yfinance >=0.2.50 wraps stories: {"content": {...}}; older: flat.
            c = it.get("content") if isinstance(it.get("content"), dict) else it
            title = c.get("title") or it.get("title") or ""
            pub_time = c.get("pubDate") or it.get("providerPublishTime")
            if isinstance(pub_time, (int, float)):
                published = datetime.fromtimestamp(pub_time).isoformat(timespec="seconds")
            else:
                published = str(pub_time or "")[:19]
            summary = (c.get("summary") or "")[:200]
            link = c.get("clickThroughUrl") or it.get("link") or ""
            if isinstance(link, dict):
                link = link.get("url", "")
            norm.append({
                "title": title,
                "publisher": c.get("provider", {}).get("displayName", "")
                if isinstance(c.get("provider"), dict) else (it.get("publisher") or ""),
                "link": link or "",
                "published_at": published,
                "summary": summary,
                "sentiment": sentiment_score(f"{title} {summary}"),
            })
        if norm:
            out[symbol.upper()] = norm
    return out


def fetch_options_summary(symbol_currency):
    """Nearest-expiry ATM straddle implied move + put/call OI ratio, plus
    an IV term structure over the next few expiries.
    {symbol: currency} -> {symbol: {expiry, atm_strike, straddle_mid,
    implied_move_pct, atm_iv_pct, put_call_oi_ratio, term_structure,
    current_price}}."""
    import yfinance as yf  # lazy

    from realdata import yahoo_symbol

    out = {}
    for symbol, currency in symbol_currency.items():
        try:
            ticker = yf.Ticker(yahoo_symbol(symbol, currency))
            expiries = list(ticker.options or [])
            if not expiries:
                continue
            expiry = expiries[0]
            chain = ticker.option_chain(expiry)
            calls, puts = chain.calls, chain.puts
            price = None
            try:
                price = float(ticker.fast_info.last_price)
            except Exception:
                hist = ticker.history(period="5d", interval="1d")
                if len(hist):
                    price = float(hist["Close"].iloc[-1])
            if not price:
                continue

            def _mid(row):
                bid = float(row.get("bid") or 0)
                ask = float(row.get("ask") or 0)
                if bid > 0 and ask > 0:
                    return (bid + ask) / 2
                return float(row.get("lastPrice") or 0)

            def _for_expiry(exp):
                ch = ticker.option_chain(exp)
                c_, p_ = ch.calls, ch.puts
                ac = c_.iloc[(c_["strike"] - price).abs().argsort()[:1]]
                ap = p_.iloc[(p_["strike"] - price).abs().argsort()[:1]]
                if len(ac) == 0 or len(ap) == 0:
                    return None
                strad = _mid(ac.iloc[0]) + _mid(ap.iloc[0])
                try:
                    d_ = max(1, (date.fromisoformat(str(exp)) - date.today()).days)
                except Exception:
                    d_ = 30
                coi = float(c_["openInterest"].fillna(0).sum())
                poi = float(p_["openInterest"].fillna(0).sum())
                return {
                    "expiry": str(exp), "days": d_,
                    "atm_strike": float(ac.iloc[0]["strike"]),
                    "straddle_mid": round(strad, 2),
                    "implied_move_pct": round(strad / price * 100, 2),
                    "atm_iv_pct": round(
                        strad / (0.8 * price * math.sqrt(d_ / 365)) * 100, 1),
                    "put_call_oi_ratio": round(poi / coi, 3) if coi else None,
                }

            main = _for_expiry(expiry)
            if main is None:
                continue
            term_structure = [{"expiry": main["expiry"], "days": main["days"],
                               "atm_iv_pct": main["atm_iv_pct"],
                               "implied_move_pct": main["implied_move_pct"]}]
            for exp in expiries[1:4]:
                try:
                    extra = _for_expiry(exp)
                except Exception:
                    extra = None
                if extra:
                    term_structure.append({
                        "expiry": extra["expiry"], "days": extra["days"],
                        "atm_iv_pct": extra["atm_iv_pct"],
                        "implied_move_pct": extra["implied_move_pct"]})
            out[symbol.upper()] = {
                "expiry": main["expiry"],
                "atm_strike": main["atm_strike"],
                "straddle_mid": main["straddle_mid"],
                "implied_move_pct": main["implied_move_pct"],
                "atm_iv_pct": main["atm_iv_pct"],
                "put_call_oi_ratio": main["put_call_oi_ratio"],
                "term_structure": term_structure,
                "current_price": round(price, 2),
            }
        except Exception:
            continue
    return out


def _norm_cdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def black_scholes_greeks(spot, strike, days, sigma, is_call):
    """Delta/gamma/theta(per day)/vega(per 1% vol) at r=0 using the
    contract's own implied volatility. None fields when inputs unusable
    (expired, or no IV quoted)."""
    none = {"delta": None, "gamma": None, "theta": None, "vega": None}
    try:
        spot, strike, sigma = float(spot), float(strike), float(sigma)
        t = max(0.0, float(days)) / 365.0
    except (TypeError, ValueError):
        return none
    if spot <= 0 or strike <= 0 or sigma <= 0 or t <= 0:
        return none
    sqrt_t = math.sqrt(t)
    d1 = (math.log(spot / strike) + 0.5 * sigma * sigma * t) / (sigma * sqrt_t)
    pdf = math.exp(-d1 * d1 / 2) / math.sqrt(2 * math.pi)
    delta = _norm_cdf(d1) if is_call else _norm_cdf(d1) - 1.0
    gamma = pdf / (spot * sigma * sqrt_t)
    theta = -(spot * pdf * sigma) / (2 * sqrt_t) / 365.0  # r=0: same for call/put
    vega = spot * pdf * sqrt_t / 100.0
    return {"delta": round(delta, 3), "gamma": round(gamma, 4),
            "theta": round(theta, 3), "vega": round(vega, 2)}


def max_pain_strike(calls, puts):
    """Strike minimizing total call+put open-interest payout at expiry:
    sum over contracts of OI * intrinsic value at each candidate strike.
    rows: [{strike, open_interest}] -> strike (float) or None."""
    strikes = sorted({r["strike"] for r in (calls or [])} | {r["strike"] for r in (puts or [])})
    if not strikes:
        return None
    best, best_pain = None, None
    for s in strikes:
        pain = sum(r.get("open_interest", 0) * max(s - r["strike"], 0) for r in calls or [])
        pain += sum(r.get("open_interest", 0) * max(r["strike"] - s, 0) for r in puts or [])
        if best_pain is None or pain < best_pain:
            best, best_pain = s, pain
    return best


def fetch_options_chain(symbol_currency, expiry=None):
    """Full (near-ATM) call/put chains for the nearest expiry (or given).
    {symbol: currency} -> {symbol: {expiry, expiries, current_price,
    calls: [...], puts: [...]}} with strikes within ±15% of spot."""
    import yfinance as yf  # lazy

    from realdata import yahoo_symbol

    out = {}
    for symbol, currency in symbol_currency.items():
        try:
            ticker = yf.Ticker(yahoo_symbol(symbol, currency))
            expiries = list(ticker.options or [])
            if not expiries:
                continue
            use_expiry = expiry if expiry in expiries else expiries[0]
            chain = ticker.option_chain(use_expiry)
            try:
                price = float(ticker.fast_info.last_price)
            except Exception:
                hist = ticker.history(period="5d", interval="1d")
                price = float(hist["Close"].iloc[-1]) if len(hist) else None
            if not price:
                continue

            try:
                days = max(0, (date.fromisoformat(str(use_expiry)) - date.today()).days)
            except Exception:
                days = 30

            def _rows(df, is_call):
                rows = []
                for _, r in df.iterrows():
                    strike = float(r["strike"])
                    if abs(strike / price - 1) > 0.15:
                        continue
                    iv = float(r.get("impliedVolatility") or 0)
                    greeks = black_scholes_greeks(price, strike, days, iv, is_call)
                    rows.append({
                        "strike": strike,
                        "bid": float(r.get("bid") or 0), "ask": float(r.get("ask") or 0),
                        "last_price": float(r.get("lastPrice") or 0),
                        "open_interest": int(r.get("openInterest") or 0),
                        "volume": int(r.get("volume") or 0),
                        "implied_volatility_pct": round(iv * 100, 1) if iv > 0 else None,
                        **greeks,
                    })
                return sorted(rows, key=lambda x: x["strike"])

            _calls, _puts = _rows(chain.calls, True), _rows(chain.puts, False)
            out[symbol.upper()] = {
                "expiry": use_expiry, "expiries": expiries,
                "current_price": round(price, 2),
                "max_pain_strike": max_pain_strike(_calls, _puts),
                "calls": _calls, "puts": _puts,
            }
        except Exception:
            continue
    return out


def fetch_earnings(symbol_currency):
    """{symbol: currency} -> {symbol: {next_earnings_date, eps_estimate}}."""
    import yfinance as yf  # lazy: only needed when refreshing

    from realdata import yahoo_symbol

    today = date.today()
    out = {}
    for symbol, currency in symbol_currency.items():
        try:
            frame = yf.Ticker(yahoo_symbol(symbol, currency)).earnings_dates
        except Exception:
            continue
        if frame is None or len(frame) == 0:
            continue
        best_next, best_prev = None, None
        for idx, row in frame.iterrows():
            try:
                d = idx.date()
            except Exception:
                continue
            if d >= today and (best_next is None or d < best_next[0]):
                eps = row.get("EPS Estimate")
                eps = float(eps) if eps is not None and math.isfinite(float(eps)) else None
                best_next = (d, eps)
            elif d < today and (best_prev is None or d > best_prev[0]):
                sur = row.get("Surprise(%)")
                sur = float(sur) if sur is not None and math.isfinite(float(sur)) else None
                best_prev = (d, sur)
        surprises = []
        for idx, row in frame.iterrows():
            try:
                d = idx.date()
            except Exception:
                continue
            sur = row.get("Surprise(%)")
            if sur is not None and math.isfinite(float(sur)):
                surprises.append((d, abs(float(sur))))
        surprises.sort(reverse=True)
        avg_sur = (round(sum(v for _, v in surprises[:8]) / len(surprises[:8]), 2)
                   if surprises else None)
        if best_next or best_prev:
            out[symbol.upper()] = {
                "next_earnings_date": best_next[0].isoformat() if best_next else None,
                "eps_estimate": best_next[1] if best_next else None,
                "last_earnings_date": best_prev[0].isoformat() if best_prev else None,
                "last_surprise_pct": best_prev[1] if best_prev else None,
                "avg_abs_surprise_pct": avg_sur,
            }
    return out


def fetch_dividends(symbol_currency):
    """{symbol: currency} -> {symbol: {ex_date, payment_date, dividend_rate}}."""
    import yfinance as yf  # lazy: only needed when refreshing

    from realdata import yahoo_symbol

    def _iso(v):
        if v is None:
            return None
        try:
            return datetime.fromtimestamp(int(v)).date().isoformat()
        except Exception:
            return str(v)[:10] if isinstance(v, str) else None

    out = {}
    for symbol, currency in symbol_currency.items():
        try:
            info = yf.Ticker(yahoo_symbol(symbol, currency)).info or {}
        except Exception:
            continue
        row = {
            "ex_date": _iso(info.get("exDividendDate")),
            "payment_date": _iso(info.get("dividendDate")),
            "dividend_rate": float(info["dividendRate"]) if info.get("dividendRate") else None,
        }
        if any(v is not None for v in row.values()):
            out[symbol.upper()] = row
    return out


def fetch_earnings_history(symbol_currency):
    """{symbol: currency} -> {symbol: [all earnings dates ISO, ascending]}."""
    import yfinance as yf  # lazy: only needed when refreshing

    from realdata import yahoo_symbol

    out = {}
    for symbol, currency in symbol_currency.items():
        try:
            frame = yf.Ticker(yahoo_symbol(symbol, currency)).earnings_dates
        except Exception:
            continue
        if frame is None or len(frame) == 0:
            continue
        dates = sorted({idx.date().isoformat() for idx in frame.index
                        if hasattr(idx, "date")})
        if dates:
            out[symbol.upper()] = dates
    return out


def fetch_earnings_surprises(symbol_currency):
    """{symbol: currency} -> {symbol: [{date, surprise_pct, eps_actual,
    eps_estimate}]} from Yahoo's earnings_dates frame (past events only
    carry surprises; future rows have NaN actuals and are skipped)."""
    import yfinance as yf  # lazy

    from realdata import yahoo_symbol

    def _num(v):
        try:
            f = float(v)
        except (TypeError, ValueError):
            return None
        return round(f, 4) if math.isfinite(f) else None

    out = {}
    for symbol, currency in symbol_currency.items():
        try:
            frame = yf.Ticker(yahoo_symbol(symbol, currency)).earnings_dates
        except Exception:
            continue
        if frame is None or len(frame) == 0:
            continue
        rows = []
        for idx, row in frame.iterrows():
            if not hasattr(idx, "date"):
                continue
            sur = _num(row.get("Surprise(%)"))
            actual = _num(row.get("Reported EPS"))
            if sur is None and actual is None:
                continue
            rows.append({"date": idx.date().isoformat(), "surprise_pct": sur,
                         "eps_actual": actual,
                         "eps_estimate": _num(row.get("EPS Estimate"))})
        if rows:
            out[symbol.upper()] = sorted(rows, key=lambda r: r["date"])
    return out


class FundamentalsCache:
    """SQLite-backed fundamentals cache (shares the app DB file)."""

    def __init__(self, path="stock.db"):
        self.path = str(path)
        with self._connect() as conn:
            conn.executescript(
                "CREATE TABLE IF NOT EXISTS fundamentals ("
                "symbol TEXT PRIMARY KEY, market_cap REAL, pe_ratio REAL, "
                "dividend_yield REAL, target_mean REAL, target_high REAL, "
                "target_low REAL, recommendation_mean REAL, analyst_count INTEGER, "
                "fetched_at TEXT NOT NULL);")
            fcols = [r[1] for r in conn.execute("PRAGMA table_info(fundamentals)")]
            for col, typ in (("target_mean", "REAL"), ("target_high", "REAL"),
                             ("target_low", "REAL"), ("recommendation_mean", "REAL"),
                             ("analyst_count", "INTEGER"),
                             ("return_on_equity_pct", "REAL"), ("debt_to_equity", "REAL"),
                             ("revenue_growth_pct", "REAL"), ("profit_growth_pct", "REAL"),
                             ("gross_margin_pct", "REAL"), ("operating_margin_pct", "REAL"),
                             ("profit_margin_pct", "REAL"), ("industry", "TEXT")):
                if col not in fcols:
                    conn.execute(f"ALTER TABLE fundamentals ADD COLUMN {col} {typ}")
            conn.executescript(
                "CREATE TABLE IF NOT EXISTS fundamentals ("
                "symbol TEXT PRIMARY KEY, market_cap REAL, pe_ratio REAL, "
                "dividend_yield REAL, fetched_at TEXT NOT NULL);"
                "CREATE TABLE IF NOT EXISTS earnings_cache ("
                "symbol TEXT PRIMARY KEY, next_earnings_date TEXT, "
                "eps_estimate REAL, last_earnings_date TEXT, "
                "last_surprise_pct REAL, avg_abs_surprise_pct REAL, "
                "fetched_at TEXT NOT NULL);"
                "CREATE TABLE IF NOT EXISTS dividends_cache ("
                "symbol TEXT PRIMARY KEY, ex_date TEXT, payment_date TEXT, "
                "dividend_rate REAL, fetched_at TEXT NOT NULL);"
                "CREATE TABLE IF NOT EXISTS news_cache ("
                "symbol TEXT PRIMARY KEY, items_json TEXT, fetched_at TEXT NOT NULL);"
                "CREATE TABLE IF NOT EXISTS options_cache ("
                "symbol TEXT PRIMARY KEY, payload_json TEXT, fetched_at TEXT NOT NULL);"
                "CREATE TABLE IF NOT EXISTS options_chain_cache ("
                "symbol TEXT PRIMARY KEY, payload_json TEXT, fetched_at TEXT NOT NULL);"
                "CREATE TABLE IF NOT EXISTS fundamentals_history ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT NOT NULL, "
                "field TEXT NOT NULL, value REAL NOT NULL, fetched_at TEXT NOT NULL);"
                "CREATE TABLE IF NOT EXISTS iv_snapshots ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT NOT NULL, "
                "iv_pct REAL NOT NULL, rv_pct REAL, fetched_at TEXT NOT NULL);"
                "CREATE TABLE IF NOT EXISTS earnings_surprises_cache ("
                "symbol TEXT NOT NULL, date TEXT NOT NULL, "
                "surprise_pct REAL, eps_actual REAL, eps_estimate REAL, "
                "PRIMARY KEY (symbol, date));")
            cols = [r[1] for r in conn.execute("PRAGMA table_info(earnings_cache)")]
            if "last_earnings_date" not in cols:
                conn.execute(
                    "ALTER TABLE earnings_cache ADD COLUMN last_earnings_date TEXT")
            if "last_surprise_pct" not in cols:
                conn.execute(
                    "ALTER TABLE earnings_cache ADD COLUMN last_surprise_pct REAL")
            if "avg_abs_surprise_pct" not in cols:
                conn.execute(
                    "ALTER TABLE earnings_cache ADD COLUMN avg_abs_surprise_pct REAL")
            if "history_json" not in cols:
                conn.execute(
                    "ALTER TABLE earnings_cache ADD COLUMN history_json TEXT")

    def _connect(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    _FUND_COLS = ("symbol, market_cap, pe_ratio, dividend_yield, target_mean, "
                  "target_high, target_low, recommendation_mean, analyst_count, "
                  "return_on_equity_pct, debt_to_equity, revenue_growth_pct, "
                  "profit_growth_pct, gross_margin_pct, operating_margin_pct, "
                  "profit_margin_pct, industry, "
                  "fetched_at")

    def load_all(self):
        with self._connect() as conn:
            return {r["symbol"]: dict(r) for r in conn.execute(
                f"SELECT {self._FUND_COLS} FROM fundamentals")}

    def load(self, symbol):
        with self._connect() as conn:
            row = conn.execute(
                f"SELECT {self._FUND_COLS} FROM fundamentals WHERE symbol = ?",
                (symbol.upper(),)).fetchone()
        return dict(row) if row else None

    # -- earnings ----------------------------------------------------------
    def save_earnings(self, symbol, row):
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO earnings_cache "
                "(symbol, next_earnings_date, eps_estimate, last_earnings_date, "
                "last_surprise_pct, avg_abs_surprise_pct, fetched_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (symbol.upper(), row.get("next_earnings_date"),
                 row.get("eps_estimate"), row.get("last_earnings_date"),
                 row.get("last_surprise_pct"), row.get("avg_abs_surprise_pct"), now))
        return self.earnings(symbol)

    def earnings(self, symbol):
        with self._connect() as conn:
            row = conn.execute(
                "SELECT symbol, next_earnings_date, eps_estimate, "
                "last_earnings_date, last_surprise_pct, avg_abs_surprise_pct, "
                "fetched_at FROM earnings_cache WHERE symbol = ?",
                (symbol.upper(),)).fetchone()
        return dict(row) if row else None

    def load_all_earnings(self):
        with self._connect() as conn:
            return {r["symbol"]: dict(r) for r in conn.execute(
                "SELECT symbol, next_earnings_date, eps_estimate, "
                "last_earnings_date, last_surprise_pct, avg_abs_surprise_pct, "
                "fetched_at FROM earnings_cache")}

    def save_earnings_history(self, symbol, dates):
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO earnings_cache (symbol, history_json, fetched_at) "
                "VALUES (?, ?, ?) ON CONFLICT(symbol) DO UPDATE SET "
                "history_json = excluded.history_json, "
                "fetched_at = excluded.fetched_at",
                (symbol.upper(), json.dumps(dates), now))

    def load_all_earnings_history(self):
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT symbol, history_json FROM earnings_cache "
                "WHERE history_json IS NOT NULL").fetchall()
        out = {}
        for sym, hist in rows:
            try:
                out[sym] = json.loads(hist)
            except (TypeError, ValueError):
                pass
        return out

    def save_earnings_surprises(self, symbol, rows):
        with self._connect() as conn:
            conn.executemany(
                "INSERT OR REPLACE INTO earnings_surprises_cache "
                "(symbol, date, surprise_pct, eps_actual, eps_estimate) "
                "VALUES (?, ?, ?, ?, ?)",
                [(symbol.upper(), r["date"], r.get("surprise_pct"),
                  r.get("eps_actual"), r.get("eps_estimate")) for r in rows or []])
        return self.earnings_surprises(symbol)

    def earnings_surprises(self, symbol):
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT date, surprise_pct, eps_actual, eps_estimate "
                "FROM earnings_surprises_cache WHERE symbol = ? ORDER BY date",
                (symbol.upper(),))]

    # -- dividends -----------------------------------------------------------
    def save_dividend(self, symbol, row):
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO dividends_cache "
                "(symbol, ex_date, payment_date, dividend_rate, fetched_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (symbol.upper(), row.get("ex_date"), row.get("payment_date"),
                 row.get("dividend_rate"), now))
        return self.dividend(symbol)

    def dividend(self, symbol):
        with self._connect() as conn:
            row = conn.execute(
                "SELECT symbol, ex_date, payment_date, dividend_rate, fetched_at "
                "FROM dividends_cache WHERE symbol = ?", (symbol.upper(),)).fetchone()
        return dict(row) if row else None

    def load_all_dividends(self):
        with self._connect() as conn:
            return {r["symbol"]: dict(r) for r in conn.execute(
                "SELECT symbol, ex_date, payment_date, dividend_rate, fetched_at "
                "FROM dividends_cache")}

    # -- news ---------------------------------------------------------------------
    def save_news(self, symbol, items):
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO news_cache (symbol, items_json, fetched_at) "
                "VALUES (?, ?, ?)", (symbol.upper(), json.dumps(items), now))
        return self.news(symbol)

    def news(self, symbol):
        with self._connect() as conn:
            row = conn.execute(
                "SELECT symbol, items_json, fetched_at FROM news_cache WHERE symbol = ?",
                (symbol.upper(),)).fetchone()
        if row is None:
            return None
        return {"symbol": row["symbol"], "items": json.loads(row["items_json"]),
                "fetched_at": row["fetched_at"]}

    def load_all_news(self):
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT symbol, items_json, fetched_at FROM news_cache").fetchall()
        return {r["symbol"]: {"symbol": r["symbol"],
                              "items": json.loads(r["items_json"]),
                              "fetched_at": r["fetched_at"]} for r in rows}

    # -- options summary ---------------------------------------------------------
    def save_options(self, symbol, payload):
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO options_cache (symbol, payload_json, fetched_at) "
                "VALUES (?, ?, ?)", (symbol.upper(), json.dumps(payload), now))
        return self.options(symbol)

    def options(self, symbol):
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json, fetched_at FROM options_cache WHERE symbol = ?",
                (symbol.upper(),)).fetchone()
        if row is None:
            return None
        return {**json.loads(row[0]), "fetched_at": row[1]}

    def record_iv_snapshot(self, symbol, iv_pct, rv_pct=None):
        if iv_pct is None:
            return None
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO iv_snapshots (symbol, iv_pct, rv_pct, fetched_at) "
                "VALUES (?, ?, ?, ?)",
                (symbol.upper(), float(iv_pct),
                 float(rv_pct) if rv_pct is not None else None, now))
        return {"symbol": symbol.upper(), "iv_pct": float(iv_pct),
                "rv_pct": rv_pct, "fetched_at": now}

    def iv_history(self, symbol, limit=200):
        """Oldest->newest IV snapshots for a symbol (for percentile stats)."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT iv_pct, rv_pct, fetched_at FROM iv_snapshots "
                "WHERE symbol = ? ORDER BY id DESC LIMIT ?",
                (symbol.upper(), int(limit))).fetchall()
        return [dict(r) for r in reversed(rows)]

    def load_all_options(self):
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT symbol, payload_json, fetched_at FROM options_cache").fetchall()
        return {r["symbol"]: {**json.loads(r["payload_json"]),
                              "fetched_at": r["fetched_at"]} for r in rows}

    def save_options_chain(self, symbol, payload):
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO options_chain_cache "
                "(symbol, payload_json, fetched_at) VALUES (?, ?, ?)",
                (symbol.upper(), json.dumps(payload), now))
        return self.options_chain(symbol)

    def options_chain(self, symbol):
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json, fetched_at FROM options_chain_cache "
                "WHERE symbol = ?", (symbol.upper(),)).fetchone()
        if row is None:
            return None
        return {**json.loads(row[0]), "fetched_at": row[1]}

    def load_all_options_chains(self):
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT symbol, payload_json, fetched_at FROM options_chain_cache"
            ).fetchall()
        return {r["symbol"]: {**json.loads(r["payload_json"]),
                              "fetched_at": r["fetched_at"]} for r in rows}

    def save(self, symbol, row):
        now = datetime.now().isoformat(timespec="seconds")
        cols = ("market_cap", "pe_ratio", "dividend_yield", "target_mean",
                "target_high", "target_low", "recommendation_mean", "analyst_count",
                "return_on_equity_pct", "debt_to_equity", "revenue_growth_pct",
                "profit_growth_pct", "gross_margin_pct", "operating_margin_pct",
                "profit_margin_pct", "industry")
        with self._connect() as conn:
            conn.execute(
                f"INSERT OR REPLACE INTO fundamentals "
                f"(symbol, {', '.join(cols)}, fetched_at) "
                f"VALUES ({', '.join(['?'] * (len(cols) + 2))})",
                (symbol.upper(), *[row.get(c) for c in cols], now))
            for field in ("pe_ratio", "dividend_yield", "target_mean"):
                if row.get(field) is not None:
                    conn.execute(
                        "INSERT INTO fundamentals_history (symbol, field, value, fetched_at) "
                        "VALUES (?, ?, ?, ?)",
                        (symbol.upper(), field, float(row[field]), now))
        return self.load(symbol)

    def history_series(self, symbol, field):
        with self._connect() as conn:
            return [(r["fetched_at"], r["value"]) for r in conn.execute(
                "SELECT fetched_at, value FROM fundamentals_history "
                "WHERE symbol = ? AND field = ? ORDER BY id",
                (symbol.upper(), field))]

    def pe_percentile(self, symbol, current=None):
        series = self.history_series(symbol, "pe_ratio")
        vals = [v for _, v in series]
        if current is None:
            if not vals:
                return None
            current = vals[-1]
        if len(vals) < 3:
            return None
        return round(sum(1 for v in vals if v <= current) / len(vals) * 100, 1)
