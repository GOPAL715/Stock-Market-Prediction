import tempfile
import unittest

from app import create_app
from market import MarketEngine


class TestApiKeys(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.app = create_app(db_path=f.name, market=MarketEngine(), start_live=False)
        self.alice = self.app.test_client()
        self.alice.post("/register", data={"username": "alice", "password": "password123"})
        self.alice.post("/api/portfolio", json={"symbol": "AAPL", "qty": 2, "buy_price": 100})

    def make_key(self, client=self.alice if False else None, name="k1"):
        client = client or self.alice
        return client.post("/api/account/api-keys", json={"name": name}).get_json()

    def test_key_authenticates_api(self):
        key = self.make_key()
        self.assertTrue(key["key"].startswith("stk_"))
        stranger = self.app.test_client()  # no session cookie
        res = stranger.get("/api/portfolio", headers={"X-API-Key": key["key"]})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["holdings"][0]["symbol"], "AAPL")
        self.assertEqual(stranger.get("/api/portfolio",
                                      headers={"X-API-Key": "stk_wrong"}).status_code, 401)

    def test_list_hides_plaintext_and_revoke(self):
        key = self.make_key()
        listing = self.alice.get("/api/account/api-keys")
        self.assertNotIn(key["key"], listing.get_data(as_text=True))
        self.assertNotIn("key_hash", listing.get_data(as_text=True))
        self.alice.delete(f"/api/account/api-keys/{key['id']}")
        stranger = self.app.test_client()
        self.assertEqual(stranger.get("/api/portfolio",
                                      headers={"X-API-Key": key["key"]}).status_code, 401)

    def test_key_scoped_to_owner(self):
        alice_key = self.make_key()
        bob = self.app.test_client()
        bob.post("/register", data={"username": "bob", "password": "password456"})
        bob.post("/api/portfolio", json={"symbol": "MSFT", "qty": 1, "buy_price": 100})
        bob_key = bob.post("/api/account/api-keys", json={"name": "b"}).get_json()
        stranger = self.app.test_client()
        alice_view = stranger.get("/api/portfolio",
                                  headers={"X-API-Key": alice_key["key"]}).get_json()
        bob_view = stranger.get("/api/portfolio",
                                headers={"X-API-Key": bob_key["key"]}).get_json()
        self.assertEqual(alice_view["holdings"][0]["symbol"], "AAPL")
        self.assertEqual(bob_view["holdings"][0]["symbol"], "MSFT")
        # Bob cannot delete Alice's key.
        self.assertEqual(bob.delete(
            f"/api/account/api-keys/{alice_key['id']}").status_code, 404)


if __name__ == "__main__":
    unittest.main()
