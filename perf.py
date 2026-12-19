"""Performance helpers: bounded TTL cache and payload trimming (5.7)."""
import time


class TTLCache:
    def __init__(self, maxsize=1024, ttl_s=60.0):
        self.maxsize = int(maxsize)
        self.ttl_s = float(ttl_s)
        self._data = {}

    def get(self, key, now=None):
        t = time.monotonic() if now is None else float(now)
        item = self._data.get(key)
        if not item:
            return None
        val, exp = item
        if t > exp:
            self._data.pop(key, None)
            return None
        return val

    def set(self, key, val, now=None):
        t = time.monotonic() if now is None else float(now)
        if len(self._data) >= self.maxsize and key not in self._data:
            self._data.pop(next(iter(self._data)))
        self._data[key] = (val, t + self.ttl_s)


def trim_payload(obj, fields):
    """Return a dict containing only the requested fields."""
    if not isinstance(obj, dict) or not fields:
        return obj
    return {k: obj[k] for k in fields if k in obj}
