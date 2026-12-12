import tempfile
import unittest

from app import create_app
from db import Store
from market import MarketEngine


class TestSettings(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        f.close()
        self.db_path = f.name
        self.client = create_app(db_path=f.name, market=MarketEngine(),
                                 start_live=False, auth_required=False).test_client()

    def test_put_get_roundtrip_and_validation(self):
        res = self.client.put("/api/account/settings",
                              json={"theme": "light", "default_horizon": "7"})
        self.assertEqual(res.status_code, 200)
        got = self.client.get("/api/account/settings").get_json()
        self.assertEqual(got, {"theme": "light", "default_horizon": "7"})
        self.assertEqual(self.client.put("/api/account/settings",
                                         json={"nope": "x"}).status_code, 400)
        self.assertEqual(self.client.put("/api/account/settings",
                                         json={"theme": "purple"}).status_code, 400)
        self.assertEqual(self.client.get("/settings").status_code, 200)

    def test_store_isolation(self):
        store = Store(self.db_path)
        store.set_setting(1, "theme", "light")
        store.set_setting(2, "theme", "dark")
        self.assertEqual(store.get_setting(1, "theme"), "light")
        self.assertEqual(store.get_setting(2, "theme"), "dark")
        self.assertEqual(store.get_setting(2, "missing", "fallback"), "fallback")


if __name__ == "__main__":
    unittest.main()
