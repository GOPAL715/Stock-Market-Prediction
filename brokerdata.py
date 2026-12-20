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


class BrokerError(Exception):
    pass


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
    if status != 200 or not (data or {}).get("access_token"):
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
    return (v[:3] + "•••" + v[-2:]) if len(v) > 6 else "•••"


def _requests_transport(method, url, headers=None, params=None, json_body=None,
                        form_body=None, timeout=10):
    import requests

    if method == "GET":
        resp = requests.get(url, headers=headers, params=params, timeout=timeout)
    else:
        resp = requests.post(url, headers=headers,
                             data=form_body if form_body is not None else None,
                             json=json_body if form_body is None else None,
                             timeout=timeout)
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
    symbol = (symbol or "").upper()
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
        _require_creds(provider, creds, "access_token")
        if "|" in symbol:
            instr = symbol
        elif (currency or "INR") == "INR":
            instr = f"NSE_EQ|{symbol}"
        else:
            raise BrokerError("upstox: US instruments are not supported by this client")
        data = _call("GET", "https://api.upstox.com/v2/market-quote/quotes",
                     headers={"Authorization": f"Bearer {creds['access_token']}",
                              "Accept": "application/json"},
                     params={"instrument_key": instr})
        row = ((data.get("data") or {}).get(instr) or {})
        price = row.get("last_price")
        if price is None:
            raise BrokerError("upstox: no quote returned for " + instr)
        return {"symbol": symbol, "provider": provider, "price": float(price),
                "instrument_key": instr,
                "bid": ((row.get("depth") or {}).get("buy") or [{}])[0].get("price"),
                "ask": ((row.get("depth") or {}).get("sell") or [{}])[0].get("price"),
                "volume": row.get("volume"), "timestamp": row.get("timestamp")}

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
    status, data = transport(
        method, "https://api.upstox.com" + path,
        headers={"Authorization": f"Bearer {access_token}",
                 "Accept": "application/json", "Content-Type": "application/json"},
        params=params, json_body=json_body)
    if status != 200:
        raise BrokerError(f"upstox HTTP {status}")
    return data or {}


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
                         from_date=None, access_token=None, transport=None):
    """Fetch candles using Upstox V3 history; returns the provider payload."""
    if not access_token:
        raise BrokerError("upstox: access token is required")
    from urllib.parse import quote
    allowed = {"1minute", "3minute", "5minute", "15minute", "30minute",
               "day", "week", "month"}
    if interval not in allowed:
        raise BrokerError("upstox: unsupported candle interval")
    if not to_date:
        from datetime import date
        to_date = date.today().isoformat()
    path = "/v3/historical-candle/{}/{}/{}".format(
        quote(instrument_key, safe=""), interval, to_date)
    if from_date:
        path += "/" + from_date
    return _upstox_request(path, access_token, transport=transport)


class UpstoxStream:
    """Optional SDK-backed V3 stream wrapper.

    The SDK is imported only when streaming is requested, keeping offline mode
    and the test suite dependency-light. Callbacks receive decoded SDK payloads.
    """

    def __init__(self, access_token, on_message=None, on_error=None):
        if not access_token:
            raise BrokerError("upstox: access token is required")
        self.access_token = access_token
        self.on_message = on_message or (lambda _data: None)
        self.on_error = on_error or (lambda _error: None)
        self.streamer = None

    def start(self, instrument_keys, mode="ltpc"):
        try:
            import upstox_client
        except ImportError as exc:
            raise BrokerError("upstox: install upstox-python-sdk for live streaming") from exc
        configuration = upstox_client.Configuration()
        configuration.access_token = self.access_token
        client = upstox_client.ApiClient(configuration)
        self.streamer = upstox_client.MarketDataStreamerV3(client)
        self.streamer.on("open", lambda: self.streamer.subscribe(instrument_keys, mode))
        self.streamer.on("message", self.on_message)
        self.streamer.on("error", self.on_error)
        self.streamer.connect()

    def close(self):
        if self.streamer is not None:
            self.streamer.disconnect()
