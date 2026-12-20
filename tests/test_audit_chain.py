import tempfile
import unittest
from unittest import mock

from audit_chain import AppendOnlyAuditLog
from db import Store


class AuditChainTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        self.path = tmp.name
        self.store = Store(self.path)

    def test_chain_verifies_and_detects_tampering(self):
        a = self.store.audit_append(0, "alice", "settings_changed", target="theme",
                                   before={"theme": "dark"}, after={"theme": "light"})
        b = self.store.audit_append(0, "alice", "paper_trade", target="12",
                                   payload={"symbol": "AAPL"})
        self.assertEqual(b["prev_hash"], a["entry_hash"])
        ok, bad = self.store.verify_audit_chain()
        self.assertTrue(ok)
        self.assertIsNone(bad)
        with self.store._connect() as conn:
            conn.execute("UPDATE audit_chain SET payload = '{\"symbol\": \"MSFT\"}' "
                         "WHERE id = ?", (b["id"],))
        ok, bad = self.store.verify_audit_chain()
        self.assertFalse(ok)
        self.assertEqual(bad, b["id"])

    def test_reads_are_user_scoped_and_paginated(self):
        for i in range(3):
            self.store.audit_append(1, "u1", f"act{i}", target=str(i))
        self.store.audit_append(2, "u2", "other")
        page1 = self.store.audit_entries(1, limit=2)
        self.assertEqual([e["action"] for e in page1["entries"]], ["act2", "act1"])
        self.assertIsNotNone(page1["next_before_id"])
        page2 = self.store.audit_entries(1, limit=2,
                                        before_id=page1["next_before_id"])
        self.assertEqual([e["action"] for e in page2["entries"]], ["act0"])
        self.assertIsNone(page2["next_before_id"])
        self.assertNotIn("other", [e["action"] for e in page2["entries"]])
        only = self.store.audit_entries(1, action="act1")
        self.assertEqual([e["action"] for e in only["entries"]], ["act1"])

    def test_legacy_wrapper_uses_store_chain(self):
        log = AppendOnlyAuditLog(self.path)
        eh = log.append("alice", "login", {"ip": "x"})
        self.assertEqual(len(eh), 64)
        self.assertTrue(log.verify_chain())


class AuditAppIntegrationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        from app import create_app
        from market import MarketEngine
        self.app = create_app(db_path=tmp.name, market=MarketEngine(mode="simulated"),
                              start_live=False, auth_required=False)
        self.client = self.app.test_client()

    def test_settings_change_is_chained_and_readable(self):
        self.client.put("/api/account/settings", json={"theme": "light"})
        entries = self.client.get("/api/account/audit-chain").get_json()["entries"]
        self.assertEqual(entries[0]["action"], "settings_changed")
        self.assertTrue(self.client.get("/api/account/audit-chain/verify").get_json()["ok"])

    def test_audit_failure_never_blocks_the_request(self):
        with mock.patch.object(Store, "audit_append", side_effect=RuntimeError("disk full")):
            res = self.client.put("/api/account/settings", json={"theme": "dark"})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["theme"], "dark")


if __name__ == "__main__":
    unittest.main()
