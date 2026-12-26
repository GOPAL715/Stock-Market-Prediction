"""Public API key daily quota tracker and key rotation (6.8)."""
import secrets


class QuotaTracker:
    def __init__(self, daily_limit=1000):
        self.daily_limit = int(daily_limit)
        self._counts = {}

    def consume(self, key_id, day):
        k = (str(key_id), str(day))
        used = self._counts.get(k, 0)
        if used >= self.daily_limit:
            return False
        self._counts[k] = used + 1
        return True

    def remaining(self, key_id, day):
        return max(0, self.daily_limit - self._counts.get((str(key_id), str(day)), 0))


def generate_public_key():
    return "pk_" + secrets.token_urlsafe(24)

