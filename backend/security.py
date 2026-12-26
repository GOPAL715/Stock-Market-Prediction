"""Security hardening helpers: sliding-window rate limiter & CSRF verification (5.2)."""
import hmac
import math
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

    def retry_in(self, key):
        return 0 if self.allow(key) else max(1, self.retry_after(key))


class RedisRateLimiter:
    """One atomic sliding-window decision using the Redis server's clock."""

    _check = """
    local ts = redis.call('TIME')
    local now = ts[1] * 1000 + math.floor(ts[2] / 1000)
    local window = tonumber(ARGV[2])
    redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now - window)
    if redis.call('ZCARD', KEYS[1]) >= tonumber(ARGV[1]) then
        local oldest = redis.call('ZRANGE', KEYS[1], 0, 0, 'WITHSCORES')
        return math.max(1, (tonumber(oldest[2]) or now) + window - now)
    end
    redis.call('ZADD', KEYS[1], now, ARGV[3])
    redis.call('PEXPIRE', KEYS[1], window)
    return 0
    """

    def __init__(self, client, namespace, limit, window_s=60):
        self.client = client
        self.prefix = f"stock:ratelimit:{namespace}:"
        self.limit = limit
        self.window_ms = int(window_s * 1000)

    def retry_in(self, key):
        from redis.exceptions import ConnectionError, TimeoutError

        try:
            delay = self.client.eval(self._check, 1, self.prefix + key,
                                     self.limit, self.window_ms, secrets.token_hex(12))
        except (ConnectionError, TimeoutError):
            return 0
        return math.ceil(delay / 1000)


def build_rate_limiters(url, limits):
    if url.startswith(("redis://", "rediss://")):
        from redis import Redis

        client = Redis.from_url(url, socket_connect_timeout=0.35, socket_timeout=0.35)
        return {name: RedisRateLimiter(client, name, limit) for name, limit in limits.items()}
    return {name: RateLimiter(limit) for name, limit in limits.items()}


def new_csrf_token():
    return secrets.token_urlsafe(32)


def verify_csrf(session_token, submitted_token):
    if not session_token or not submitted_token:
        return False
    return hmac.compare_digest(str(session_token), str(submitted_token))

