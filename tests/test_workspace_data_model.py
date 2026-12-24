import sqlite3
import tempfile
import unittest

from db import WORKSPACE_SCOPED_TABLES, Store


def _temp_db():
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    return tmp.name


class WorkspaceSchemaTests(unittest.TestCase):
    def test_fresh_database_has_nullable_workspace_column_and_index(self):
        store = Store(_temp_db())
        with store._connect() as conn:
            for table in WORKSPACE_SCOPED_TABLES:
                cols = {r[1]: r for r in conn.execute(
                    f"PRAGMA table_info({table})")}
                self.assertIn("workspace_id", cols, table)
                self.assertEqual(cols["workspace_id"][3], 0,  # NOT NULL flag
                                 f"{table}.workspace_id must be nullable")
                indexes = [r[1] for r in conn.execute(
                    f"PRAGMA index_list({table})")]
                self.assertIn(f"idx_{table}_workspace", indexes, table)

    def test_legacy_database_columns_and_backfill_are_additive(self):
        path = _temp_db()
        conn = sqlite3.connect(path)
        conn.executescript("""
            CREATE TABLE users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            INSERT INTO users (id, username, password_hash)
                VALUES (1, 'alice', 'x');
            CREATE TABLE watchlist (
                user_id INTEGER NOT NULL DEFAULT 0,
                symbol TEXT NOT NULL,
                added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (user_id, symbol)
            );
            INSERT INTO watchlist (user_id, symbol) VALUES (0, 'AAPL');
            INSERT INTO watchlist (user_id, symbol) VALUES (1, 'MSFT');
            CREATE TABLE holdings (
                user_id INTEGER NOT NULL DEFAULT 0,
                symbol TEXT NOT NULL,
                qty REAL NOT NULL,
                avg_buy_price REAL NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (user_id, symbol)
            );
            INSERT INTO holdings (user_id, symbol, qty, avg_buy_price)
                VALUES (1, 'MSFT', 2, 100);
            CREATE TABLE alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                condition TEXT NOT NULL,
                target_price REAL NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                user_id INTEGER NOT NULL DEFAULT 0,
                active INTEGER NOT NULL DEFAULT 1,
                triggered_at TEXT,
                triggered_price REAL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            INSERT INTO alerts (symbol, condition, target_price, user_id)
                VALUES ('AAPL', 'above', 200, 1);
            CREATE TABLE prediction_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                as_of_date TEXT NOT NULL,
                horizon_days INTEGER NOT NULL,
                base_price REAL NOT NULL,
                predicted_price REAL NOT NULL,
                signal TEXT NOT NULL DEFAULT '',
                confidence TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL DEFAULT 'live',
                user_id INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            INSERT INTO prediction_log
                (symbol, as_of_date, horizon_days, base_price,
                 predicted_price, user_id)
                VALUES ('MSFT', '2026-01-01', 30, 100, 110, 1);
        """)
        conn.commit()
        conn.close()

        store = Store(path)
        ws0 = store.default_workspace_for(0)
        ws1 = store.default_workspace_for(1)
        self.assertNotEqual(ws0["id"], ws1["id"])
        with store._connect() as conn:
            watch = dict(conn.execute(
                "SELECT symbol, workspace_id FROM watchlist").fetchall())
            self.assertEqual(watch["AAPL"], ws0["id"])
            self.assertEqual(watch["MSFT"], ws1["id"])
            self.assertEqual(conn.execute(
                "SELECT workspace_id FROM holdings WHERE symbol = 'MSFT'"
            ).fetchone()[0], ws1["id"])
            self.assertEqual(conn.execute(
                "SELECT workspace_id FROM alerts WHERE symbol = 'AAPL'"
            ).fetchone()[0], ws1["id"])
            self.assertEqual(conn.execute(
                "SELECT workspace_id FROM prediction_log WHERE symbol = 'MSFT'"
            ).fetchone()[0], ws1["id"])
            # Existing data is preserved.
            self.assertEqual(store.watchlist(user_id=0), ["AAPL"])
            self.assertEqual(store.watchlist(user_id=1), ["MSFT"])
            self.assertEqual(store.holdings(user_id=1)[0]["qty"], 2)

        # Reopening is idempotent and does not duplicate workspaces.
        again = Store(path)
        with again._connect() as conn:
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM workspaces").fetchone()[0], 2)
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM watchlist WHERE workspace_id IS NULL"
            ).fetchone()[0], 0)

    def test_backfill_only_touches_nulls_and_can_run_again(self):
        store = Store(_temp_db())
        ws = store.default_workspace_for(0)
        with store._connect() as conn:
            conn.execute(
                "INSERT INTO watchlist (user_id, symbol) VALUES (0, 'AAPL')")
            conn.execute(
                "INSERT INTO watchlist (user_id, symbol, workspace_id) "
                "VALUES (0, 'MSFT', ?)", (ws["id"],))
        with store._connect() as conn:
            store._backfill_workspace_columns(conn)
            rows = dict(conn.execute(
                "SELECT symbol, workspace_id FROM watchlist").fetchall())
        self.assertEqual(rows, {"AAPL": ws["id"], "MSFT": ws["id"]})

    def test_create_user_has_personal_workspace_and_claims_legacy_workspace(self):
        store = Store(_temp_db())
        with store._connect() as conn:
            conn.execute(
                "INSERT INTO watchlist (user_id, symbol) VALUES (0, 'AAPL')")
        uid = store.create_user("alice", "hash")
        rows = store.workspaces_for_user(uid)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["name"], "Personal")
        self.assertEqual(rows[0]["role"], "admin")
        with store._connect() as conn:
            row = conn.execute(
                "SELECT user_id, workspace_id FROM watchlist "
                "WHERE symbol = 'AAPL'").fetchone()
        self.assertEqual(tuple(row), (uid, rows[0]["id"]))


if __name__ == "__main__":
    unittest.main()
