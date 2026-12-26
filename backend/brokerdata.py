"""BYOK (bring-your-own-key) broker market data.

Users plug in their own broker API credentials; quotes are fetched with
the user's entitlement, so no exchange redistribution licence is needed
by this app. Credentials are encrypted at rest (Fernet, key derived from
the app secret) and never returned by the API (masked only).

Providers:
  zerodha  Kite Connect REST quote (api_key + daily access_token)
  upstox   market-quote API (Bearer access_token)
  dhan     marketfeed LTP (access_token + client_id + security ids;
           Dhan identifies instruments by security id, which the user
           supplies as a JSON map in their credentials)
  alpaca   data API latest trade (key id + secret)
"""
import base64
import hashlib
import math
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo


class BrokerError(Exception):
    pass


class BrokerInputError(BrokerError):
    pass


class BrokerAuthError(BrokerError):
    pass


UPSTOX_INDEX_KEYS = {
    "NIFTY": "NSE_INDEX|Nifty 50", "NIFTY 50": "NSE_INDEX|Nifty 50",
    "BANKNIFTY": "NSE_INDEX|Nifty Bank", "FINNIFTY": "NSE_INDEX|Nifty Fin Service",
    "SENSEX": "BSE_INDEX|SENSEX", "INDIAVIX": "NSE_INDEX|India VIX",
}


def upstox_token_expiry(now=None):
    """Regular access tokens expire at the next 03:30 India time."""
    tz = ZoneInfo("Asia/Kolkata")
    now = (now or datetime.now(tz)).astimezone(tz)
    cutoff = now.replace(hour=3, minute=30, second=0, microsecond=0)
    return (cutoff if now < cutoff else cutoff + timedelta(days=1)).isoformat()


def _upstox_key(key):
    if not isinstance(key, str) or not re.fullmatch(
            r"[A-Z][A-Z0-9_]{1,20}\|[A-Za-z0-9][A-Za-z0-9 ._&-]{0,100}", key):
        raise BrokerInputError("upstox: invalid instrument key")
    return key


def _upstox_date(value):
    try:
        if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise ValueError
        return date.fromisoformat(value)
    except ValueError as exc:
        raise BrokerInputError("upstox: date must be YYYY-MM-DD") from exc


def resolve_upstox_key(symbol, creds, currency="INR", transport=None):
    """Resolve an exact NSE equity or known Indian index; never guess an ISIN."""
    _require_creds("upstox", creds, "access_token")
    if not isinstance(symbol, str) or not symbol.strip():
        raise BrokerInputError("upstox: instrument or symbol is required")
    symbol = symbol.strip()
    if "|" in symbol:
        return _upstox_key(symbol)
    if currency != "INR":
        raise BrokerInputError("upstox: only Indian instruments supported here")
    if symbol.upper() in UPSTOX_INDEX_KEYS:
        return UPSTOX_INDEX_KEYS[symbol.upper()]
    if len(symbol) > 50:
        raise BrokerInputError("upstox: symbol too long")
    symbol = symbol.upper()
    keys = set()
    for page in range(1, 6):
        payload = _upstox_request("/v2/instruments/search", creds["access_token"],
                                  params={"query": symbol, "exchanges": "NSE",
                                          "segments": "EQ", "records": 30,
                                          "page_number": page}, transport=transport)
        for row in payload.get("data") or []:
            if (row.get("segment") == "NSE_EQ" and
                    row.get("trading_symbol", "").upper() == symbol and
                    row.get("instrument_key", "").startswith("NSE_EQ|")):
                keys.add(_upstox_key(row["instrument_key"]))
        total = ((payload.get("meta_data") or {}).get("page") or {}).get("total_pages", 1)
        if page >= total:
            break
    else:
        raise BrokerInputError("upstox: too many instrument matches; supply instrument_key")
    if len(keys) != 1:
        raise BrokerInputError("upstox: no unique NSE instrument for symbol; supply instrument_key")
    return keys.pop()



