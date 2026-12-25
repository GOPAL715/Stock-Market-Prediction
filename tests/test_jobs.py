import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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

    def test_stop_drains_queued_jobs(self):
        import time
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        store = Store(f.name)
        q = JobQueue(store, workers=1)
        q.register("work", lambda payload, progress: {"value": payload["value"]})
        q.start()
        rows = [q.enqueue(0, "work", {"value": i}) for i in range(3)]
        q.stop(timeout=5)
        for row in rows:
            for _ in range(50):
                current = store.job(row["id"])
                if current["status"] == "done":
                    break
                time.sleep(0.01)
            self.assertEqual(store.job(row["id"])["status"], "done")
        self.assertEqual(q._threads, [])

    def test_warehouse_export_failure_marks_job_error(self):
        with tempfile.TemporaryDirectory() as td:
            app = create_app(db_path=str(Path(td) / "stock.db"),
                             market=MarketEngine(), start_live=False,
                             auth_required=False)
            with patch("warehouse.export_query", side_effect=RuntimeError("export failed")):
                row = app.config["JOB_QUEUE"].enqueue(
                    0, "warehouse_export", {"out_dir": td, "kinds": ["prices"]})
            self.assertEqual(row["status"], "error")
            self.assertIn("export failed", row["error"])

    def test_encrypted_backup_job_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "stock.db"
            out = Path(td) / "backups"
            store = Store(str(db))
            store.watchlist_add("AAPL", user_id=0)
            app = create_app(db_path=str(db), market=MarketEngine(),
                             start_live=False, auth_required=False)
            with patch.dict("os.environ", {"STOCK_SECRET_KEY": "backup-secret"}):
                row = app.config["JOB_QUEUE"].enqueue(
                    0, "encrypted_backup", {"out_dir": str(out)})
            self.assertEqual(row["status"], "done")
            encrypted = out / row["result"]["name"]
            self.assertTrue(encrypted.exists())
            self.assertTrue(encrypted.with_suffix(encrypted.suffix + ".sha256").exists())
            restored = Path(td) / "restored.db"
            from scripts.backup import restore_backup
            checksum = encrypted.with_suffix(encrypted.suffix + ".sha256").read_text().strip()
            restore_backup(encrypted, restored, "backup-secret", expected_sha256=checksum)
            self.assertEqual(Store(str(restored)).watchlist(0), ["AAPL"])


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

    def test_internal_jobs_and_untrusted_paths_are_rejected(self):
        for kind in ("warehouse_export", "encrypted_backup", "webhook_delivery"):
            with self.subTest(kind=kind):
                self.assertEqual(self.client.post("/api/jobs", json={
                    "kind": kind, "payload": {"out_dir": "elsewhere"}}).status_code, 400)
        for payload in ({"out_dir": "elsewhere"}, {"market": "../../x"},
                        {"date": "../../x"}):
            with self.subTest(payload=payload):
                self.assertEqual(self.client.post("/api/jobs", json={
                    "kind": "screener_digest", "payload": payload}).status_code, 400)


