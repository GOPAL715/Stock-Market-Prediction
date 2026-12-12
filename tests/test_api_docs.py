import tempfile
import unittest

from app import create_app
from market import MarketEngine


class TestApiDocs(unittest.TestCase):
    def test_docs_inventory(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        c = create_app(db_path=f.name, market=MarketEngine(), start_live=False,
                       auth_required=False).test_client()
        rows = c.get("/api/docs.json").get_json()
        self.assertGreaterEqual(len(rows), 50)
        paths = {r["path"] for r in rows}
        self.assertIn("/api/stocks/<symbol>/prediction?horizon=", paths)
        self.assertIn("/api/portfolio/tax-buckets", paths)
        self.assertEqual(c.get("/api-docs").status_code, 200)


if __name__ == "__main__":
    unittest.main()
