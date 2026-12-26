"""Multi-user workspace roles and permissions (5.5 / issue #26).

Role matrix (parameterised so tests can cover every combination):
  viewer  - read scoped data
  editor  - viewer + write data / create share links
  admin   - editor + invite, change roles, remove members, delete workspace
"""

ROLE_RANK = {"viewer": 1, "editor": 2, "admin": 3}
ROLES = tuple(ROLE_RANK)

PERMISSIONS = {
    "read": "viewer",
    "edit_data": "editor",
    "create_share": "editor",
    "invite_member": "admin",
    "change_role": "admin",
    "remove_member": "admin",
    "delete_workspace": "admin",
}

INVITE_TTL_HOURS = 72


def role_allows(role, action):
    """True when ``role`` meets the minimum role for ``action``."""
    required = PERMISSIONS.get(action)
    if required is None:
        return False
    return ROLE_RANK.get(str(role), 0) >= ROLE_RANK[required]


def require_role(role, action):
    if not role_allows(role, action):
        raise PermissionError(f"{role or 'none'} cannot {action}")
    return True


def invite_expires_at(ttl_hours=INVITE_TTL_HOURS, now=None):
    from datetime import datetime, timedelta
    base = now or datetime.now()
    return (base + timedelta(hours=int(ttl_hours))).isoformat(timespec="seconds")

