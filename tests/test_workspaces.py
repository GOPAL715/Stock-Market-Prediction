import tempfile
import unittest

from workspaces import WorkspaceStore


class WorkspaceTests(unittest.TestCase):
    def test_cross_tenant_access_denied_and_roles(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        ws = WorkspaceStore(tmp.name)
        w1 = ws.create_workspace("Alpha", owner_id=1)
        w2 = ws.create_workspace("Beta", owner_id=2)
        ws.add_member(w1, user_id=3, role="viewer")
        self.assertTrue(ws.check_access(w1, 1, "admin"))
        self.assertTrue(ws.check_access(w1, 3, "viewer"))
        self.assertFalse(ws.check_access(w1, 3, "editor"))
        self.assertFalse(ws.check_access(w1, 2, "viewer"))  # cross-tenant denied
        self.assertFalse(ws.check_access(w2, 1, "viewer"))


if __name__ == "__main__":
    unittest.main()
