"""What each role may do. The single source for RBAC checks (`require_permission` in api/deps.py).

Approval limits per member (money) live on the membership, with a per-role fallback in the
workspace's approval-limit settings; this module only answers "may this role perform this kind of
action at all". Roles are fixed in C0 (ADR 0077); custom roles arrive in P1.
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
    # Bank accounts (ADR 0079). Everyone who reads master data sees bank accounts masked; only
    # `bank:reveal` sees full numbers. `bank:write` adds and edits party bank accounts;
    # `bank:verify` is the second person who confirms a party account before it can be paid.
    BANK_REVEAL = "bank:reveal"
    BANK_WRITE = "bank:write"
    BANK_VERIFY = "bank:verify"
    # See archived records in lists (`?include_archived=true`, ADR 0074): owners and admins.
    RECORDS_ARCHIVED = "records:archived"
    # Finalise (lock) a document by hand (ADR 0095): the people who may approve the "finalize
    # document" approval, so the manual path and the Approvals path agree.
    DOCUMENTS_FINALIZE = "documents:finalize"
    # Clear or confirm a possible sanctions/denied-party match (ADR 0235): owners and finance.
    SCREENING_DECIDE = "screening:decide"
    # Authorise a trade with a confirmed listed party (a licence or other legal basis, ADR 0234
    # §6): owners only.
    SCREENING_AUTHORISE = "screening:authorise"


_ALL = frozenset(Permission)

_TRADE = frozenset(
    {
        Permission.TENANT_READ,
        Permission.MASTER_READ,
        Permission.MASTER_WRITE,
        Permission.TRADE_READ,
        Permission.TRADE_WRITE,
        Permission.DOCUMENTS_WRITE,
        Permission.DOCUMENTS_FINALIZE,
        Permission.APPROVALS_DECIDE,
    }
)

# Purchasing enters supplier bank accounts from their documents; a finance person verifies them.
_PURCHASING = _TRADE | {Permission.BANK_WRITE}

_FINANCE = frozenset(
    {
        Permission.TENANT_READ,
        Permission.MASTER_READ,
        Permission.TRADE_READ,
        Permission.APPROVALS_DECIDE,
        Permission.DOCUMENTS_FINALIZE,
        Permission.FINANCE_READ,
        Permission.FINANCE_WRITE,
        Permission.BANK_REVEAL,
        Permission.BANK_WRITE,
        Permission.BANK_VERIFY,
        Permission.SCREENING_DECIDE,
    }
)

_VIEWER = frozenset({Permission.TENANT_READ, Permission.MASTER_READ, Permission.TRADE_READ})

ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.OWNER: _ALL,
    # Admins run the workspace but don't move money, see full bank numbers or verify payees
    # unless they also hold a finance role.
    Role.ADMIN: _ALL
    - {
        Permission.FINANCE_WRITE,
        Permission.WORKSPACE_DATA,
        Permission.BANK_REVEAL,
        Permission.BANK_VERIFY,
        Permission.SCREENING_DECIDE,
        Permission.SCREENING_AUTHORISE,
    },
    # Sales and operations share the coarse trade permissions in C0; per-entity permissions
    # (quotations vs shipments) arrive with custom roles (P1).
    Role.SALES: _TRADE,
    Role.OPERATIONS: _TRADE,
    Role.PURCHASING: _PURCHASING,
    Role.FINANCE: _FINANCE,
    Role.VIEWER: _VIEWER,
}

# Display order on the roles screen (SET-07).
ROLE_ORDER: tuple[Role, ...] = (
    Role.OWNER,
    Role.ADMIN,
    Role.SALES,
    Role.OPERATIONS,
    Role.PURCHASING,
    Role.FINANCE,
    Role.VIEWER,
)


def permissions_for(role: Role) -> frozenset[Permission]:
    return ROLE_PERMISSIONS[role]


def has_permission(role: Role, permission: Permission) -> bool:
    return permission in ROLE_PERMISSIONS[role]


def can_see_costs(permissions: frozenset[Permission] | set[Permission]) -> bool:
    """Supplier costs, supplier identities on sales documents, margins and purchase-order amounts
    (ADR 0025): people who handle money (finance) or run trade (trade:write). Viewers see prices
    to customers, never what we pay."""
    return Permission.FINANCE_READ in permissions or Permission.TRADE_WRITE in permissions


def can_reveal_bank_details(permissions: frozenset[Permission] | set[Permission]) -> bool:
    """Full account numbers, IBANs and SWIFT codes (ADR 0079): owners and finance only."""
    return Permission.BANK_REVEAL in permissions
