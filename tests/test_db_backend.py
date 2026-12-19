import os
import tempfile
import unittest

from db import Store, adapt_sql_for_postgres, get_store


class DbBackendTests(unittest.TestCase):
    def test_adapt_sql_for_postgres(self):
        sql = "CREATE TABLE t (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT); SELECT * FROM t WHERE id = ?"
        pg = adapt_sql_for_postgres(sql)
        self.assertIn("SERIAL PRIMARY KEY", pg)
        self.assertIn("WHERE id = %s", pg)
        self.assertNotIn("?", pg)

    def test_get_store_defaults_to_sqlite(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        old = os.environ.pop("STOCK_DATABASE_URL", None)
        try:
            s = get_store(tmp.name)
            self.assertIsInstance(s, Store)
        finally:
            if old is not None:
                os.environ["STOCK_DATABASE_URL"] = old


if __name__ == "__main__":
    unittest.main()