PROVIDERS = ("zerodha", "upstox", "dhan", "alpaca")
DEFAULT_TEST_SYMBOL = {"zerodha": "RELIANCE", "upstox": "RELIANCE",
                       "dhan": "RELIANCE", "alpaca": "AAPL"}


def upstox_authorization_url(client_id, redirect_uri, state):
    """Build the server-owned Upstox OAuth authorization URL."""
    from urllib.parse import urlencode
    if not client_id or not redirect_uri or not state:
        raise BrokerError("upstox: OAuth configuration is incomplete")
    return "https://api.upstox.com/v2/login/authorization/dialog?" + urlencode({
        "response_type": "code", "client_id": client_id,
        "redirect_uri": redirect_uri, "state": state,
    })


def exchange_upstox_code(code, client_id, client_secret, redirect_uri,
                        transport=None):
    """Exchange a single-use OAuth code without exposing the client secret."""
    if not code or not client_id or not client_secret or not redirect_uri:
        raise BrokerError("upstox: OAuth configuration is incomplete")
    transport = transport or _requests_transport
    status, data = transport(
        "POST", "https://api.upstox.com/v2/login/authorization/token",
        headers={"Accept": "application/json",
                 "Content-Type": "application/x-www-form-urlencoded"},
        form_body={"code": code, "client_id": client_id,
                   "client_secret": client_secret,
                   "redirect_uri": redirect_uri,
                   "grant_type": "authorization_code"})
    if status != 200 or not isinstance(data, dict) or not isinstance(data.get("access_token"), str) or not data["access_token"]:
        raise BrokerError("upstox: token exchange failed")
    return data


def _fernet(secret):
    from cryptography.fernet import Fernet

    key = base64.urlsafe_b64encode(hashlib.sha256(str(secret).encode()).digest())
    return Fernet(key)


def encrypt_secret(plaintext, secret):
    if plaintext is None:
        return None
    return _fernet(secret).encrypt(str(plaintext).encode()).decode()


def decrypt_secret(ciphertext, secret):
    if not ciphertext:
        return None
    try:
        return _fernet(secret).decrypt(str(ciphertext).encode()).decode()
    except Exception:
        return None


def mask(value):
    if not value:
        return None
    v = str(value)
    return (v[:3] + "" + v[-2:]) if len(v) > 6 else ""


def _requests_transport(method, url, headers=None, params=None, json_body=None,
                        form_body=None, timeout=10):
    import requests

    try:
        if method == "GET":
            resp = requests.get(url, headers=headers, params=params, timeout=timeout)
        else:
            resp = requests.post(url, headers=headers,
                                 data=form_body if form_body is not None else None,
                                 json=json_body if form_body is None else None,
                                 timeout=timeout)
    except requests.RequestException:
        raise BrokerError("Broker network request failed") from None
    try:
        parsed = resp.json()
    except ValueError:
        parsed = None
    return resp.status_code, parsed


def _require_creds(provider, creds, *fields):
    missing = [f for f in fields if not (creds or {}).get(f)]
    if missing:
        raise BrokerError(f"{provider}: missing credential(s): {', '.join(missing)}")


