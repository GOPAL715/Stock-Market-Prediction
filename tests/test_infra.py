import gc
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class TestBackupCli(unittest.TestCase):
    def test_backup_and_restore(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            db = td / "stock.db"
            outdir = td / "backups"
            from db import Store

            store = Store(db)
            store.watchlist_add("AAPL", user_id=7)
            res = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "backup.py"),
                 "--db", str(db), "--outdir", str(outdir)],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(res.returncode, 0, res.stderr)
            backups = list(outdir.glob("*.db"))
            self.assertEqual(len(backups), 1)
            db2 = td / "restored.db"
            res = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "backup.py"),
                 "--db", str(db2), "--restore", str(backups[0])],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(Store(db2).watchlist(user_id=7), ["AAPL"])
            del store
            gc.collect()  # release SQLite handles before Windows temp cleanup


class TestBackupsApi(unittest.TestCase):
    def test_list_create_download(self):
        import os
        from unittest.mock import patch

        from app import create_app
        from market import MarketEngine

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            app = create_app(db_path=str(Path(td) / "stock.db"),
                             market=MarketEngine(), start_live=False,
                             auth_required=False)
            client = app.test_client()
            with patch.dict(os.environ, {"STOCK_BACKUP_DIR": td}):
                created = client.post("/api/backups")
                self.assertEqual(created.status_code, 201)
                name = created.get_json()["name"]
                listed = client.get("/api/backups").get_json()
                self.assertEqual([b["name"] for b in listed], [name])
                dl = client.get(f"/api/backups/{name}")
                self.assertEqual(dl.status_code, 200)
                self.assertTrue(dl.get_data().startswith(b"SQLite format 3"))
                self.assertEqual(client.get("/api/backups/nope.db").status_code, 404)


class TestBackupRestore(unittest.TestCase):
    def test_restore_rolls_back_with_safety_snapshot(self):
        import os
        from unittest.mock import patch

        from app import create_app
        from market import MarketEngine

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            app = create_app(db_path=str(Path(td) / "stock.db"),
                             market=MarketEngine(), start_live=False,
                             auth_required=False)
            client = app.test_client()
            with patch.dict(os.environ, {"STOCK_BACKUP_DIR": td}):
                client.post("/api/watchlist", json={"symbol": "AAPL"})
                created = client.post("/api/backups").get_json()
                client.post("/api/watchlist", json={"symbol": "MSFT"})
                self.assertEqual(len(client.get("/api/watchlist").get_json()), 2)
                out = client.post("/api/backups/restore",
                                  json={"name": created["name"]})
                self.assertEqual(out.status_code, 200, out.get_json())
                self.assertTrue((Path(td) / out.get_json()["safety_backup"]).exists())
                symbols = [w["symbol"] for w in client.get("/api/watchlist").get_json()]
                self.assertEqual(symbols, ["AAPL"])  # MSFT rolled back
                # Corrupt backup is rejected by the integrity check.
                (Path(td) / "stock-bad.db").write_bytes(b"not sqlite")
                self.assertEqual(client.post("/api/backups/restore",
                                             json={"name": "stock-bad.db"}).status_code, 400)
                self.assertEqual(client.post("/api/backups/restore",
                                             json={"name": "stock-nope.db"}).status_code, 404)
            del client, app
            gc.collect()


class TestBackupUploadRestore(unittest.TestCase):
    def test_upload_restore_roundtrip(self):
        import io
        import os
        from unittest.mock import patch

        from app import create_app
        from market import MarketEngine

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            app = create_app(db_path=str(Path(td) / "stock.db"),
                             market=MarketEngine(), start_live=False,
                             auth_required=False)
            client = app.test_client()
            with patch.dict(os.environ, {"STOCK_BACKUP_DIR": td}):
                client.post("/api/watchlist", json={"symbol": "AAPL"})
                created = client.post("/api/backups").get_json()
                backup_bytes = client.get(f"/api/backups/{created['name']}").get_data()
                client.post("/api/watchlist", json={"symbol": "MSFT"})
                up = client.post("/api/backups/restore/upload",
                                 data={"file": (io.BytesIO(backup_bytes), "stock.db")},
                                 content_type="multipart/form-data")
                self.assertEqual(up.status_code, 200, up.get_json())
                syms = [w["symbol"] for w in client.get("/api/watchlist").get_json()]
                self.assertEqual(syms, ["AAPL"])  # MSFT rolled back
                bad = client.post("/api/backups/restore/upload",
                                  data={"file": (io.BytesIO(b"junk"), "x.db")},
                                  content_type="multipart/form-data")
                self.assertEqual(bad.status_code, 400)
            del client, app
            gc.collect()


