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

## Follow-up work

The data-boundary rollout is intentionally additive and will be delivered in
separate issues.

1. Add nullable `workspace_id` columns and indexes to each user-owned table.
2. Backfill each user's existing records into that user's personal workspace.
3. Require a workspace context on reads and writes, with membership checks at
   the route boundary.
4. Add one cross-workspace isolation test for every scoped table.
5. Keep share links explicitly read-only and scoped to their workspace.

Until these follow-ups are complete, the workspace membership layer does not
make legacy user-owned data visible to other members.
