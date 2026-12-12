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


if __name__ == "__main__":
    unittest.main()
