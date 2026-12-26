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

SEGMENTS_TTL_SECONDS = 24 * 60 * 60


def _num_or_none(v):
    try:
        f = float(v)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def _normalise_segments(raw):
    """Normalise provider segment payloads (list/dict/DataFrame) into a stable
    list of {name, revenue, share_pct} sorted by revenue desc then name."""
    if raw is None:
        return []
    rows = []
    try:
        if hasattr(raw, "to_dict") and not isinstance(raw, (list, tuple, dict)):
            raw = raw.to_dict("records") if hasattr(raw, "index") else raw.to_dict()
    except Exception:
        return []
    if isinstance(raw, dict):
        items = []
        for k, v in raw.items():
            if isinstance(v, dict):
                items.append({"name": v.get("name", k), **v})
            else:
                items.append({"name": str(k), "revenue": v})
        raw = items
    if not isinstance(raw, (list, tuple)):
        return []
    for item in raw:
        if isinstance(item, dict):
            name = item.get("name") or item.get("segment") or item.get("label") \
                or item.get("index") or item.get("Segment")
            if name is None:
                continue
            # Accept common provider field aliases.
            revenue = _num_or_none(item.get("revenue", item.get("Revenue",
                                  item.get("total_revenue", item.get("value")))))
            share = _num_or_none(item.get("share_pct", item.get("share",
                                  item.get("percentage", item.get("pct")))))
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            name, revenue, share = item[0], _num_or_none(item[1]), None
        else:
            continue
        name = str(name).strip()
        if not name:
            continue
        rows.append({"name": name, "revenue": revenue, "share_pct": share})
    total = sum(r["revenue"] for r in rows if r["revenue"] is not None)
    for r in rows:
        if r["share_pct"] is None and r["revenue"] is not None and total > 0:
            r["share_pct"] = round(r["revenue"] / total * 100, 2)
        elif r["share_pct"] is not None:
            r["share_pct"] = round(r["share_pct"], 2)
        if r["revenue"] is not None:
            r["revenue"] = round(r["revenue"], 2)
    rows.sort(key=lambda r: (-(r["revenue"] if r["revenue"] is not None else float("-inf")),
                             r["name"]))
    return rows


def fetch_segments(symbol_currency):
    """Best-effort {symbol: [{name, revenue, share_pct}]} from Yahoo's
    segment revenue breakdown. Symbols/providers without segments are omitted."""
    import yfinance as yf  # lazy: only needed when refreshing

    from backend.realdata import yahoo_symbol

    out = {}
    for symbol, currency in (symbol_currency or {}).items():
        try:
            ticker = yf.Ticker(yahoo_symbol(symbol, currency))
            raw = None
            for attr in ("segments", "revenue_by_segment"):
                try:
                    raw = getattr(ticker, attr)
                except Exception:
                    raw = None
                if raw is not None:
                    break
            rows = _normalise_segments(raw)
            if rows:
                out[symbol.upper()] = rows
        except Exception:
            continue
    return out


def market_cap_band(market_cap):
    """Deterministic size band used to keep peer sets comparable."""
    cap = _num_or_none(market_cap)
    if cap is None or cap <= 0:
        return "unknown"
    if cap >= 200_000_000_000:
        return "mega"
    if cap >= 10_000_000_000:
        return "large"
    if cap >= 2_000_000_000:
        return "mid"
    if cap >= 300_000_000:
        return "small"
    return "micro"


PEER_COMPARISON_FIELDS = (
    ("pe_ratio", "P/E"),
    ("profit_margin_pct", "Margin %"),
    ("revenue_growth_pct", "Revenue growth %"),
    ("debt_to_equity", "Debt/Equity"),
    ("dividend_yield", "Dividend yield %"),
)


