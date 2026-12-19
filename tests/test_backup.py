import tempfile
import unittest
from pathlib import Path

from scripts.backup import encrypt_backup, restore_backup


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
