"""Hash-chained append-only audit log with tamper detection (5.6)."""
import hashlib
import json
import sqlite3


class AppendOnlyAuditLog:
    def __init__(self, db_path):
        self.db_path = str(db_path)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS audit_chain ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, actor TEXT NOT NULL, action TEXT NOT NULL, "
                "payload TEXT NOT NULL, prev_hash TEXT NOT NULL, entry_hash TEXT NOT NULL)"
            )

    def append(self, actor, action, payload):
        p_str = json.dumps(payload, sort_keys=True)
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute("SELECT entry_hash FROM audit_chain ORDER BY id DESC LIMIT 1").fetchone()
            prev = row[0] if row else ("0" * 64)
            eh = hashlib.sha256(f"{prev}|{actor}|{action}|{p_str}".encode("utf-8")).hexdigest()
            conn.execute(
                "INSERT INTO audit_chain (actor, action, payload, prev_hash, entry_hash) VALUES (?, ?, ?, ?, ?)",
                (str(actor), str(action), p_str, prev, eh),
            )
            return eh

    def verify_chain(self):
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(
                "SELECT actor, action, payload, prev_hash, entry_hash FROM audit_chain ORDER BY id ASC"
            ).fetchall()
        expected_prev = "0" * 64
        for actor, action, payload, prev, eh in rows:
            if prev != expected_prev:
                return False
            calc = hashlib.sha256(f"{prev}|{actor}|{action}|{payload}".encode("utf-8")).hexdigest()
            if calc != eh:
                return False
            expected_prev = eh
        return True