def fetch_fundamentals(symbol_currency):
    """{symbol: currency} -> {symbol: {market_cap, pe_ratio, dividend_yield}}.
    Symbols that fail are simply absent from the result."""
    import yfinance as yf  # lazy: only needed when refreshing

    from backend.realdata import yahoo_symbol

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
        def _f(key, info=info):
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
    fundamentals source - this only fills the industry label."""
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


def _fetch_statements(symbol_currency, income_attr="financials",
                      bs_attr="balance_sheet"):
    """Statement rows via Yahoo ticker attributes (annual or quarterly).
    {symbol: currency} -> {symbol: [{date, revenue, net_income, total_debt,
    cash, equity}]} ascending by fiscal date."""
    import yfinance as yf  # lazy

    from backend.realdata import yahoo_symbol

    def _num(v):
        try:
            f = float(v)
        except (TypeError, ValueError):
            return None
        return f if math.isfinite(f) else None

    def _pick(frame, labels):
        if frame is None:
            return {}
        idx = {str(i).strip().lower(): i for i in frame.index}
        out = {}
        for lab in labels:
            if lab.lower() in idx:
                row = frame.loc[idx[lab.lower()]]
                for col in frame.columns:
                    try:
                        d = col.date().isoformat() if hasattr(col, "date") else str(col)[:10]
                    except Exception:
                        continue
                    out[d] = _num(row[col] if hasattr(row, "iloc") is False else row.loc[col])
                return out
        return out

    out = {}
    for symbol, currency in symbol_currency.items():
        try:
            ticker = yf.Ticker(yahoo_symbol(symbol, currency))
            inc = _pick(getattr(ticker, income_attr, None),
                        ["Total Revenue", "Operating Revenue", "Revenue"])
            ni = _pick(getattr(ticker, income_attr, None), ["Net Income", "Net Income Applicable To Common Shares"])
            debt = _pick(getattr(ticker, bs_attr, None),
                         ["Total Debt", "Long Term Debt Plus Short Term Debt"])
            cash = _pick(getattr(ticker, bs_attr, None),
                         ["Cash And Cash Equivalents", "Cash", "Cash Cash Equivalents And Short Term Investments"])
            equity = _pick(getattr(ticker, bs_attr, None),
                           ["Stockholders Equity", "Total Stockholder Equity", "Common Stock Equity"])
        except Exception:
            continue
        dates = sorted(set(inc) | set(ni) | set(debt) | set(cash) | set(equity))
        rows = [{"date": d, "revenue": inc.get(d), "net_income": ni.get(d),
                 "total_debt": debt.get(d), "cash": cash.get(d),
                 "equity": equity.get(d)} for d in dates]
        rows = [r for r in rows if any(r[k] is not None for k in
                                       ("revenue", "net_income", "total_debt", "cash", "equity"))]
        if rows:
            out[symbol.upper()] = rows
    return out


def fetch_financials(symbol_currency):
    """Annual statements (~4-5 periods per symbol, Screener.in-style)."""
    return _fetch_statements(symbol_currency, "financials", "balance_sheet")


def fetch_quarterly_financials(symbol_currency):
    """Quarterly statements via Yahoo's quarterly income/balance-sheet
    frames (newer yfinance names them quarterly_income_stmt /
    quarterly_balance_sheet; fall back to the legacy aliases)."""
    return _fetch_statements(symbol_currency, "quarterly_income_stmt",
                             "quarterly_balance_sheet")


def _records(frame):
    if frame is None:
        return []
    try:
        return frame.to_dict("records")
    except Exception:
        return []


def _iso_date(v):
    if v is None:
        return None
    try:
        return v.date().isoformat() if hasattr(v, "date") else str(v)[:10]
    except Exception:
        return None


def _pick_field(record, needles, numeric=False):
    low = {str(k).lower(): k for k in record}
    for needle in needles:
        for lk, k in low.items():
            if needle in lk:
                v = record[k]
                if numeric:
                    try:
                        f = float(v)
                        return f if math.isfinite(f) else None
                    except (TypeError, ValueError):
                        continue
                return v
    return None


def fetch_insider_transactions(symbol_currency):
    """Insider trades via Yahoo (best-effort column mapping; Yahoo's
    insider_transactions schema varies by version/market).
    {symbol: currency} -> {symbol: [{date, insider, shares, value,
    transaction}]} latest first, cap 20."""
    import yfinance as yf  # lazy

    from backend.realdata import yahoo_symbol

    out = {}
    for symbol, currency in symbol_currency.items():
        try:
            frame = yf.Ticker(yahoo_symbol(symbol, currency)).insider_transactions
        except Exception:
            continue
        rows = []
        for rec in _records(frame):
            insider = _pick_field(rec, ["insider name", "insider", "name", "person"])
            txn = _pick_field(rec, ["transaction", "text", "type"])
            row = {
                "date": _iso_date(_pick_field(rec, ["date", "reported"])),
                "insider": str(insider)[:80] if insider else None,
                "shares": _pick_field(rec, ["shares", "quantity"], numeric=True),
                "value": _pick_field(rec, ["value", "amount"], numeric=True),
                "transaction": str(txn)[:120] if txn else None,
            }
            if any(v is not None for v in row.values()):
                rows.append(row)
        rows.sort(key=lambda r: r["date"] or "", reverse=True)
        if rows:
            out[symbol.upper()] = rows[:20]
    return out


def fetch_institutional_holders(symbol_currency):
    """Top institutional holders via Yahoo (best-effort).
    {symbol: currency} -> {symbol: [{holder, shares, pct_out, value,
    date_reported}]} largest first, cap 15."""
    import yfinance as yf  # lazy

    from backend.realdata import yahoo_symbol

    out = {}
    for symbol, currency in symbol_currency.items():
        try:
            frame = yf.Ticker(yahoo_symbol(symbol, currency)).institutional_holders
        except Exception:
            continue
        rows = []
        for rec in _records(frame):
            holder = _pick_field(rec, ["holder", "institution", "name"])
            row = {
                "holder": str(holder)[:80] if holder else None,
                "shares": _pick_field(rec, ["shares"], numeric=True),
                "pct_out": _pick_field(rec, ["% out", "pct out", "percent"], numeric=True),
                "value": _pick_field(rec, ["value"], numeric=True),
                "date_reported": _iso_date(_pick_field(rec, ["date reported", "date"])),
            }
            if row["holder"] is not None:
                rows.append(row)
        rows.sort(key=lambda r: -(r["shares"] or 0))
        if rows:
            out[symbol.upper()] = rows[:15]
    return out


def latest_statement_ratios(rows):
    """Latest-year ratios from statement rows (ascending): ROE %, D/E, revenue growth %."""
    rows = [r for r in (rows or []) if r]
    if not rows:
        return {}
    last = rows[-1]
    out = {}
    if last.get("net_income") is not None and last.get("equity"):
        out["return_on_equity_pct"] = round(last["net_income"] / last["equity"] * 100, 2)
    if last.get("total_debt") is not None and last.get("equity"):
        out["debt_to_equity"] = round(last["total_debt"] / last["equity"] * 100, 2)
    revs = [r["revenue"] for r in rows if r.get("revenue") is not None]
    if len(revs) >= 2 and revs[-2]:
        out["revenue_growth_pct"] = round((revs[-1] / revs[-2] - 1) * 100, 2)
    return out


def fetch_shareholding(symbol_currency):
    """Best-effort NSE shareholding pattern (latest quarters):
    [{quarter, promoter_pct, fii_pct, dii_pct, public_pct}]."""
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

    def _pct(v):
        try:
            return round(float(v), 2)
        except (TypeError, ValueError):
            return None

    for symbol, currency in (symbol_currency or {}).items():
        if currency != "INR":
            continue
        try:
            resp = sess.get("https://www.nseindia.com/api/corporates-shareholding",
                            params={"symbol": symbol.upper()}, timeout=8)
            if resp.status_code != 200:
                continue
            data = resp.json() or {}
            quarters = []
            rows = data.get("shareholdingPattern") or data.get("data") or []
            if isinstance(rows, dict):
                rows = list(rows.values())
            for entry in rows if isinstance(rows, list) else []:
                if not isinstance(entry, dict):
                    continue
                q = str(entry.get("quarter") or entry.get("date") or "")[:10]
                vals = entry.get("shareHolding") or entry.get("breakup") or entry
                def _find(*keys, vals=vals):
                    if isinstance(vals, dict):
                        for k in keys:
                            if k in vals:
                                return _pct(vals[k])
                    return None
                prow = {"quarter": q,
                        "promoter_pct": _find("Promoter", "Promoter & Promoter Group"),
                        "fii_pct": _find("FII", "Foreign", "Foreign Portfolio Investors"),
                        "dii_pct": _find("DII", "Domestic", "Domestic Institutional Investors"),
                        "public_pct": _find("Public", "Others", "Non Promoter-Non Public")}
                if q and any(prow[k] is not None for k in ("promoter_pct", "fii_pct", "dii_pct", "public_pct")):
                    quarters.append(prow)
            if quarters:
                out[symbol.upper()] = sorted(quarters, key=lambda r: r["quarter"])
        except Exception:
            continue
    return out


def fetch_fii_dii(days=30):
    """Recent FII/DII daily net flows from NSE (best-effort).
    Returns [{date, fii_net, dii_net}] ascending over the last `days` rows."""
    try:
        import requests
    except Exception:
        return []
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                             "AppleWebKit/537.36 (KHTML, like Gecko) "
                             "Chrome/124.0 Safari/537.36",
               "Accept-Language": "en-US,en;q=0.9"}
    sess = requests.Session()
    sess.headers.update(headers)
    try:
        sess.get("https://www.nseindia.com/", timeout=6)
        data = None
        for url in ("https://www.nseindia.com/api/fiidiiTDTrade",
                    "https://www.nseindia.com/api/fiidiiTrade"):
            try:
                resp = sess.get(url, timeout=8)
                if resp.status_code == 200:
                    data = resp.json()
                    break
            except Exception:
                continue
        if not isinstance(data, list):
            return []

        def _f(v):
            try:
                return round(float(str(v).replace(",", "")), 2)
            except (TypeError, ValueError):
                return None

        by_date = {}
        for row in data:
            if not isinstance(row, dict):
                continue
            d = str(row.get("date") or "")[:10]
            cat = str(row.get("category") or "").upper()
            net = _f(row.get("netValue", row.get("net")))
            if not d or net is None:
                continue
            rec = by_date.setdefault(d, {"date": d, "fii_net": None, "dii_net": None})
            if cat.startswith("FII") or cat.startswith("FPI"):
                rec["fii_net"] = net
            elif cat.startswith("DII"):
                rec["dii_net"] = net
        rows = [by_date[d] for d in sorted(by_date)]
        return rows[-max(1, int(days)):]
    except Exception:
        return []


_POS_WORDS = ("beat", "beats", "surge", "soar", "upgrade", "raises", "raise",
              "??", "profit", "growth", "record", "strong", "bullish", "outperform")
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

    from backend.realdata import yahoo_symbol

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

    from backend.realdata import yahoo_symbol

    out = {}
    for symbol, currency in symbol_currency.items():
        try:
            ticker = yf.Ticker(yahoo_symbol(symbol, currency))
            expiries = list(ticker.options or [])
            if not expiries:
                continue
            expiry = expiries[0]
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

            def _for_expiry(exp, ticker=ticker, price=price):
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


def black_scholes_greeks_legacy(spot, strike, days, sigma, is_call):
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


def fetch_index_options_chain(name, expiry=None):
    """Options chain for an index (NIFTY/BANKNIFTY/SENSEX/SPX/...).
    Returns {} when the name is unknown or the provider lists no options
    (best-effort: Yahoo index options are incomplete for some indices)."""
    from backend.realdata import INDEX_OPTIONS

    spec = INDEX_OPTIONS.get((name or "").upper())
    if not spec:
        return {}
    return fetch_options_chain({name.upper(): spec["currency"]}, expiry=expiry)


def fetch_options_chain(symbol_currency, expiry=None):
    """Full (near-ATM) call/put chains for the nearest expiry (or given).
    {symbol: currency} -> {symbol: {expiry, expiries, current_price,
    calls: [...], puts: [...]}} with strikes within �15% of spot."""
    import yfinance as yf  # lazy

    from backend.realdata import yahoo_symbol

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

            def _rows(df, is_call, price=price, days=days):
                rows = []
                for _, r in df.iterrows():
                    strike = float(r["strike"])
                    if abs(strike / price - 1) > 0.15:
                        continue
                    iv = float(r.get("impliedVolatility") or 0)
                    greeks = black_scholes_greeks_legacy(price, strike, days, iv, is_call)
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

    from backend.realdata import yahoo_symbol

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

    from backend.realdata import yahoo_symbol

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


def fetch_corporate_actions(symbol_currency):
    """{symbol: currency} -> {symbol: {dividends: [{date, amount}],
    splits: [{date, ratio}]}} - full paid-dividend and split history
    from Yahoo (ascending by date). Symbols with neither are absent."""
    import yfinance as yf  # lazy: only needed when refreshing

    from backend.realdata import yahoo_symbol

    def _series(frame):
        rows = []
        try:
            items = list(frame.items())  # pandas Series of date -> value
        except Exception:
            return rows
        for idx, val in items:
            try:
                d = idx.date().isoformat() if hasattr(idx, "date") else str(idx)[:10]
                v = float(val)
            except Exception:
                continue
            if math.isfinite(v):
                rows.append((d, v))
        return sorted(rows)

    out = {}
    for symbol, currency in symbol_currency.items():
        try:
            ticker = yf.Ticker(yahoo_symbol(symbol, currency))
            divs = _series(ticker.dividends)
            splits = _series(ticker.splits)
        except Exception:
            continue
        if divs or splits:
            out[symbol.upper()] = {
                "dividends": [{"date": d, "amount": v} for d, v in divs],
                "splits": [{"date": d, "ratio": v} for d, v in splits],
            }
    return out


def fetch_earnings_history(symbol_currency):
    """{symbol: currency} -> {symbol: [all earnings dates ISO, ascending]}."""
    import yfinance as yf  # lazy: only needed when refreshing

    from backend.realdata import yahoo_symbol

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

    from backend.realdata import yahoo_symbol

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
                "PRIMARY KEY (symbol, date));"
                "CREATE TABLE IF NOT EXISTS financials_cache ("
                "symbol TEXT NOT NULL, date TEXT NOT NULL, revenue REAL, "
                "net_income REAL, total_debt REAL, cash REAL, equity REAL, "
                "PRIMARY KEY (symbol, date));"
                "CREATE TABLE IF NOT EXISTS shareholding_cache ("
                "symbol TEXT NOT NULL, quarter TEXT NOT NULL, promoter_pct REAL, "
                "fii_pct REAL, dii_pct REAL, public_pct REAL, "
                "PRIMARY KEY (symbol, quarter));"
                "CREATE TABLE IF NOT EXISTS fundamentals_segments ("
                "symbol TEXT PRIMARY KEY, segments_json TEXT, "
                "fetched_at TEXT NOT NULL);"
                "CREATE TABLE IF NOT EXISTS corp_actions_cache ("
                "symbol TEXT PRIMARY KEY, payload_json TEXT, "
                "fetched_at TEXT NOT NULL);"
                "CREATE TABLE IF NOT EXISTS quarterly_financials_cache ("
                "symbol TEXT NOT NULL, date TEXT NOT NULL, revenue REAL, "
                "net_income REAL, total_debt REAL, cash REAL, equity REAL, "
                "PRIMARY KEY (symbol, date));"
                "CREATE TABLE IF NOT EXISTS insider_cache ("
                "symbol TEXT PRIMARY KEY, payload_json TEXT, "
                "fetched_at TEXT NOT NULL);"
                "CREATE TABLE IF NOT EXISTS holders_cache ("
                "symbol TEXT PRIMARY KEY, payload_json TEXT, "
                "fetched_at TEXT NOT NULL);"
                "CREATE TABLE IF NOT EXISTS oi_snapshots ("
                "symbol TEXT NOT NULL, expiry TEXT NOT NULL, strike REAL NOT NULL, "
                "kind TEXT NOT NULL, open_interest INTEGER NOT NULL, "
                "fetched_at TEXT NOT NULL, "
                "PRIMARY KEY (symbol, expiry, strike, kind, fetched_at));")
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

    def save_financials(self, symbol, rows):
        with self._connect() as conn:
            conn.executemany(
                "INSERT OR REPLACE INTO financials_cache "
                "(symbol, date, revenue, net_income, total_debt, cash, equity) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(symbol.upper(), r["date"], r.get("revenue"), r.get("net_income"),
                  r.get("total_debt"), r.get("cash"), r.get("equity")) for r in rows or []])
        return self.financials(symbol)

    def financials(self, symbol):
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT date, revenue, net_income, total_debt, cash, equity "
                "FROM financials_cache WHERE symbol = ? ORDER BY date",
                (symbol.upper(),))]

    def save_shareholding(self, symbol, rows):
        with self._connect() as conn:
            conn.executemany(
                "INSERT OR REPLACE INTO shareholding_cache "
                "(symbol, quarter, promoter_pct, fii_pct, dii_pct, public_pct) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                [(symbol.upper(), r["quarter"], r.get("promoter_pct"),
                  r.get("fii_pct"), r.get("dii_pct"), r.get("public_pct"))
                 for r in rows or []])
        return self.shareholding(symbol)

    def shareholding(self, symbol):
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT quarter, promoter_pct, fii_pct, dii_pct, public_pct "
                "FROM shareholding_cache WHERE symbol = ? ORDER BY quarter",
                (symbol.upper(),))]

    # -- corporate actions (dividend + split history) ------------------------
    def save_corp_actions(self, symbol, payload):
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO corp_actions_cache "
                "(symbol, payload_json, fetched_at) VALUES (?, ?, ?)",
                (symbol.upper(), json.dumps(payload or {}), now))
        return self.corp_actions(symbol)

    def corp_actions(self, symbol):
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json, fetched_at FROM corp_actions_cache "
                "WHERE symbol = ?", (symbol.upper(),)).fetchone()
        if not row:
            return None
        try:
            payload = json.loads(row["payload_json"]) or {}
        except (TypeError, ValueError):
            payload = {}
        return {"dividends": payload.get("dividends") or [],
                "splits": payload.get("splits") or [],
                "fetched_at": row["fetched_at"]}

    # -- quarterly financials ------------------------------------------------
    def save_quarterly_financials(self, symbol, rows):
        with self._connect() as conn:
            conn.executemany(
                "INSERT OR REPLACE INTO quarterly_financials_cache "
                "(symbol, date, revenue, net_income, total_debt, cash, equity) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(symbol.upper(), r["date"], r.get("revenue"), r.get("net_income"),
                  r.get("total_debt"), r.get("cash"), r.get("equity")) for r in rows or []])
        return self.quarterly_financials(symbol)

    def quarterly_financials(self, symbol):
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT date, revenue, net_income, total_debt, cash, equity "
                "FROM quarterly_financials_cache WHERE symbol = ? ORDER BY date",
                (symbol.upper(),))]

    # -- insider transactions / institutional holders (payload caches) -------
    def _save_payload(self, table, symbol, payload):
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            conn.execute(
                f"INSERT OR REPLACE INTO {table} "
                "(symbol, payload_json, fetched_at) VALUES (?, ?, ?)",
                (symbol.upper(), json.dumps(payload or {}), now))

    def _load_payload(self, table, symbol, key):
        with self._connect() as conn:
            row = conn.execute(
                f"SELECT payload_json, fetched_at FROM {table} "
                "WHERE symbol = ?", (symbol.upper(),)).fetchone()
        if not row:
            return None
        try:
            payload = json.loads(row["payload_json"]) or {}
        except (TypeError, ValueError):
            payload = {}
        return {key: payload.get(key) or [], "fetched_at": row["fetched_at"]}

    def save_insider(self, symbol, rows):
        self._save_payload("insider_cache", symbol, {"transactions": rows or []})
        return self.insider(symbol)

    def insider(self, symbol):
        return self._load_payload("insider_cache", symbol, "transactions")

    def save_holders(self, symbol, rows):
        self._save_payload("holders_cache", symbol, {"holders": rows or []})
        return self.holders(symbol)

    def holders(self, symbol):
        return self._load_payload("holders_cache", symbol, "holders")

    # -- segment revenue breakdown (TTL cache) ------------------------------
    def save_segments(self, symbol, rows, fetched_at=None):
        stamp = fetched_at or datetime.now().isoformat(timespec="seconds")
        clean = _normalise_segments(rows or [])
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO fundamentals_segments "
                "(symbol, segments_json, fetched_at) VALUES (?, ?, ?)",
                (symbol.upper(), json.dumps(clean), stamp))
        return self.segments(symbol, max_age_seconds=None)

    def segments(self, symbol, max_age_seconds=SEGMENTS_TTL_SECONDS, now=None):
        with self._connect() as conn:
            row = conn.execute(
                "SELECT segments_json, fetched_at FROM fundamentals_segments "
                "WHERE symbol = ?", (symbol.upper(),)).fetchone()
        if not row:
            return None
        if max_age_seconds is not None:
            try:
                fetched = datetime.fromisoformat(row["fetched_at"])
            except (TypeError, ValueError):
                return None
            ref = now or datetime.now()
            if ref.tzinfo is not None and fetched.tzinfo is None:
                ref = ref.replace(tzinfo=None)
            if fetched.tzinfo is not None and ref.tzinfo is None:
                fetched = fetched.replace(tzinfo=None)
            if (ref - fetched).total_seconds() > max_age_seconds:
                return None
        try:
            rows = json.loads(row["segments_json"]) or []
        except (TypeError, ValueError):
            rows = []
        return {"segments": rows if isinstance(rows, list) else [],
                "fetched_at": row["fetched_at"]}

    # -- open-interest snapshots (change tracking) ---------------------------
    def save_oi_snapshot(self, symbol, chain_row):
        """Record one chain fetch's OI rows as a timestamped batch."""
        if not chain_row or not chain_row.get("expiry"):
            return
        now = datetime.now().isoformat(timespec="seconds")
        rows = []
        for kind, key in (("call", "calls"), ("put", "puts")):
            for r in chain_row.get(key) or []:
                try:
                    rows.append((symbol.upper(), str(chain_row["expiry"]),
                                 float(r["strike"]), kind,
                                 int(r.get("open_interest") or 0), now))
                except (KeyError, TypeError, ValueError):
                    continue
        if rows:
            with self._connect() as conn:
                conn.executemany(
                    "INSERT OR REPLACE INTO oi_snapshots "
                    "(symbol, expiry, strike, kind, open_interest, fetched_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)", rows)

    def oi_changes(self, symbol, expiry=None):
        """Diff latest vs previous OI batch for an expiry (latest expiry
        by default). Returns (expiry_or_None, changes) with changes sorted
        by absolute change desc: {strike, kind, open_interest,
        prev_open_interest, change, change_pct}."""
        with self._connect() as conn:
            got = [r[0] for r in conn.execute(
                "SELECT DISTINCT fetched_at FROM oi_snapshots "
                "WHERE symbol = ? ORDER BY fetched_at DESC LIMIT 2",
                (symbol.upper(),))]
            if len(got) < 2:
                return None, []
            latest_ts, prev_ts = got
            if expiry:
                exp = str(expiry)
            else:
                row = conn.execute(
                    "SELECT expiry FROM oi_snapshots WHERE symbol = ? "
                    "AND fetched_at = ? LIMIT 1", (symbol.upper(), latest_ts)).fetchone()
                if not row:
                    return None, []
                exp = row[0]
            cur = {(r[0], r[1]): r[2] for r in conn.execute(
                "SELECT strike, kind, open_interest FROM oi_snapshots "
                "WHERE symbol = ? AND expiry = ? AND fetched_at = ?",
                (symbol.upper(), exp, latest_ts))}
            prev = {(r[0], r[1]): r[2] for r in conn.execute(
                "SELECT strike, kind, open_interest FROM oi_snapshots "
                "WHERE symbol = ? AND expiry = ? AND fetched_at = ?",
                (symbol.upper(), exp, prev_ts))}
        changes = []
        for key in set(cur) | set(prev):
            now_oi = cur.get(key, 0)
            prev_oi = prev.get(key, 0)
            if now_oi == prev_oi:
                continue
            changes.append({
                "strike": key[0], "kind": key[1],
                "open_interest": now_oi, "prev_open_interest": prev_oi,
                "change": now_oi - prev_oi,
                "change_pct": (round((now_oi - prev_oi) / prev_oi * 100, 1)
                               if prev_oi else None),
            })
        changes.sort(key=lambda c: -abs(c["change"]))
        return exp, changes

    def oi_history(self, symbol, days=30, expiry=None):
        """Return per-snapshot OI totals, PCR, max pain, and per-strike OI series."""
        from datetime import timedelta
        sym = symbol.upper()
        cutoff = (datetime.now() - timedelta(days=int(days))).isoformat(timespec="seconds") if days else ""
        with self._connect() as conn:
            if expiry:
                exp = str(expiry)
            else:
                row = conn.execute(
                    "SELECT expiry FROM oi_snapshots WHERE symbol = ? "
                    "ORDER BY fetched_at DESC LIMIT 1", (sym,)).fetchone()
                if not row:
                    return {"symbol": sym, "days": days, "expiry": None, "snapshots": [], "strikes": []}
                exp = row[0]
            sql = ("SELECT fetched_at, strike, kind, open_interest FROM oi_snapshots "
                   "WHERE symbol = ? AND expiry = ?")
            params = [sym, exp]
            if cutoff:
                sql += " AND fetched_at >= ?"
                params.append(cutoff)
            sql += " ORDER BY fetched_at ASC, strike ASC"
            rows = conn.execute(sql, params).fetchall()

        by_ts = {}
        all_strikes = set()
        for ts, strike, kind, oi in rows:
            s_val = float(strike)
            all_strikes.add(s_val)
            b = by_ts.setdefault(ts, {"calls": {}, "puts": {}})
            if kind == "call":
                b["calls"][s_val] = int(oi or 0)
            elif kind == "put":
                b["puts"][s_val] = int(oi or 0)

        snapshots = []
        for ts in sorted(by_ts):
            calls_d = by_ts[ts]["calls"]
            puts_d = by_ts[ts]["puts"]
            call_oi = sum(calls_d.values())
            put_oi = sum(puts_d.values())
            pcr = round(put_oi / call_oi, 3) if call_oi > 0 else None
            calls_list = [{"strike": k, "open_interest": v} for k, v in calls_d.items()]
            puts_list = [{"strike": k, "open_interest": v} for k, v in puts_d.items()]
            mp = max_pain_strike(calls_list, puts_list)
            snapshots.append({
                "fetched_at": ts,
                "call_oi": call_oi,
                "put_oi": put_oi,
                "pcr": pcr,
                "max_pain": mp,
                "by_strike": {
                    str(k): {"call": calls_d.get(k, 0), "put": puts_d.get(k, 0)}
                    for k in sorted(all_strikes)
                },
            })
        return {
            "symbol": sym,
            "days": days,
            "expiry": exp,
            "strikes": sorted(all_strikes),
            "snapshots": snapshots,
        }

    def latest_oi_batch(self, symbol):
        """(expiry, fetched_at) of the newest OI snapshot, or (None, None)."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT expiry, fetched_at FROM oi_snapshots WHERE symbol = ? "
                "ORDER BY fetched_at DESC LIMIT 1", (symbol.upper(),)).fetchone()
        return (row[0], row[1]) if row else (None, None)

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


def peer_comparison(symbol, universe_meta, fundamentals_map, limit=5):
    """Deterministic peer set from sector + market-cap band (same currency is
    intentionally not required; size band keeps mega-caps comparable to peers
    in the same sector). Missing metrics degrade per-row to None."""
    sym = symbol.upper()
    target = universe_meta.get(sym) or {}
    target_f = fundamentals_map.get(sym) or {}
    sector = target.get("sector")
    country = target.get("country")
    target_cap = target.get("market_cap")
    if target_cap is None:
        target_cap = target_f.get("market_cap")
    target_band = market_cap_band(target_cap)
    peers = []
    for s in sorted(universe_meta):
        if s == sym:
            continue
        m = universe_meta.get(s) or {}
        if not sector or m.get("sector") != sector:
            continue
        cap = m.get("market_cap")
        if cap is None:
            cap = (fundamentals_map.get(s) or {}).get("market_cap")
        if market_cap_band(cap) != target_band:
            continue
        peers.append(s)
    peers = peers[:max(0, int(limit))]
    rows = []
    for s in [sym] + peers:
        f = fundamentals_map.get(s) or {}
        m = universe_meta.get(s) or {}
        cap = m.get("market_cap")
        if cap is None:
            cap = f.get("market_cap")
        rows.append({
            "symbol": s,
            "is_target": s == sym,
            "market_cap": _num_or_none(cap),
            "market_cap_band": market_cap_band(cap),
            "pe_ratio": f.get("pe_ratio"),
            "pb_ratio": f.get("pb_ratio"),
            "roe_pct": f.get("roe_pct", f.get("return_on_equity_pct")),
            "profit_margin_pct": f.get("profit_margin_pct",
                                       f.get("net_margin_pct")),
            "revenue_growth_pct": f.get("revenue_growth_pct"),
            "debt_to_equity": f.get("debt_to_equity"),
            "dividend_yield": f.get("dividend_yield"),
        })
    return {"symbol": sym, "sector": sector, "country": country,
            "market_cap_band": target_band,
            "fields": [{"key": k, "label": label}
                       for k, label in PEER_COMPARISON_FIELDS],
            "peers": rows}
def _norm_cdf(x):
    import math
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _norm_pdf(x):
    import math
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def black_scholes_greeks(S, K, T, r, sigma, kind="call"):
    """Exact Black-Scholes price and Greeks (delta, gamma, theta/yr, vega/100%)."""
    import math
    if T <= 0 or sigma <= 0 or S <= 0 or K <= 0:
        intrinsic = max(0.0, S - K) if kind == "call" else max(0.0, K - S)
        return {"price": intrinsic, "delta": 0.0, "gamma": 0.0, "theta": 0.0, "vega": 0.0}
    sqT = math.sqrt(T)
    d1 = (math.log(S / K) + (r + 0.5 * sigma * sigma) * T) / (sigma * sqT)
    d2 = d1 - sigma * sqT
    nd1 = _norm_pdf(d1)
    disc = math.exp(-r * T)
    if kind == "call":
        price = S * _norm_cdf(d1) - K * disc * _norm_cdf(d2)
        delta = _norm_cdf(d1)
        theta = -(S * nd1 * sigma) / (2.0 * sqT) - r * K * disc * _norm_cdf(d2)
    else:
        price = K * disc * _norm_cdf(-d2) - S * _norm_cdf(-d1)
        delta = _norm_cdf(d1) - 1.0
        theta = -(S * nd1 * sigma) / (2.0 * sqT) + r * K * disc * _norm_cdf(-d2)
    gamma = nd1 / (S * sigma * sqT)
    vega = S * nd1 * sqT
    return {"price": price, "delta": delta, "gamma": gamma, "theta": theta, "vega": vega}


def iv_rank(current_iv, iv_history):
    """IV Rank (0..100) over iv_history; returns None if range is 0 or empty."""
    vals = [float(v) for v in (iv_history or []) if v is not None]
    if not vals:
        return None
    lo, hi = min(vals), max(vals)
    if hi <= lo:
        return None
    return round(max(0.0, min(100.0, (float(current_iv) - lo) / (hi - lo) * 100.0)), 2)


def iv_percentile(current_iv, iv_history):
    """Percent of historical IV observations at or below ``current_iv``."""
    vals = [float(v) for v in (iv_history or []) if v is not None]
    if not vals:
        return None
    return round(sum(1 for v in vals if v <= float(current_iv)) / len(vals) * 100.0, 2)


def implied_volatility(price, S, K, T, r, kind="call", tol=1e-6, max_iter=100):
    """Solve Black-Scholes IV by bounded bisection on [1e-4, 5.0].

    Returns None (never NaN) when the price has no time value, violates
    arbitrage bounds, or the solver does not converge.
    """
    import math
    price, S, K, T, r = (float(price), float(S), float(K), float(T), float(r))
    if not all(math.isfinite(v) for v in (price, S, K, T, r)):
        return None
    if price <= 0 or S <= 0 or K <= 0 or T <= 0:
        return None
    disc = math.exp(-r * T)
    intrinsic = max(0.0, S - K * disc) if kind == "call" else max(0.0, K * disc - S)
    if price <= intrinsic + 1e-12:
        return None

    def diff(sigma):
        return black_scholes_greeks(S, K, T, r, sigma, kind)["price"] - price

    lo, hi = 1e-4, 5.0
    d_lo, d_hi = diff(lo), diff(hi)
    if d_lo * d_hi > 0:
        return None
    mid = (lo + hi) / 2.0
    for _ in range(int(max_iter)):
        mid = (lo + hi) / 2.0
        d_mid = diff(mid)
        if abs(d_mid) < tol:
            return mid
        if d_lo * d_mid <= 0:
            hi, d_hi = mid, d_mid
        else:
            lo, d_lo = mid, d_mid
    return mid if abs(diff(mid)) < 1e-4 else None


def _finite_or_none(value):
    import math
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def option_mid_price(row):
    """Bid/ask midpoint when both sides are quoted, else last price, else None."""
    bid = _finite_or_none(row.get("bid"))
    ask = _finite_or_none(row.get("ask"))
    if bid and ask and bid > 0 and ask > 0:
        return round((bid + ask) / 2.0, 4)
    return _finite_or_none(row.get("last_price"))


def options_analytics(rows, spot, T, r=0.0, kind="call", iv_history=None):
    """Per-strike IV/Greeks plus ATM IV, skew and IV rank/percentile.

    Illiquid strikes (no usable price or no IV convergence) keep None fields
    and are excluded from ATM/skew; nothing is ever NaN.
    """
    import math
    spot = _finite_or_none(spot) or 0.0
    out = []
    for row in rows or []:
        strike = _finite_or_none(row.get("strike"))
        price = option_mid_price(row)
        iv = (implied_volatility(price, spot, strike, T, r, kind)
              if strike and price else None)
        greeks = (black_scholes_greeks(spot, strike, T, r, iv, kind)
                  if iv is not None else None)
        def clean(v, nd=4):
            return round(v, nd) if v is not None and math.isfinite(v) else None
        out.append({
            "strike": strike,
            "mid_price": price,
            "iv_pct": clean(iv * 100.0, 2) if iv is not None else None,
            "delta": clean(greeks["delta"]) if greeks else None,
            "gamma": clean(greeks["gamma"], 6) if greeks else None,
            "theta": clean(greeks["theta"]) if greeks else None,
            "vega": clean(greeks["vega"]) if greeks else None,
        })
    valid = [o for o in out if o["iv_pct"] is not None]
    atm_iv = None
    if valid and spot:
        atm = min(valid, key=lambda o: abs(o["strike"] - spot))
        atm_iv = atm["iv_pct"]
    skew = None
    if len(valid) >= 2 and spot:
        xs = [math.log(o["strike"] / spot) for o in valid]
        ys = [o["iv_pct"] for o in valid]
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        var = sum((x - mx) ** 2 for x in xs)
        if var:
            # IV percentage-point change per 10% higher strike.
            skew = round(sum((x - mx) * (y - my) for x, y in zip(xs, ys))
                         / var * math.log(1.1), 2)
    history = [h.get("iv_pct") if isinstance(h, dict) else h
               for h in (iv_history or [])]
    history = [float(v) for v in history if v is not None]
    return {
        "spot": round(spot, 4),
        "days_to_expiry": round(float(T) * 365.0, 1) if T else None,
        "kind": kind,
        "rows": out,
        "liquid_strikes": len(valid),
        "atm_iv_pct": atm_iv,
        "skew_10pct": skew,
        "iv_rank": iv_rank(atm_iv, history) if atm_iv is not None else None,
        "iv_percentile": (iv_percentile(atm_iv, history)
                          if atm_iv is not None else None),
        "iv_history_count": len(history),
    }