def fetch_quote(provider, symbol, creds, currency="INR", transport=None):
    """Latest traded price for `symbol` from the user's broker account.
    creds: {api_key, access_token, client_id, security_ids(dict)}.
    Returns {symbol, provider, price}. Raises BrokerError on any failure."""
    provider = (provider or "").lower()
    original_symbol = symbol or ""
    symbol = original_symbol.upper()
    transport = transport or _requests_transport
    creds = creds or {}

    def _call(method, url, **kw):
        status, parsed = transport(method, url, **kw)
        if status != 200:
            raise BrokerError(f"{provider} HTTP {status}")
        return parsed or {}

    if provider == "zerodha":
        _require_creds(provider, creds, "api_key", "access_token")
        exchange = "NSE" if (currency or "INR") == "INR" else "NASDAQ"
        instr = symbol if ":" in symbol else f"{exchange}:{symbol}"
        data = _call("GET", "https://api.kite.trade/quote",
                     headers={"X-Kite-Version": "3",
                              "Authorization": f"token {creds['api_key']}:{creds['access_token']}"},
                     params={"i": instr})
        row = ((data.get("data") or {}).get(instr) or {})
        price = row.get("last_price")
        if price is None:
            raise BrokerError("zerodha: no quote returned for " + instr)
        return {"symbol": symbol, "provider": provider, "price": float(price)}

    if provider == "upstox":
        instr = resolve_upstox_key(original_symbol, creds, currency, transport)
        data = _upstox_request("/v2/market-quote/quotes", creds["access_token"],
                               params={"instrument_key": instr}, transport=transport)
        rows = data.get("data")
        if not isinstance(rows, dict):
            raise BrokerError("upstox: invalid quote response")
        # Response keys are exchange:trading_symbol, not the requested ISIN.
        row = next((r for r in rows.values() if isinstance(r, dict)
                    and r.get("instrument_token") == instr), {})
        price = row.get("last_price")
        if (not isinstance(price, (int, float)) or isinstance(price, bool)
                or not math.isfinite(price) or price <= 0):
            raise BrokerError("upstox: no valid quote returned for instrument")
        depth = row.get("depth") or {}
        return {"symbol": symbol, "provider": provider, "price": float(price),
                "instrument_key": instr, "ohlc": row.get("ohlc"),
                "bid": (depth.get("buy") or [{}])[0].get("price"),
                "ask": (depth.get("sell") or [{}])[0].get("price"),
                "volume": row.get("volume"), "open_interest": row.get("oi"),
                "timestamp": row.get("timestamp"), "last_trade_time": row.get("last_trade_time")}

    if provider == "dhan":
        _require_creds(provider, creds, "access_token", "client_id")
        sec_ids = creds.get("security_ids") or {}
        sec_id = sec_ids.get(symbol)
        if sec_id is None:
            raise BrokerError(
                "dhan: no security id configured for " + symbol +
                " (add it to the credential security-ids map)")
        seg = "NSE_EQ" if (currency or "INR") == "INR" else "NSE_EQ"
        data = _call("POST", "https://api.dhan.co/v2/marketfeed/ltp",
                     headers={"access-token": creds["access_token"],
                              "client-id": creds["client_id"],
                              "Accept": "application/json",
                              "Content-Type": "application/json"},
                     json_body={"data": {seg: [int(sec_id)]}})
        row = (((data.get("data") or {}).get(seg) or {}).get(str(sec_id)) or {})
        price = row.get("last_price")
        if price is None:
            raise BrokerError("dhan: no quote returned for " + symbol)
        return {"symbol": symbol, "provider": provider, "price": float(price)}

    if provider == "alpaca":
        _require_creds(provider, creds, "api_key", "access_token")
        data = _call("GET", f"https://data.alpaca.markets/v2/stocks/{symbol}/trades/latest",
                     headers={"APCA-API-KEY-ID": creds["api_key"],
                              "APCA-API-SECRET-KEY": creds["access_token"]})
        price = ((data.get("trade") or {}).get("p"))
        if price is None:
            raise BrokerError("alpaca: no trade returned for " + symbol)
        return {"symbol": symbol, "provider": provider, "price": float(price)}

    raise BrokerError(f"unknown provider: {provider}")


