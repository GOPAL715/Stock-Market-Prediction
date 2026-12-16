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
                        timeout=10):
    import requests

    if method == "GET":
        resp = requests.get(url, headers=headers, params=params, timeout=timeout)
    else:
        resp = requests.post(url, headers=headers, json=json_body, timeout=timeout)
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
                     params={"symbol": instr})
        row = ((data.get("data") or {}).get(instr) or {})
        price = row.get("last_price")
        if price is None:
            raise BrokerError("upstox: no quote returned for " + instr)
        return {"symbol": symbol, "provider": provider, "price": float(price)}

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
