import tempfile
import unittest

from app import create_app
from db import Store
from market import MarketEngine


class TestWatchlistGroups(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.db_path = f.name
        self.client = create_app(db_path=f.name, market=MarketEngine(),
                                 start_live=False, auth_required=False).test_client()

    def test_crud_flow(self):
        res = self.client.post("/api/watchlist/groups", json={"name": "Tech"})
        self.assertEqual(res.status_code, 201)
        gid = res.get_json()["id"]
        self.assertEqual(self.client.post("/api/watchlist/groups",
                                          json={"name": "Tech"}).status_code, 400)
        self.assertEqual(self.client.post(f"/api/watchlist/groups/{gid}/members",
                                          json={"symbol": "AAPL"}).status_code, 201)
        self.client.post(f"/api/watchlist/groups/{gid}/members", json={"symbol": "MSFT"})
        self.assertEqual(self.client.post(f"/api/watchlist/groups/{gid}/members",
                                          json={"symbol": "NOPE"}).status_code, 400)
        groups = self.client.get("/api/watchlist/groups").get_json()
        self.assertEqual(groups[0]["symbols"], ["AAPL", "MSFT"])
        out = self.client.delete(f"/api/watchlist/groups/{gid}/members/AAPL").get_json()
        self.assertEqual(out["symbols"], ["MSFT"])
        self.assertEqual(self.client.delete(f"/api/watchlist/groups/{gid}").status_code, 200)
        self.assertEqual(self.client.get("/api/watchlist/groups").get_json(), [])
        self.assertEqual(self.client.delete("/api/watchlist/groups/9999").status_code, 404)

    def test_store_isolation(self):
        store = Store(self.db_path)
        g1 = store.create_group(1, "Mine")
        store.group_add_member(g1["id"], 1, "AAPL")
        self.assertIsNone(store.group(g1["id"], 2))
        self.assertFalse(store.group_add_member(g1["id"], 2, "MSFT"))
        self.assertEqual(store.groups(2), [])


if __name__ == "__main__":
    unittest.main()
