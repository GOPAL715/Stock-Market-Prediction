import tempfile
import unittest
from pathlib import Path

from scripts.backup import encrypt_backup, restore_backup


class BackupCliTests(unittest.TestCase):
    def test_cli_entry_defined_after_main_guard_is_importable(self):
        from scripts.backup import main
        self.assertTrue(callable(main))

    def test_restore_refuses_to_overwrite_without_flag(self):
        from scripts.backup import restore
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "stock.db"
            db.write_bytes(b"existing")
            src = Path(td) / "src.db"
            src.write_bytes(b"new")
            with self.assertRaises(SystemExit):
                restore(db, src)
            self.assertEqual(db.read_bytes(), b"existing")

    def test_main_encrypt_roundtrip(self):
        import os
        import sqlite3
        from unittest import mock

        from scripts import backup as B

        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "stock.db"
            conn = sqlite3.connect(db)
            conn.execute("CREATE TABLE t (x INTEGER)")
            conn.execute("INSERT INTO t VALUES (7)")
            conn.commit()
            conn.close()
            out = Path(td) / "out"
            with mock.patch.dict(os.environ, {"STOCK_SECRET_KEY": "s3cret"}):
                self.assertEqual(B.main(["--db", str(db), "--outdir", str(out), "--encrypt"]), 0)
                enc = list(out.glob("*.db.enc"))
                self.assertEqual(len(enc), 1)
                self.assertTrue(enc[0].with_suffix(enc[0].suffix + ".sha256").exists())
                self.assertEqual(list(out.glob("*.db")), [])
                restored = Path(td) / "restored.db"
                self.assertEqual(B.main(["--db", str(restored), "--restore", str(enc[0]), "--encrypt"]), 0)
            conn = sqlite3.connect(restored)
            try:
                self.assertEqual(conn.execute("SELECT x FROM t").fetchone()[0], 7)
            finally:
                conn.close()


class EncryptedBackupTests(unittest.TestCase):
    def test_encrypt_restore_and_checksum_verification(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "stock.db"
            enc = Path(td) / "stock.db.enc"
            dst = Path(td) / "restored.db"
            src.write_bytes(b"SQLite format 3\x00test-data")
            sha = encrypt_backup(src, enc, "my-secret")
            self.assertNotEqual(enc.read_bytes(), src.read_bytes())
            got_sha = restore_backup(enc, dst, "my-secret", expected_sha256=sha)
            self.assertEqual(got_sha, sha)
            self.assertEqual(dst.read_bytes(), src.read_bytes())
            with self.assertRaises(ValueError):
                restore_backup(enc, dst, "my-secret", expected_sha256="badsha")


if __name__ == "__main__":
    unittest.main()
