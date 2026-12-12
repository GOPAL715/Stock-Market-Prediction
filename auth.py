"""Password hashing (PBKDF2-HMAC-SHA256, stdlib only)."""

import hashlib
import secrets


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
