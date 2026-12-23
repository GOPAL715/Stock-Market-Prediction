import os
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock
from uuid import uuid4

from db import Store
from jobs import JobQueue
from scale import (
    InMemoryQueueAdapter,
    ReadReplicaRouter,
    RedisQueueAdapter,
    get_queue_adapter,
)
from security import RedisRateLimiter, build_rate_limiters

REDIS_URL = os.environ.get("STOCK_TEST_REDIS_URL", "")


class FakeRedis:
    def __init__(self):
        self.lists = {}
        self.lock = threading.Lock()

    def lpush(self, key, value):
        with self.lock:
            self.lists.setdefault(key, []).insert(0, value)

    def brpop(self, key, timeout=1):
        deadline = time.time() + timeout
        while time.time() < deadline:
            with self.lock:
                if self.lists.get(key):
                    return (key, self.lists[key].pop())
            time.sleep(0.005)
        return None

    def llen(self, key):
        return len(self.lists.get(key, []))

    def close(self):
        pass


class QueueAdapterTests(unittest.TestCase):
    def test_memory_adapter_contract(self):
        q = InMemoryQueueAdapter()
        self.assertEqual(q.pop(timeout=0.01), None)
        for i in range(3):
            q.push(i)
        self.assertEqual(q.size(), 3)
        self.assertEqual([q.pop(timeout=1) for _ in range(3)], [0, 1, 2])

    def test_redis_adapter_with_injected_client(self):
        fake = FakeRedis()
        q = RedisQueueAdapter("redis://ignored", client=fake)
        self.assertTrue(q.external)
        q.push(11)
        q.push(12)
        self.assertEqual(q.size(), 2)
        self.assertEqual(q.pop(timeout=1), 11)  # FIFO via LPUSH/BRPOP
        self.assertEqual(q.pop(timeout=1), 12)
        self.assertIsNone(q.pop(timeout=1))

    def test_get_queue_adapter_selection(self):
        self.assertFalse(get_queue_adapter(url="").external)
        fake = FakeRedis()
        q = get_queue_adapter(url="redis://localhost:6379/0", redis_client=fake)
        self.assertTrue(q.external)
        self.assertTrue(q.external)

    def test_concurrent_producers_lose_nothing(self):
        q = InMemoryQueueAdapter()
        total = 500

        def produce(start):
            for i in range(start, start + 100):
                q.push(i)

        threads = [threading.Thread(target=produce, args=(n * 100,)) for n in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        seen = set()
        while q.size():
            seen.add(q.pop(timeout=1))
        self.assertEqual(seen, set(range(total)))

    def test_job_queue_with_external_adapter(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        store = Store(tmp.name)
        adapter = InMemoryQueueAdapter()
        jq = JobQueue(store, workers=1, queue_adapter=adapter)
        jq.register("ping", lambda payload, progress: {"pong": True})
        jq.start()
        job = jq.enqueue(0, "ping", {})
        for _ in range(100):
            if store.job(job["id"])["status"] == "done":
                break
            time.sleep(0.02)
        self.assertEqual(store.job(job["id"])["status"], "done")


@unittest.skipUnless(REDIS_URL, "set STOCK_TEST_REDIS_URL to run Redis integration")
class RedisIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.queue = RedisQueueAdapter(
            REDIS_URL, key=f"stock:test:queue:{os.getpid()}")
        self.queue._client.delete(self.queue.key)

    def tearDown(self):
        self.queue._client.delete(self.queue.key)
        self.queue.close()

    def test_real_redis_fifo_contract(self):
        self.queue.push(21)
        self.queue.push(22)
        self.assertEqual(self.queue.size(), 2)
        self.assertEqual(self.queue.pop(timeout=1), 21)
        self.assertEqual(self.queue.pop(timeout=1), 22)
        self.assertIsNone(self.queue.pop(timeout=1))

    def test_workers_share_request_budget(self):
        limits = {"auth": 2, "default": 2}
        a = build_rate_limiters(REDIS_URL, limits)
        b = build_rate_limiters(REDIS_URL, limits)
        key = uuid4().hex
        for limiter in (a["auth"], b["auth"]):
            self.addCleanup(limiter.client.close)
        self.assertEqual(a["auth"].retry_in(key), 0)
        self.assertEqual(b["auth"].retry_in(key), 0)
        self.assertIn(a["auth"].retry_in(key), range(1, 61))
        self.assertEqual(a["default"].retry_in(key), 0)

    def test_unavailable_redis_allows_request_then_recovers(self):
        from redis.exceptions import ConnectionError

        client = Mock()
        client.eval.side_effect = [ConnectionError(), 1001]
        limiter = RedisRateLimiter(client, "auth", 1)
        self.assertEqual(limiter.retry_in("client"), 0)
        self.assertEqual(limiter.retry_in("client"), 2)


class ReadReplicaRouterTests(unittest.TestCase):
    def test_round_robin_and_failover_with_cooldown(self):
        clock = {"t": 0.0}
        bad_calls = {"n": 0}

        def bad():
            bad_calls["n"] += 1
            raise RuntimeError("replica down")

        router = ReadReplicaRouter(lambda: "primary", [bad, lambda: "replica2"],
                                   down_cooldown_s=30, clock=lambda: clock["t"])
        self.assertEqual(router.for_write(), "primary")
        self.assertEqual(router.for_read(), "primary")      # bad -> failover
        self.assertEqual(bad_calls["n"], 1)
        self.assertEqual(router.for_read(), "replica2")
        self.assertEqual(router.for_read(), "primary")      # bad skipped in cooldown
        self.assertEqual(bad_calls["n"], 1)
        clock["t"] = 31
        router.for_read()
        router.for_read()  # retries the recovered replica after cooldown
        self.assertEqual(bad_calls["n"], 2)

    def test_store_read_connect_uses_replica_and_falls_back(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        store = Store(tmp.name)
        store.set_setting(0, "theme", "dark")
        # A real replica copy of the same file is readable.
        store.configure_read_replica(tmp.name)
        self.assertEqual(store.audit_log(0), [])
        # An unreachable replica falls back to the primary instead of raising.
        store.configure_read_replica("Z:/definitely/missing/replica.db")
        self.assertEqual(store.audit_log(0), [])


if __name__ == "__main__":
    unittest.main()
