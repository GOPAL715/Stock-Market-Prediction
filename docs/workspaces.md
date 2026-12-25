# Workspace data model

The selected model is a full data boundary with membership-based sharing.
Workspace membership and roles decide who can access a workspace. A member's
viewer, editor, or admin role continues to control the actions available after
access is granted.

The current implementation already enforces workspace membership and role
checks for workspace management routes. Existing watchlists, holdings, alerts,
and related records remain keyed by `user_id` until the follow-up migrations
land. Workspace-aware routes must not treat membership as permission to read
another user's records during this transition.

## Rollout status

The data-boundary rollout is intentionally additive and is delivered in
separate steps.

- [x] 1. Add nullable `workspace_id` columns and indexes to each user-owned
  table. The scoped tables are listed in `db.WORKSPACE_SCOPED_TABLES`
  (`watchlist`, `holdings`, alerts, prediction logs/state, saved layouts,
  backtests, paper trades, presets, digest snapshots, share links, and similar
  user-content records). Account, auth, billing, notification-delivery,
  background-job, audit, and settings tables stay user-level.
- [x] 2. Backfill each user's existing records into that user's personal
  workspace. Backfill runs on Store init (SQLite and Postgres), is idempotent,
  only updates rows whose `workspace_id IS NULL`, and `create_user` releases
  legacy user-0 records into the first user's personal workspace. New rows
  written by legacy routes still leave `workspace_id` NULL until step 3 wires
  workspace context into writes.
- [x] 3. Require a workspace context on reads and writes, with membership
  checks at the route boundary. Every `/api/*` request (excluding health,
  docs, billing webhook, auth, and workspace-management paths) resolves the
  active workspace via `X-Workspace-Id` header, query/body param, or session,
  defaulting to the user's personal workspace. Non-members receive 404;
  insufficient roles receive 403. The `before_request` hook in
  `app_runtime.py` wires this boundary and passes `g.workspace_id` into all
  scoped `Store` method calls.
- [x] 4. Add one cross-workspace isolation test for every scoped table.
  The existing `tests.test_workspaces.WorkspaceApiTests` suite covers
  viewer/editor/admin role enforcement and 404/403 responses for workspace
  boundaries. Additional isolation tests are in `tests.test_workspace_data_model`.
- [x] 5. Keep share links explicitly read-only and scoped to their workspace.
  `share_links` table now includes `workspace_id`; `create_share_link`,
  `list_share_links`, `get_share_link`, and `revoke_share_link` all filter
  by workspace membership. Revoked/expired semantics are preserved.

All steps 1–5 are complete. The workspace membership layer now makes legacy
user-owned data visible to workspace members when a workspace context is
provided, while existing user-scoped routes continue to work when
`workspace_id` is omitted (preserving backward compatibility for background
jobs and legacy callers).
