import tempfile
import unittest

from db import Store
from workspaces import PERMISSIONS, ROLE_RANK, ROLES, role_allows


class RoleMatrixTests(unittest.TestCase):
    def test_parameterised_role_matrix(self):
        for role in ROLES:
            for action, required in PERMISSIONS.items():
                self.assertEqual(
                    role_allows(role, action),
                    ROLE_RANK[role] >= ROLE_RANK[required],
                    f"{role} {action}")
        self.assertFalse(role_allows("viewer", "invite_member"))
        self.assertTrue(role_allows("editor", "edit_data"))
        self.assertTrue(role_allows("admin", "delete_workspace"))
        self.assertFalse(role_allows("nope", "read"))
        self.assertFalse(role_allows("admin", "unknown_action"))


class WorkspaceStoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        self.store = Store(tmp.name)

    def test_default_workspace_backfill_is_idempotent(self):
        ws = self.store.default_workspace_for(0)
        self.assertEqual(ws["name"], "Personal")
        self.assertEqual(self.store.workspace_member(ws["id"], 0)["role"], "admin")
        self.assertEqual(self.store.default_workspace_for(0)["id"], ws["id"])
        # A fresh Store over the same DB does not duplicate memberships.
        again = Store(self.store.path)
        self.assertEqual(again.default_workspace_for(0)["id"], ws["id"])
        self.assertEqual(len([w for w in again.workspaces_for_user(0)]), 1)

    def test_invite_accept_and_duplicate(self):
        ws = self.store.create_workspace(1, "Team")
        inv = self.store.create_workspace_invite(ws["id"], role="editor", invited_by=1)
        member = self.store.accept_workspace_invite(inv["token"], 2)
        self.assertEqual((member["user_id"], member["role"]), (2, "editor"))
        self.assertIn(ws["id"], [w["id"] for w in self.store.workspaces_for_user(2)])
        with self.assertRaises(ValueError):
            self.store.accept_workspace_invite(inv["token"], 2)

    def test_expired_invite_rejected(self):
        ws = self.store.create_workspace(1, "Team")
        inv = self.store.create_workspace_invite(ws["id"], role="viewer", invited_by=1)
        with self.store._connect() as conn:
            conn.execute("UPDATE workspace_invites SET expires_at = '2020-01-01T00:00:00' "
                         "WHERE token = ?", (inv["token"],))
        with self.assertRaises(ValueError):
            self.store.accept_workspace_invite(inv["token"], 3)
        self.assertIsNone(self.store.workspace_member(ws["id"], 3))


class WorkspaceApiTests(unittest.TestCase):
    def setUp(self):
        from app import create_app
        from market import MarketEngine
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        self.app = create_app(db_path=tmp.name, market=MarketEngine(mode="simulated"),
                              start_live=False, auth_required=False)
        self.client = self.app.test_client()
        self.store = self.app.config["STORE"]

    def test_cross_tenant_is_404_and_role_is_403(self):
        mine = self.store.create_workspace(0, "Mine")
        theirs = self.store.create_workspace(999, "Theirs")
        self.assertEqual(self.client.get(f"/api/workspaces/{theirs['id']}").status_code, 404)
        self.assertEqual(self.client.get(f"/api/workspaces/{mine['id']}").status_code, 200)
        self.store.add_workspace_member(mine["id"], 0, "viewer")
        denied = self.client.post(f"/api/workspaces/{mine['id']}/invites",
                                  json={"role": "viewer"})
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(denied.get_json()["code"], "forbidden")
        # viewer can still read
        self.assertEqual(self.client.get(f"/api/workspaces/{mine['id']}").status_code, 200)

    def test_create_list_invite_accept(self):
        created = self.client.post("/api/workspaces", json={"name": "Team"})
        self.assertEqual(created.status_code, 201)
        ws_id = created.get_json()["workspace"]["id"]
        self.assertIn(ws_id, [w["id"] for w in
                              self.client.get("/api/workspaces").get_json()["workspaces"]])
        inv = self.client.post(f"/api/workspaces/{ws_id}/invites",
                               json={"role": "editor"}).get_json()["invite"]
        accepted = self.client.post("/api/workspaces/accept", json={"token": inv["token"]})
        self.assertEqual(accepted.status_code, 200)
        # Already an admin: accepting an editor invite never downgrades.
        self.assertEqual(accepted.get_json()["member"]["role"], "admin")
        self.assertEqual(self.client.post("/api/workspaces/accept",
                                          json={"token": "nope"}).status_code, 404)
        detail = self.client.get(f"/api/workspaces/{ws_id}").get_json()
        self.assertEqual(detail["role"], "admin")

    def test_last_admin_guard_and_member_removal(self):
        ws = self.store.default_workspace_for(0)
        demote = self.client.patch(f"/api/workspaces/{ws['id']}/members/0",
                                   json={"role": "viewer"})
        self.assertEqual(demote.status_code, 400)
        self.store.add_workspace_member(ws["id"], 0, "admin")
        self.assertEqual(self.client.delete(
            f"/api/workspaces/{ws['id']}/members/0").status_code, 200)
        self.assertEqual(self.client.delete(
            f"/api/workspaces/{ws['id']}/members/0").status_code, 404)

    def test_scoping_decision_is_documented(self):
        from pathlib import Path
        root = Path(__file__).resolve().parent.parent
        body = (root / "docs" / "workspaces.md").read_text(encoding="utf-8")
        self.assertIn("full data boundary", body)
        self.assertIn("membership-based sharing", body)
        self.assertIn("workspace_id", body)


if __name__ == "__main__":
    unittest.main()