def _upstox_request(path, access_token, method="GET", params=None,
                    json_body=None, transport=None):
    transport = transport or _requests_transport
    if not access_token:
        raise BrokerAuthError("upstox: connect or reconnect in Settings")
    status, data = transport(
        method, "https://api.upstox.com" + path,
        headers={"Authorization": f"Bearer {access_token}",
                 "Accept": "application/json", "Content-Type": "application/json"},
        params=params, json_body=json_body)
    if status == 401:
        raise BrokerAuthError("upstox: token expired or invalid; reconnect in Settings")
    if status == 429:
        raise BrokerError("upstox: rate limit reached; retry later")
    if status != 200:
        raise BrokerError(f"upstox HTTP {status}")
    if not isinstance(data, dict) or data.get("status") != "success":
        raise BrokerError("upstox: invalid or unsuccessful API response")
    return data


def fetch_upstox_profile(creds, transport=None):
    _require_creds("upstox", creds, "access_token")
    return _upstox_request("/v2/user/profile", creds["access_token"],
                           transport=transport)


def fetch_upstox_holdings(creds, transport=None):
    _require_creds("upstox", creds, "access_token")
    return _upstox_request("/v2/portfolio/long-term-holdings",
                           creds["access_token"], transport=transport)


def fetch_upstox_positions(creds, transport=None):
    _require_creds("upstox", creds, "access_token")
    return _upstox_request("/v2/portfolio/short-term-positions",
                           creds["access_token"], transport=transport)


def fetch_upstox_orders(creds, transport=None):
    _require_creds("upstox", creds, "access_token")
    return _upstox_request("/v2/order/retrieve-all", creds["access_token"],
                           transport=transport)


def fetch_upstox_candles(instrument_key, interval="1minute", to_date=None,
                         from_date=None, access_token=None, transport=None,
                         intraday=False):
    """V3 history or today's intraday candles. Preserve legacy interval aliases."""
    from urllib.parse import quote
    key = quote(_upstox_key(instrument_key), safe="")
    aliases = {"day": ("days", 1), "week": ("weeks", 1), "month": ("months", 1)}
    match = re.fullmatch(r"(\d{1,3})(minute|hour)", interval or "")
    if match:
        count, unit = int(match[1]), match[2] + "s"
        if not 1 <= count <= (300 if unit == "minutes" else 5):
            raise BrokerInputError("upstox: unsupported candle interval")
    elif interval in aliases:
        unit, count = aliases[interval]
    else:
        raise BrokerInputError("upstox: unsupported candle interval")
    if intraday:
        if from_date or to_date or unit not in {"minutes", "hours", "days"}:
            raise BrokerInputError("upstox: intraday requires minutes/hours/day and no dates")
        path = f"/v3/historical-candle/intraday/{key}/{unit}/{count}"
    else:
        end = _upstox_date(to_date) if to_date is not None else datetime.now(
            ZoneInfo("Asia/Kolkata")).date()
        start = _upstox_date(from_date) if from_date is not None else None
        if start and start > end:
            raise BrokerInputError("upstox: from date must not be after to date")
        path = f"/v3/historical-candle/{key}/{unit}/{count}/{end.isoformat()}"
        if start:
            path += "/" + start.isoformat()
    return _upstox_request(path, access_token, transport=transport)


