"""Password hashing (PBKDF2-HMAC-SHA256, stdlib only)."""

import hashlib
import secrets
import time


class LoginThrottle:
    """Per-key login throttling: after max_failures bad passwords within
    the window, lock further attempts for lock_seconds."""

    def __init__(self, max_failures=5, window_seconds=300, lock_seconds=60):
        self.max_failures = max_failures
        self.window = window_seconds
        self.lock_seconds = lock_seconds
        self._state = {}

    def _prune(self, key, now):
        st = self._state.get(key)
        if st:
            st["failures"] = [t for t in st["failures"] if now - t < self.window]
        return st

    def locked(self, key, now=None):
        now = time.time() if now is None else now
        st = self._prune(key, now)
        return bool(st and st["locked_until"] > now)

    def record_failure(self, key, now=None):
        now = time.time() if now is None else now
        st = self._state.setdefault(key, {"failures": [], "locked_until": 0.0})
        self._prune(key, now)
        st["failures"].append(now)
        if len(st["failures"]) >= self.max_failures:
            st["locked_until"] = now + self.lock_seconds

    def record_success(self, key):
        self._state.pop(key, None)


def generate_api_key():
    """(plaintext, sha256_hash, prefix) — only the hash is stored."""
    plaintext = "stk_" + secrets.token_urlsafe(32)
    return plaintext, hash_api_key(plaintext), plaintext[:12]


def hash_api_key(plaintext):
    return hashlib.sha256(plaintext.encode()).hexdigest()

ITERATIONS = 200_000
_ALGO = "pbkdf2_sha256"


def hash_password(password):
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode(), salt.encode(), ITERATIONS).hex()
    return f"{_ALGO}${ITERATIONS}${salt}${digest}"


def verify_password(password, stored):
    try:
        algo, iterations, salt, digest = stored.split("$")
        if algo != _ALGO:
            return False
        candidate = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), salt.encode(), int(iterations)).hex()
    except (ValueError, TypeError):
        return False
    return secrets.compare_digest(candidate, digest)
