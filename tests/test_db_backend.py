import os
import tempfile
import threading
import unittest

from db import (
    PostgresStore,
    Store,
    adapt_sql_for_postgres,
    get_store,
    is_postgres_url,
    schema_statements,
)

PG_URL = os.environ.get("STOCK_TEST_DATABASE_URL", "")


class DbBackendTests(unittest.TestCase):
    def test_adapt_sql_for_postgres(self):
        sql = ("CREATE TABLE t (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT); "
               "SELECT * FROM t WHERE id = ?")
        pg = adapt_sql_for_postgres(sql)
        self.assertIn("SERIAL PRIMARY KEY", pg)
        self.assertIn("WHERE id = %s", pg)
        self.assertNotIn("?", pg)
        self.assertNotIn("AUTOINCREMENT", pg)

    def test_insert_variants_are_rewritten(self):
        rep = adapt_sql_for_postgres(
            "INSERT OR REPLACE INTO settings (user_id, key, value) VALUES (?, ?, ?)")
        self.assertIn("ON CONFLICT (user_id, key) DO UPDATE SET", rep)
        self.assertIn("DO UPDATE SET", rep)
        self.assertIn("key = excluded.key", rep)
        self.assertIn("%s", rep)
        cache = adapt_sql_for_postgres(
            "INSERT OR REPLACE INTO prediction_cache (symbol, payload) VALUES (?, ?)")
        self.assertIn("ON CONFLICT (symbol) DO UPDATE SET", cache)
        ign = adapt_sql_for_postgres(
            "INSERT OR IGNORE INTO watchlist (user_id, symbol) VALUES (?, ?)")
        self.assertIn("ON CONFLICT DO NOTHING", ign)

    def test_get_store_defaults_to_sqlite(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        old = os.environ.pop("STOCK_DATABASE_URL", None)
        try:
            s = get_store(tmp.name)
            self.assertIsInstance(s, Store)
            self.assertEqual(s.dialect, "sqlite")
        finally:
            if old is not None:
                os.environ["STOCK_DATABASE_URL"] = old
        self.assertTrue(is_postgres_url("postgresql://x"))
        self.assertFalse(is_postgres_url("sqlite:///x"))

    def test_migration_runner_is_ordered_and_idempotent(self):
        statements = schema_statements()
        self.assertGreater(len(statements), 20)
        self.assertTrue(all(s.upper().startswith("CREATE") for s in statements))
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        Store(tmp.name)
        s1 = Store(tmp.name)
        with s1._connect() as conn:
            versions = [r[0] for r in conn.execute(
                "SELECT version FROM schema_migrations ORDER BY version")]
        self.assertEqual(versions, list(range(1, len(statements) + 1)))
        # Re-running the migration applies nothing new.
        with s1._connect() as conn:
            s1.migrate(conn)
            again = conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0]
        self.assertEqual(again, len(statements))

    def test_sqlite_wal_allows_two_writers(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        first = Store(tmp.name)
        second = Store(tmp.name)
        with first._connect() as conn:
            self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            self.assertEqual(conn.execute("PRAGMA busy_timeout").fetchone()[0], 5000)
            self.assertEqual(conn.execute("PRAGMA synchronous").fetchone()[0], 1)

        start = threading.Barrier(2)
        errors = []

        def writer(store, prefix):
            try:
                start.wait(timeout=5)
                for i in range(20):
                    store.set_setting(0, f"{prefix}_{i}", str(i))
            except Exception as exc:  # noqa: BLE001 - report thread failures
                errors.append(exc)

        threads = [
            threading.Thread(target=writer, args=(first, "left")),
            threading.Thread(target=writer, args=(second, "right")),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(errors, [])
        self.assertEqual(len(first.settings(0)), 40)


@unittest.skipUnless(PG_URL, "set STOCK_TEST_DATABASE_URL to run Postgres parity")
class PostgresParityTests(unittest.TestCase):
    def setUp(self):
        try:
            import psycopg  # noqa: F401
        except ImportError:
            self.skipTest("psycopg is not installed")
        self.store = PostgresStore(PG_URL)

    def test_basic_store_operations_match_sqlite(self):
        with self.store._connect() as conn:
            for table in ("paper_trades", "user_settings", "audit_log"):
                conn.execute(f"DELETE FROM {table}")
        user_id = self.store.create_user("pg_parity", "hash")
        self.store.watchlist_add("AAPL", user_id=user_id)
        self.assertEqual(self.store.watchlist(user_id=user_id), ["AAPL"])
        self.store.set_setting(user_id, "theme", "dark")
        self.assertEqual(self.store.get_setting(user_id, "theme"), "dark")
        self.store.set_setting(user_id, "theme", "light")
        self.assertEqual(self.store.get_setting(user_id, "theme"), "light")


if __name__ == "__main__":
    unittest.main()
