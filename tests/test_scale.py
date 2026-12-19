import concurrent.futures
import unittest

from scale import InMemoryQueueAdapter, ReadReplicaRouter


class HorizontalScaleTests(unittest.TestCase):
    def test_concurrent_queue_and_replica_routing(self):
        q = InMemoryQueueAdapter()
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
            list(ex.map(q.enqueue, range(40)))
        got = []
        while (item := q.dequeue(timeout=0.01)) is not None:
            got.append(item)
        self.assertEqual(len(got), 40)

        router = ReadReplicaRouter("primary", replicas=["r1", "r2"])
        self.assertEqual(router.for_write(), "primary")
        self.assertEqual([router.for_read(), router.for_read(), router.for_read()], ["r1", "r2", "r1"])


if __name__ == "__main__":
    unittest.main()
