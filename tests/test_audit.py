import tempfile
import unittest

from app import create_app
from market import MarketEngine


class TestAuditLog(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.app = create_app(db_path=f.name, market=MarketEngine(), start_live=False)
        self.client = self.app.test_client()

    def test_actions_recorded_and_isolated(self):
        self.client.post("/register", data={"username": "alice", "password": "password123"})
        key = self.client.post("/api/account/api-keys", json={"name": "k"}).get_json()
        self.client.delete(f"/api/account/api-keys/{key['id']}")
        self.client.post("/api/import", json={"watchlist": ["AAPL"]})
        rows = self.client.get("/api/account/audit-log").get_json()
        actions = [r["action"] for r in rows]
        self.assertIn("register", actions)
        self.assertIn("api_key_created", actions)
        self.assertIn("api_key_revoked", actions)
        self.assertIn("import", actions)
        # Bob sees none of Alice's audit trail.
        self.client.get("/logout")
        self.client.post("/register", data={"username": "bob", "password": "password456"})
        bob_rows = self.client.get("/api/account/audit-log").get_json()
        self.assertEqual([r["action"] for r in bob_rows], ["register"])


if __name__ == "__main__":
    unittest.main()
