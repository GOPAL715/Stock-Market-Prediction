"""Hash-chained append-only audit log with tamper detection (5.6).

Thin compatibility wrapper: the chain lives in ``db.Store`` (additive
``audit_chain`` table) so app writes, reads and verification all share one
implementation.
"""
from backend.db import Store


class AppendOnlyAuditLog:
    def __init__(self, db_path):
        self.store = Store(str(db_path))

    def append(self, actor, action, payload):
        return self.store.audit_append(0, actor, action, payload=payload)["entry_hash"]

    def verify_chain(self):
        return self.store.verify_audit_chain()[0]