class TestSmokeScript(unittest.TestCase):
    def test_smoke_passes(self):
        res = subprocess.run([sys.executable, str(ROOT / "scripts" / "smoke.py")],
                             capture_output=True, text=True, timeout=600, cwd=ROOT)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("SMOKE OK", res.stdout)


class TestDeploymentFiles(unittest.TestCase):
    def test_ci_and_compose_present(self):
        wf = (ROOT / ".github" / "workflows" / "tests.yml").read_text()
        self.assertIn("unittest discover", wf)
        compose = (ROOT / "docker-compose.yml").read_text()
        self.assertIn("stock-tracker", compose)
        self.assertIn("STOCK_DB_PATH", compose)
        self.assertIn("stock-data", compose)
        dockerfile = (ROOT / "Dockerfile").read_text()
        self.assertIn("STOCK_DB_PATH=/data/stock.db", dockerfile)


class TestScheduledBackup(unittest.TestCase):
    def test_daily_backup_force_and_due(self):
        import os
        import time
        from unittest.mock import patch

        from app import create_app
        from market import MarketEngine

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            td = Path(td)
            db = td / "stock.db"
            outdir = td / "backups"
            app = create_app(db_path=str(db), market=MarketEngine(),
                             start_live=False, auth_required=False)
            client = app.test_client()
            client.post("/api/watchlist", json={"symbol": "AAPL"})
            fn = app.config["DAILY_BACKUP"]
            with patch.dict(os.environ, {"STOCK_BACKUP_DIR": str(outdir)}):
                self.assertTrue(fn(force=True))
                files = sorted(outdir.glob("stock-*.db"))
                self.assertEqual(len(files), 1)
                from db import Store as _Store
                self.assertEqual(_Store(files[0]).watchlist(0), ["AAPL"])
                self.assertFalse(fn())  # fresh + throttled
                old_time = time.time() - 25 * 3600
                os.utime(files[0], (old_time, old_time))
                # force bypasses throttle; due-check would also pass now
                self.assertTrue(fn(force=True))
                self.assertEqual(len(list(outdir.glob("stock-*.db"))), 2)
            del client, app
            gc.collect()  # release SQLite handles before Windows temp cleanup


class TestRetentionPruning(unittest.TestCase):
    def test_prune_old_live_and_audit_keeps_backfill(self):
        import sqlite3
        from datetime import date, timedelta

        from db import Store

        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        store = Store(f.name)
        old = (date.today() - timedelta(days=500)).isoformat()
        recent = (date.today() - timedelta(days=5)).isoformat()
        base = {"symbol": "AAPL", "horizon_days": 30, "base_price": 100.0,
                "predicted_price": 105.0, "signal": "Bullish",
                "confidence": "Medium", "user_id": 0}
        older = (date.today() - timedelta(days=530)).isoformat()
        store.log_predictions([
            {**base, "as_of_date": old, "source": "live"},
            {**base, "as_of_date": recent, "source": "live"},
            {**base, "as_of_date": older, "source": "backfill"},
        ])
        store.log_action(0, "login")
        conn = sqlite3.connect(f.name)
        conn.execute("UPDATE audit_log SET created_at = '2000-01-01 00:00:00'")
        conn.commit(); conn.close()
        out = store.prune_logs()
        self.assertEqual(out["predictions_pruned"], 1)
        self.assertEqual(out["audit_pruned"], 1)
        remaining = store.prediction_log()
        self.assertEqual(len(remaining), 2)  # recent live + old backfill kept
        self.assertEqual(store.audit_log(0), [])


if __name__ == "__main__":
    unittest.main()
