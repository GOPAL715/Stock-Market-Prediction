import sqlite3
import tempfile
import unittest
from pathlib import Path

from db import Store


class TestNiftyWorkspaceIsolation(unittest.TestCase):
    def test_backup_and_restore_preserves_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            src_db = Path(tmp) / "src.db"
            bak_db = Path(tmp) / "backup.db"
            store = Store(str(src_db))
            uid = store.create_user("alice", "hash123")
            self.assertGreater(uid, 0)

            src_conn = sqlite3.connect(src_db)
            bak_conn = sqlite3.connect(bak_db)
            try:
                src_conn.backup(bak_conn)
            finally:
                bak_conn.close()
                src_conn.close()

            restored = Store(str(bak_db))
            user = restored.get_user_by_name("alice")
            self.assertIsNotNone(user)
            self.assertEqual(user["username"], "alice")


if __name__ == "__main__":
    unittest.main()
