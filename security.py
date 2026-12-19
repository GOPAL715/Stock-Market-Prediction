"""Security hardening helpers: sliding-window rate limiter & CSRF verification (5.2)."""
import hmac
import time


class RateLimiter:
    def __init__(self, limit=60, window_s=60):
        self.limit = int(limit)
        self.window_s = float(window_s)
        self._hits = {}

    def allow(self, key, now=None):
        t = time.monotonic() if now is None else float(now)
        q = [x for x in self._hits.get(key, []) if t - x < self.window_s]
        if len(q) >= self.limit:
            self._hits[key] = q
            return False
        q.append(t)
        self._hits[key] = q
        return True


def verify_csrf(session_token, submitted_token):
    if not session_token or not submitted_token:
        return False
    return hmac.compare_digest(str(session_token), str(submitted_token))
