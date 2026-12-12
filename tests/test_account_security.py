import tempfile
import unittest

from app import create_app
from market import MarketEngine


class TestAccountSecurity(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.app = create_app(db_path=f.name, market=MarketEngine(), start_live=False)
        self.alice = self.app.test_client()
        self.alice.post("/register", data={"username": "alice", "password": "password123"})
        self.alice.post("/api/watchlist", json={"symbol": "AAPL"})
        self.other = self.app.test_client()
        self.other.post("/login", data={"username": "alice", "password": "password123"})

    def test_password_change_revokes_other_session(self):
        bad = self.alice.post("/api/account/password", json={
            "current_password": "nope-nope", "new_password": "newpassword1"})
        self.assertEqual(bad.status_code, 400)
        ok = self.alice.post("/api/account/password", json={
            "current_password": "password123", "new_password": "newpassword1"})
        self.assertEqual(ok.status_code, 200)
        # Other session is revoked; current session stays valid.
        self.assertEqual(self.other.get("/api/stocks").status_code, 401)
        self.assertEqual(self.alice.get("/api/stocks").status_code, 200)
        # Old password no longer works, new one does.
        fresh = self.app.test_client()
        self.assertEqual(fresh.post("/login", data={
            "username": "alice", "password": "password123"}).status_code, 401)
        self.assertEqual(fresh.post("/login", data={
            "username": "alice", "password": "newpassword1"}).status_code, 302)

    def test_revoke_sessions(self):
        self.alice.post("/api/account/revoke-sessions")
        self.assertEqual(self.other.get("/api/stocks").status_code, 401)
        self.assertEqual(self.alice.get("/api/stocks").status_code, 200)

    def test_delete_account(self):
        bad = self.alice.delete("/api/account", json={"password": "wrong-pass"})
        self.assertEqual(bad.status_code, 400)
        ok = self.alice.delete("/api/account", json={"password": "password123"})
        self.assertEqual(ok.status_code, 200)
        fresh = self.app.test_client()
        self.assertEqual(fresh.post("/login", data={
            "username": "alice", "password": "password123"}).status_code, 401)
        # Reclaiming the username starts clean (no legacy watchlist).
        fresh.post("/register", data={"username": "alice", "password": "password123"})
        self.assertEqual(fresh.get("/api/watchlist").get_json(), [])


if __name__ == "__main__":
    unittest.main()
