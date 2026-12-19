"""Horizontal scale helpers: external queue adapter & read-replica router (6.7)."""
import queue


class InMemoryQueueAdapter:
    def __init__(self):
        self._q = queue.Queue()

    def enqueue(self, job):
        self._q.put(job)

    def dequeue(self, timeout=0.1):
        try:
            return self._q.get(timeout=timeout)
        except queue.Empty:
            return None


class ReadReplicaRouter:
    def __init__(self, primary, replicas=None):
        self.primary = primary
        self.replicas = list(replicas or [primary])
        self._idx = 0

    def for_write(self):
        return self.primary

    def for_read(self):
        r = self.replicas[self._idx % len(self.replicas)]
        self._idx += 1
        return r
