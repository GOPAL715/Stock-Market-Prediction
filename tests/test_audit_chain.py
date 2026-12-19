import sqlite3
import tempfile
import unittest

from audit_chain import AppendOnlyAuditLog


class AuditChainTests(unittest.TestCase):
    def test_tamper_detection(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        log = AppendOnlyAuditLog(tmp.name)
        log.append("alice", "create_key", {"id": 1})
        log.append("bob", "trade", {"symbol": "AAPL"})
        self.assertTrue(log.verify_chain())

        with sqlite3.connect(tmp.name) as conn:
            conn.execute("UPDATE audit_chain SET action = 'hacked' WHERE id = 1")
        self.assertFalse(log.verify_chain())


if __name__ == "__main__":
    unittest.main()
