"""TOTP two-factor authentication helpers (RFC 6238, stdlib only).

Secrets are generated for authenticator apps (Google Authenticator, Authy,
1Password, etc.) and stored encrypted at rest with the app secret. Codes are
6 digits over 30-second steps with a +/-1 step clock-skew window; successful
logins record the matched step so the same code cannot be replayed.
"""

import base64
import hashlib
import hmac
import re
import secrets
import struct
import time
from urllib.parse import quote, urlencode

TOTP_ISSUER = "Stock Tracker"
TOTP_DIGITS = 6
TOTP_PERIOD = 30
TOTP_WINDOW = 1
_SECRET_BYTES = 20


def generate_totp_secret():
    """Return a new random base32 TOTP secret (no padding)."""
    return base64.b32encode(secrets.token_bytes(_SECRET_BYTES)).decode().rstrip("=")


def _decode_secret(secret):
    raw = str(secret or "").strip().replace(" ", "").upper()
    if not raw:
        raise ValueError("empty TOTP secret")
    padding = "=" * ((8 - len(raw) % 8) % 8)
    return base64.b32decode(raw + padding, casefold=True)


def totp_code(secret, timestamp=None, digits=TOTP_DIGITS,
              period=TOTP_PERIOD):
    """Compute the decimal TOTP code for ``timestamp`` (defaults to now)."""
    now = time.time() if timestamp is None else float(timestamp)
    counter = int(now // int(period))
    key = _decode_secret(secret)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(value % (10 ** int(digits))).zfill(int(digits))


def verify_totp(secret, code, timestamp=None, window=TOTP_WINDOW,
                last_step=None, period=TOTP_PERIOD, digits=TOTP_DIGITS):
    """Return the matched time-step, or ``None`` when the code is invalid.

    ``last_step`` rejects replay of a code that was already accepted.
    """
    candidate = re.sub(r"\s+", "", str(code or ""))
    if not re.fullmatch(rf"\d{{{int(digits)}}}", candidate):
        return None
    now = time.time() if timestamp is None else float(timestamp)
    current_step = int(now // int(period))
    try:
        for offset in range(-int(window), int(window) + 1):
            step = current_step + offset
            expected = totp_code(secret, timestamp=step * int(period),
                                 digits=digits, period=period)
            if secrets.compare_digest(expected, candidate):
                if last_step is not None and step <= int(last_step or 0):
                    return None
                return step
    except (ValueError, TypeError):
        return None
    return None


def provisioning_uri(secret, account, issuer=TOTP_ISSUER, digits=TOTP_DIGITS,
                     period=TOTP_PERIOD):
    """Build the otpauth:// URI for authenticator app enrollment."""
    label = f"{quote(str(issuer))}:{quote(str(account))}"
    query = urlencode({
        "secret": str(secret),
        "issuer": str(issuer),
        "algorithm": "SHA1",
        "digits": int(digits),
        "period": int(period),
    })
    return f"otpauth://totp/{label}?{query}"


def encrypt_totp_secret(secret, app_secret):
    from backend.brokerdata import encrypt_secret
    return encrypt_secret(secret, app_secret)


def decrypt_totp_secret(ciphertext, app_secret):
    from backend.brokerdata import decrypt_secret
    return decrypt_secret(ciphertext, app_secret)

