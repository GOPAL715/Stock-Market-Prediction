"""Multi-user workspaces and RBAC roles (5.5)."""
import sqlite3

ROLE_RANK = {"viewer": 1, "editor": 2, "admin": 3}


class WorkspaceStore:
    def __init__(self, db_path):
        self.db_path = str(db_path)
        with sqlite3.connect(self.db_path) as conn:
            conn.executescript(
                "CREATE TABLE IF NOT EXISTS workspaces (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL);"
                "CREATE TABLE IF NOT EXISTS workspace_members (workspace_id INTEGER NOT NULL, user_id INTEGER NOT NULL, "
                "role TEXT NOT NULL, PRIMARY KEY (workspace_id, user_id));"
            )

    def create_workspace(self, name, owner_id):
        with sqlite3.connect(self.db_path) as conn:
            cur = conn.execute("INSERT INTO workspaces (name) VALUES (?)", (name,))
            ws_id = cur.lastrowid
            conn.execute("INSERT INTO workspace_members (workspace_id, user_id, role) VALUES (?, ?, 'admin')",
                         (ws_id, int(owner_id)))
            return ws_id

    def add_member(self, workspace_id, user_id, role="viewer"):
        if role not in ROLE_RANK:
            raise ValueError(f"Invalid role: {role}")
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("INSERT OR REPLACE INTO workspace_members (workspace_id, user_id, role) VALUES (?, ?, ?)",
                         (int(workspace_id), int(user_id), role))

    def check_access(self, workspace_id, user_id, required_role="viewer"):
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT role FROM workspace_members WHERE workspace_id = ? AND user_id = ?",
                (int(workspace_id), int(user_id)),
            ).fetchone()
        if not row:
            return False
        return ROLE_RANK.get(row[0], 0) >= ROLE_RANK.get(required_role, 1)
