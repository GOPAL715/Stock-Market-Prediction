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
- [ ] 3. Require a workspace context on reads and writes, with membership
  checks at the route boundary.
- [ ] 4. Add one cross-workspace isolation test for every scoped table.
- [ ] 5. Keep share links explicitly read-only and scoped to their workspace.

Until steps 3-5 are complete, the workspace membership layer does not make
legacy user-owned data visible to other members, and existing user-scoped
routes keep their current behavior.
