"""Security hardening helpers: sliding-window rate limiter & CSRF verification (5.2)."""
import hmac
import secrets
import time

MAX_TRACKED_KEYS = 4096


class RateLimiter:
    def __init__(self, limit=60, window_s=60):
        self.limit = int(limit)
        self.window_s = float(window_s)
        self._hits = {}

    def _recent(self, key, now):
        return [x for x in self._hits.get(key, []) if now - x < self.window_s]

    def allow(self, key, now=None):
        t = time.monotonic() if now is None else float(now)
        q = self._recent(key, t)
        if len(q) >= self.limit:
            self._hits[key] = q
            return False
        q.append(t)
        self._hits[key] = q
        if len(self._hits) > MAX_TRACKED_KEYS:  # bound memory under abuse
            for k in [k for k, v in self._hits.items()
                      if not self._recent(k, t)][:MAX_TRACKED_KEYS // 2]:
                self._hits.pop(k, None)
        return True

    def retry_after(self, key, now=None):
        """Seconds until the oldest hit leaves the window (0 if none)."""
        t = time.monotonic() if now is None else float(now)
        q = self._recent(key, t)
        if not q:
            return 0
        return max(1, int(self.window_s - (t - q[0])) + 1)

    def reset(self):
        self._hits.clear()


def new_csrf_token():
    return secrets.token_urlsafe(32)


def verify_csrf(session_token, submitted_token):
    if not session_token or not submitted_token:
        return False
    return hmac.compare_digest(str(session_token), str(submitted_token))
