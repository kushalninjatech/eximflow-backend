"""What each role may do. The single source for RBAC checks (`require_permission` in api/deps.py).

Approval limits per member (money) live on the membership; this module only answers "may this
role perform this kind of action at all".
"""

from __future__ import annotations

from enum import StrEnum

from app.core.constants import Role


class Permission(StrEnum):
    TENANT_READ = "tenant:read"
    TENANT_MANAGE = "tenant:manage"
    MEMBERS_MANAGE = "members:manage"
    AUDIT_READ = "audit:read"
    MASTER_READ = "master:read"
    MASTER_WRITE = "master:write"
    TRADE_READ = "trade:read"
    TRADE_WRITE = "trade:write"
    DOCUMENTS_WRITE = "documents:write"
    APPROVALS_DECIDE = "approvals:decide"
    AUTOMATIONS_MANAGE = "automations:manage"
    FINANCE_READ = "finance:read"
    FINANCE_WRITE = "finance:write"
    INTEGRATIONS_MANAGE = "integrations:manage"
    SETTINGS_MANAGE = "settings:manage"
    # Export or delete the whole workspace (ADR 0068): the owner only.
    WORKSPACE_DATA = "workspace:data"
    # See archived records in lists (`?include_archived=true`, ADR 0074): owners and admins.
    RECORDS_ARCHIVED = "records:archived"


_ALL = frozenset(Permission)

_OPS = frozenset(
    {
        Permission.TENANT_READ,
        Permission.MASTER_READ,
        Permission.MASTER_WRITE,
        Permission.TRADE_READ,
        Permission.TRADE_WRITE,
        Permission.DOCUMENTS_WRITE,
        Permission.APPROVALS_DECIDE,
    }
)

_FINANCE = frozenset(
    {
        Permission.TENANT_READ,
        Permission.MASTER_READ,
        Permission.TRADE_READ,
        Permission.APPROVALS_DECIDE,
        Permission.FINANCE_READ,
        Permission.FINANCE_WRITE,
    }
)

_VIEWER = frozenset({Permission.TENANT_READ, Permission.MASTER_READ, Permission.TRADE_READ})

ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.OWNER: _ALL,
    # Admins run the workspace but don't see money unless they also hold a finance role.
    Role.ADMIN: _ALL - {Permission.FINANCE_WRITE, Permission.WORKSPACE_DATA},
    Role.OPS: _OPS,
    Role.FINANCE: _FINANCE,
    Role.VIEWER: _VIEWER,
}


def permissions_for(role: Role) -> frozenset[Permission]:
    return ROLE_PERMISSIONS[role]


def has_permission(role: Role, permission: Permission) -> bool:
    return permission in ROLE_PERMISSIONS[role]


def can_see_costs(permissions: frozenset[Permission] | set[Permission]) -> bool:
    """Supplier costs, supplier identities on sales documents, margins and purchase-order amounts
    (ADR 0025): people who handle money (finance) or run trade (trade:write). Viewers see prices
    to customers, never what we pay."""
    return Permission.FINANCE_READ in permissions or Permission.TRADE_WRITE in permissions
