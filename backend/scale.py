"""Horizontal scale helpers: external queue adapters and read-replica routing
(6.7 / issue #36).

The default deployment stays single-node and in-memory. Set ``STOCK_QUEUE_URL``
(e.g. ``redis://localhost:6379/0``) to move job ids onto an external queue and
``STOCK_REPLICA_URL`` to route read-only queries to a replica with failover back
to the primary. Redis and Postgres drivers are imported lazily and guarded.
"""
import os
import queue
import threading
import time


class QueueAdapter:
    """Minimal job-id queue contract (push/pop, FIFO, blocking pop)."""

    external = False

    def push(self, job_id):
        raise NotImplementedError

    def pop(self, timeout=1.0):
        raise NotImplementedError

    def size(self):
        raise NotImplementedError

    def close(self):
        pass


class InMemoryQueueAdapter(QueueAdapter):
    """Process-local FIFO used as the default and in tests."""

    def __init__(self):
        self._q = queue.Queue()

    def push(self, job_id):
        self._q.put(job_id)

    def pop(self, timeout=1.0):
        try:
            return self._q.get(timeout=timeout)
        except queue.Empty:
            return None

    def size(self):
        return self._q.qsize()

    # Backwards-compatible aliases from the original helper.
    def enqueue(self, job):
        self.push(job)

    def dequeue(self, timeout=0.1):
        return self.pop(timeout=timeout)


class RedisQueueAdapter(QueueAdapter):
    """Redis list-backed FIFO. Requires the optional ``redis`` package."""

    external = True

    def __init__(self, url, key="stock:jobs", client=None):
        self.url = str(url)
        self.key = key
        if client is not None:
            self._client = client
        else:
            try:
                import redis
            except ImportError as exc:
                raise RuntimeError(
                    "STOCK_QUEUE_URL is set but the 'redis' package is not "
                    "installed (pip install redis)") from exc
            self._client = redis.Redis.from_url(self.url)

    def push(self, job_id):
        self._client.lpush(self.key, str(job_id))

    def pop(self, timeout=1.0):
        item = self._client.brpop(self.key, timeout=int(max(1, timeout)))
        return int(item[1]) if item else None

    def size(self):
        return int(self._client.llen(self.key))

    def close(self):
        try:
            self._client.close()
        except Exception:
            pass


def get_queue_adapter(url=None, redis_client=None):
    """Redis adapter when STOCK_QUEUE_URL is redis://, else in-memory."""
    url = (url if url is not None else os.environ.get("STOCK_QUEUE_URL", "")).strip()
    if url.startswith(("redis://", "rediss://")):
        return RedisQueueAdapter(url, client=redis_client)
    return InMemoryQueueAdapter()


class ReadReplicaRouter:
    """Round-robin read routing with failure cooldown and primary failover.

    ``primary``/``replica`` are zero-argument factories returning connections.
    A replica that raises is skipped for ``down_cooldown_s`` and reads fall back
    to the primary, so a replica outage never breaks requests.
    """

    def __init__(self, primary, replicas=None, down_cooldown_s=30.0,
                 clock=None):
        self.primary = primary
        self.replicas = list(replicas or [])
        self.down_cooldown_s = float(down_cooldown_s)
        self.clock = clock or time.monotonic
        self._idx = 0
        self._down_until = {}
        self._lock = threading.Lock()

    def for_write(self):
        return self.primary()

    def _next_replica(self):
        with self._lock:
            if not self.replicas:
                return None
            replica = self.replicas[self._idx % len(self.replicas)]
            self._idx += 1
        now = self.clock()
        if self._down_until.get(replica, 0.0) > now:
            return None
        return replica

    def for_read(self):
        replica = self._next_replica()
        if replica is not None:
            try:
                return replica()
            except Exception:
                self._down_until[replica] = self.clock() + self.down_cooldown_s
        return self.primary()

