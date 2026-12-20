import tempfile
import unittest

from app import create_app
from market import MarketEngine


class ShareLinksTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        self.app = create_app(db_path=tmp.name, market=MarketEngine(mode="simulated"),
                              start_live=False, auth_required=False)
        self.client = self.app.test_client()

    def test_share_link_lifecycle_pii_tamper_expiry_revoke(self):
        resp = self.client.post("/api/share", json={
            "kind": "forecast",
            "payload": {"symbol": "AAPL", "price": 195.0, "email": "secret@example.com", "user_id": 42},
            "ttl_hours": 24,
        })
        self.assertEqual(resp.status_code, 201)
        data = resp.get_json()
        token = data["token"]
        token_id = data["token_id"]

        # Public read-only view strips PII
        view = self.client.get(f"/share/{token}", headers={"Accept": "application/json"})
        self.assertEqual(view.status_code, 200)
        vjson = view.get_json()
        self.assertEqual(vjson["payload"]["symbol"], "AAPL")
        self.assertNotIn("email", vjson["payload"])
        self.assertNotIn("user_id", vjson["payload"])

        # Tampered token -> 403
        tampered = token[:-1] + ("A" if token[-1] != "A" else "B")
        self.assertEqual(self.client.get(f"/share/{tampered}").status_code, 403)

        # Revocation takes effect immediately -> 410
        rev = self.client.delete(f"/api/share/{token_id}")
        self.assertEqual(rev.status_code, 200)
        self.assertEqual(self.client.get(f"/share/{token}").status_code, 410)

        # Expired token -> 410
        resp2 = self.client.post("/api/share", json={"kind": "forecast", "payload": {"symbol": "MSFT"}})
        t2 = resp2.get_json()["token"]
        tid2 = resp2.get_json()["token_id"]
        with self.app.config["STORE"]._connect() as conn:
            conn.execute("UPDATE share_links SET expires_at = '2020-01-01T00:00:00' WHERE token_id = ?", (tid2,))
        self.assertEqual(self.client.get(f"/share/{t2}").status_code, 410)

    def test_nested_pii_is_stripped_recursively(self):
        resp = self.client.post("/api/share", json={
            "kind": "snapshot",
            "payload": {"nested": {"user": {"email": "a@b.c"}, "keep": 1},
                        "items": [{"token": "t0k", "ok": 2}],
                        "apiKey": "k"},
        })
        self.assertEqual(resp.status_code, 201)
        token = resp.get_json()["token"]
        payload = self.client.get(
            f"/share/{token}", headers={"Accept": "application/json"}).get_json()["payload"]
        self.assertEqual(payload["nested"], {"keep": 1})
        self.assertEqual(payload["items"], [{"ok": 2}])
        self.assertNotIn("apiKey", payload)
        self.assertEqual(payload["_schema"], 1)

    def test_revoke_is_user_scoped_and_audited(self):
        store = self.app.config["STORE"]
        store.create_share_link("someone-elses", 999, "snapshot", {"x": 1},
                                "2099-01-01T00:00:00")
        resp = self.client.delete("/api/share/someone-elses")
        self.assertEqual(resp.status_code, 404)
        self.assertFalse(store.get_share_link("someone-elses")["revoked"])

        made = self.client.post("/api/share", json={"kind": "snapshot", "payload": {"a": 1}})
        tid = made.get_json()["token_id"]
        self.assertEqual(self.client.delete(f"/api/share/{tid}").status_code, 200)
        actions = [row["action"] for row in store.audit_log(0)]
        self.assertIn("share_create", actions)
        self.assertIn("share_revoke", actions)

    def test_list_returns_only_own_links(self):
        store = self.app.config["STORE"]
        store.create_share_link("mine", 0, "snapshot", {"a": 1}, "2099-01-01T00:00:00")
        store.create_share_link("theirs", 999, "snapshot", {"b": 2}, "2099-01-01T00:00:00")
        ids = [l["token_id"] for l in self.client.get("/api/share").get_json()["links"]]
        self.assertIn("mine", ids)
        self.assertNotIn("theirs", ids)


if __name__ == "__main__":
    unittest.main()
