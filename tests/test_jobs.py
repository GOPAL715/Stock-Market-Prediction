import tempfile
import unittest

from app import create_app
from db import Store
from jobs import JobQueue
from market import MarketEngine


class TestJobQueueUnit(unittest.TestCase):
    def test_inline_run_progress_and_result(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        store = Store(f.name)
        q = JobQueue(store, workers=0)
        q.register("sum", lambda payload, progress: (
            progress(1, 2), progress(2, 2),
            {"total": sum(payload["values"])})[2])
        row = q.enqueue(0, "sum", {"values": [1, 2, 3]})
        self.assertEqual(row["status"], "done")
        self.assertEqual(row["result"], {"total": 6})
        self.assertEqual((row["progress_done"], row["progress_total"]), (2, 2))
        with self.assertRaises(ValueError):
            q.enqueue(0, "nope", {})

    def test_handler_error_recorded(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        store = Store(f.name)
        q = JobQueue(store, workers=0)

        def boom(payload, progress):
            raise RuntimeError("kaboom")

        q.register("boom", boom)
        row = q.enqueue(7, "boom", {})
        self.assertEqual(row["status"], "error")
        self.assertIn("kaboom", row["error"])
        self.assertEqual(store.job(row["id"])["user_id"], 7)


class TestJobEndpoints(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.client = create_app(db_path=f.name, market=MarketEngine(),
                                 start_live=False, auth_required=False).test_client()

    def test_ping_job_lifecycle(self):
        res = self.client.post("/api/jobs", json={
            "kind": "ping", "payload": {"hello": "world"}})
        self.assertEqual(res.status_code, 201, res.get_data(as_text=True)[:200])
        row = res.get_json()
        self.assertEqual(row["status"], "done")  # inline (workers=0 in tests)
        self.assertTrue(row["result"]["pong"])
        got = self.client.get(f"/api/jobs/{row['id']}").get_json()
        self.assertEqual(got["id"], row["id"])
        listed = self.client.get("/api/jobs").get_json()
        self.assertEqual(len(listed), 1)
        self.assertEqual(self.client.get("/api/jobs/9999").status_code, 404)
        self.assertEqual(self.client.post("/api/jobs", json={
            "kind": "nope"}).status_code, 400)


if __name__ == "__main__":
    unittest.main()