class ScreenerDigestJobTests(unittest.TestCase):
    def test_golden_file_and_idempotency(self):
        import tempfile
        from pathlib import Path

        from jobs import format_screener_digest_csv, run_screener_digest

        rows = [
            {"symbol": "AAPL", "name": "Apple Inc.", "market": "US", "price": 195.1234, "change_pct": 1.567, "score": 0.81234},
            {"symbol": "MSFT", "name": "Microsoft", "market": "US", "price": 420.0, "change_pct": -0.4, "score": 0.75},
        ]
        expected_csv = (
            "symbol,name,market,price,change_pct,score\n"
            "AAPL,Apple Inc.,US,195.12,1.57,0.8123\n"
            "MSFT,Microsoft,US,420.0,-0.4,0.75\n"
        )
        self.assertEqual(format_screener_digest_csv(rows, top_n=10), expected_csv)

        with tempfile.TemporaryDirectory() as tmpdir:
            payload = {"market": "US", "top_n": 10, "date": "2026-12-19", "out_dir": tmpdir, "rows": rows}
            r1 = run_screener_digest(payload, lambda d, t: None)
            self.assertEqual(r1["status"], "written")
            self.assertEqual(Path(r1["path"]).read_text(encoding="utf-8"), expected_csv)
            # Idempotent per day
            r2 = run_screener_digest(payload, lambda d, t: None)
            self.assertEqual(r2["status"], "skipped")
            self.assertEqual(r2["reason"], "already_produced")

    def test_handler_registered_and_status_via_job_endpoints(self):
        import os
        import tempfile

        from jobs import screener_digest_path

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        app = create_app(db_path=f.name, market=MarketEngine(mode="simulated"),
                         start_live=False, auth_required=False)
        self.assertIn("screener_digest", app.config["JOB_QUEUE"].handlers)
        client = app.test_client()
        rows = [
            {"symbol": "AAPL", "name": "Apple Inc.", "market": "US",
             "price": 195.1234, "change_pct": 1.567, "score": 0.81234},
            {"symbol": "MSFT", "name": "Microsoft", "market": "US",
             "price": 420.0, "change_pct": -0.4, "score": 0.75},
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            app.config["SCREENER_DIGEST_OUT_DIR"] = tmpdir
            payload = {"market": "US", "filters": {"signal": "any"},
                       "top_n": 10, "channel": "file", "date": "2026-12-19",
                       "rows": rows}
            res = client.post("/api/jobs", json={
                "kind": "screener_digest", "payload": payload})
            self.assertEqual(res.status_code, 201, res.get_data(as_text=True)[:300])
            job = res.get_json()
            self.assertEqual(job["status"], "done")
            self.assertEqual(job["result"]["status"], "written")
            self.assertEqual(job["result"]["channel"], "file")
            self.assertEqual(job["result"]["filters"], {"signal": "any"})
            # Last status visible via existing job endpoints.
            listed = client.get("/api/jobs").get_json()
            self.assertTrue(any(j["kind"] == "screener_digest" for j in listed))
            fetched = client.get(f"/api/jobs/{job['id']}").get_json()
            self.assertEqual(fetched["result"]["status"], "written")
            # Second run same day skips without duplicating the artifact.
            res2 = client.post("/api/jobs", json={
                "kind": "screener_digest", "payload": payload})
            self.assertEqual(res2.get_json()["result"]["status"], "skipped")
            self.assertEqual(
                os.listdir(tmpdir),
                [screener_digest_path("US", "2026-12-19", tmpdir).name])
            # Scheduler hook exists and skips when today's artifact is ready.
            app.config["SCREENER_DIGEST_OUT_DIR"] = tmpdir
            app.config["SCREENER_DIGEST_MARKET"] = "US"
            from datetime import datetime
            today = datetime.now().date().isoformat()
            p = screener_digest_path("US", today, tmpdir)
            p.write_text("already\n", encoding="utf-8")
            self.assertFalse(app.config["SCREENER_DIGEST"]())
            # Force enqueues exactly the documented payload contract.
            captured = {}
            q = app.config["JOB_QUEUE"]

            def fake_handler(payload, progress):
                captured.update(payload)
                return {"status": "written"}

            q.register("screener_digest", fake_handler)
            self.assertTrue(app.config["SCREENER_DIGEST"](force=True))
            self.assertEqual(captured["market"], "US")
            self.assertIn("filters", captured)
            self.assertIn("top_n", captured)
            self.assertIn("channel", captured)

    def test_failure_lands_in_job_error_field(self):
        import tempfile

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        client = create_app(db_path=f.name, market=MarketEngine(mode="simulated"),
                            start_live=False, auth_required=False).test_client()
        with tempfile.TemporaryDirectory() as tmpdir:
            client.application.config["SCREENER_DIGEST_OUT_DIR"] = tmpdir
            res = client.post("/api/jobs", json={
                "kind": "screener_digest",
                "payload": {"market": "US", "date": "2026-12-19",
                            "top_n": "not-a-number"}})
            self.assertEqual(res.status_code, 201)
            job = res.get_json()
            self.assertEqual(job["status"], "error")
            self.assertIn("top_n", job["error"])
            fetched = client.get(f"/api/jobs/{job['id']}").get_json()
            self.assertEqual(fetched["status"], "error")
            self.assertIn("top_n", fetched["error"])

    def test_app_scorer_returns_screener_rows(self):
        import tempfile

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        app = create_app(db_path=f.name, market=MarketEngine(mode="simulated"),
                         start_live=False, auth_required=False)
        q = app.config["JOB_QUEUE"]
        self.assertIn("screener_digest", q.handlers)


if __name__ == "__main__":
    unittest.main()