def fetch_upstox_option_chain(symbol, creds, expiry=None, transport=None):
    """Read the selected expiry with actual OI and provider Greeks; no shared cache."""
    from backend.fundamentals import max_pain_strike
    key = resolve_upstox_key(symbol, creds, transport=transport)
    token = creds["access_token"]
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    if expiry is not None:
        _upstox_date(expiry)
    contracts = _upstox_request("/v2/option/contract", token,
                                params={"instrument_key": key}, transport=transport)
    expiries = sorted({str(r["expiry"]) for r in contracts.get("data") or []
                       if r.get("expiry") and _upstox_date(r["expiry"]) >= today})
    if not expiries:
        raise BrokerError("upstox: no active option contracts")
    expiry = expiry or expiries[0]
    if expiry not in expiries:
        raise BrokerInputError("upstox: expiry not offered for this instrument")
    payload = _upstox_request("/v2/option/chain", token,
                              params={"instrument_key": key, "expiry_date": expiry},
                              transport=transport)
    calls, puts, spot = [], [], None

    def number(value):
        return value if (isinstance(value, (int, float)) and not isinstance(value, bool)
                         and math.isfinite(value)) else None

    for row in payload.get("data") or []:
        if row.get("underlying_key") != key or row.get("expiry") != expiry:
            raise BrokerError("upstox: option chain instrument/expiry mismatch")
        strike = number(row.get("strike_price"))
        if strike is None or strike <= 0:
            continue
        price = number(row.get("underlying_spot_price"))
        if price is not None and price > 0:
            spot = price
        for field, target in (("call_options", calls), ("put_options", puts)):
            option = row.get(field) or {}
            if not option.get("instrument_key"):
                continue
            md, greeks = option.get("market_data") or {}, option.get("option_greeks") or {}
            oi, previous = number(md.get("oi")), number(md.get("prev_oi"))
            target.append({"strike": strike, "instrument_key": option["instrument_key"],
                           "last_price": number(md.get("ltp")), "bid": number(md.get("bid_price")),
                           "ask": number(md.get("ask_price")), "volume": number(md.get("volume")),
                           "open_interest": oi, "previous_oi": previous,
                           "oi_change": oi - previous if oi is not None and previous is not None else None,
                           "implied_volatility_pct": number(greeks.get("iv")),
                           **{g: number(greeks.get(g)) for g in ("delta", "gamma", "theta", "vega")}})
    if spot is None or not (calls or puts):
        raise BrokerError("upstox: no valid option chain returned")
    complete_oi = bool(calls and puts and all(r["open_interest"] is not None
                                              for r in calls + puts))
    call_oi = sum(r["open_interest"] for r in calls) if complete_oi else None
    put_oi = sum(r["open_interest"] for r in puts) if complete_oi else None
    return {"expiry": expiry, "expiries": expiries, "current_price": spot,
            "calls": sorted(calls, key=lambda r: r["strike"]),
            "puts": sorted(puts, key=lambda r: r["strike"]),
            "max_pain_strike": max_pain_strike(calls, puts) if complete_oi else None,
            "pcr": put_oi / call_oi if call_oi else None, "provider": "upstox",
            "fetched_at": datetime.now(ZoneInfo("UTC")).isoformat()}


class UpstoxStream:
    """Optional SDK-backed V3 stream wrapper.

    The SDK is imported only when streaming is requested, keeping offline mode
    and the test suite dependency-light. Callbacks receive decoded SDK payloads.
    """

    def __init__(self, access_token, on_message=None, on_error=None, on_close=None):
        if not access_token:
            raise BrokerError("upstox: access token is required")
        self.access_token = access_token
        self.on_message = on_message or (lambda _data: None)
        self.on_error = on_error or (lambda _error: None)
        self.streamer = None
        self.on_close = on_close or (lambda *_args: None)
        self.closed = False

    def start(self, instrument_keys, mode="ltpc"):
        try:
            import upstox_client
        except ImportError as exc:
            raise BrokerError("upstox: install upstox-python-sdk for live streaming") from exc
        configuration = upstox_client.Configuration()
        configuration.access_token = self.access_token
        client = upstox_client.ApiClient(configuration)
        self.streamer = upstox_client.MarketDataStreamerV3(client, instrument_keys, mode)
        # Stop explicitly on disconnect/error; avoid SDK background reconnect
        # resurrecting a stream after credentials have been deleted.
        self.streamer.auto_reconnect(False)
        self.streamer.on("message", lambda data: None if self.closed else self.on_message(data))
        self.streamer.on("error", lambda error: None if self.closed else self.on_error(error))
        self.streamer.on("close", self.on_close)
        if not self.closed:
            self.streamer.connect()
        if self.closed and getattr(self.streamer, "feeder", None):
            self.streamer.disconnect()

    def close(self):
        self.closed = True
        if self.streamer is not None and getattr(self.streamer, "feeder", None):
            self.streamer.disconnect()

