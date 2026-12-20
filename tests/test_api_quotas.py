import tempfile
import unittest

from api_quotas import QuotaTracker, generate_public_key
from db import Store


class ApiQuotasTests(unittest.TestCase):
    def test_boundary_quota_and_key_rotation(self):
        qt = QuotaTracker(daily_limit=2)
        k1 = generate_public_key()
        k2 = generate_public_key()
        self.assertNotEqual(k1, k2)
        self.assertTrue(qt.consume(k1, "2026-12-19"))
        self.assertTrue(qt.consume(k1, "2026-12-19"))
        self.assertFalse(qt.consume(k1, "2026-12-19"))  # boundary exceeded
        self.assertEqual(qt.remaining(k1, "2026-12-19"), 0)
        self.assertTrue(qt.consume(k2, "2026-12-19"))

    def test_store_quota_is_persistent_and_atomic(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        store = Store(tmp.name)
        self.assertEqual(store.consume_api_quota(1, "2026-12-19", 2), (True, 1))
        self.assertEqual(store.consume_api_quota(1, "2026-12-19", 2), (True, 2))
        self.assertEqual(store.consume_api_quota(1, "2026-12-19", 2), (False, 2))
        self.assertEqual(store.consume_api_quota(1, "2026-12-20", 2), (True, 1))


class ApiKeyQuotaAppTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        from app import create_app
        from market import MarketEngine
        self.app = create_app(db_path=tmp.name, market=MarketEngine(mode="simulated"),
                              start_live=False, auth_required=False)
        self.app.config["API_QUOTA_DAILY"] = 2
        self.client = self.app.test_client()
        created = self.client.post("/api/account/api-keys",
                                   json={"name": "quota-test"}).get_json()
        self.key = created["key"]
        self.key_id = created["id"]
        self.assertTrue(created["prefix"])
        self.assertNotIn(self.key, str(created["prefix"]))

    def _get(self, path="/api/health", key=None):
        return self.client.get(path, headers={"X-API-Key": key or self.key})

    def test_quota_boundary_returns_429_with_payload(self):
        r1 = self._get()
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1.headers["X-RateLimit-Limit"], "2")
        self.assertEqual(r1.headers["X-RateLimit-Remaining"], "1")
        self.assertEqual(self._get().status_code, 200)
        r3 = self._get()
        self.assertEqual(r3.status_code, 429)
        body = r3.get_json()
        self.assertEqual(body["code"], "quota_exceeded")
        self.assertEqual((body["limit"], body["used"]), (2, 2))
        self.assertIn("Retry-After", r3.headers)

    def test_plaintext_key_is_never_stored(self):
        store = self.app.config["STORE"]
        with store._connect() as conn:
            rows = conn.execute("SELECT * FROM api_keys").fetchall()
        dump = " ".join(str(v) for row in rows for v in tuple(row))
        self.assertNotIn(self.key, dump)
        listed = self.client.get("/api/account/api-keys").get_json()
        self.assertNotIn(self.key, str(listed))
        self.assertTrue(listed[0]["prefix"])

    def test_rotation_invalidates_old_key_immediately(self):
        rot = self.client.post(f"/api/account/api-keys/{self.key_id}/rotate")
        self.assertEqual(rot.status_code, 201)
        data = rot.get_json()
        self.assertNotEqual(data["key"], self.key)
        self.assertEqual(data["rotated_from"], self.key_id)
        self.assertEqual(self._get(key=self.key).status_code, 401)
        self.assertEqual(self._get(key=data["key"]).status_code, 200)
        ids = [k["id"] for k in self.client.get("/api/account/api-keys").get_json()]
        self.assertNotIn(self.key_id, ids)
        self.assertIn(data["id"], ids)


if __name__ == "__main__":
    unittest.main()
