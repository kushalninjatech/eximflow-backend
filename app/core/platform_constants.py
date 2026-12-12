"""Value sets for custom roles, workspace API keys and outbound webhooks (ADR 0145-0147)."""

from __future__ import annotations

from enum import StrEnum
from typing import Final

from app.core.constants import Role
from app.core.permissions import Permission

# ---------------------------------------------------------------- custom roles (ADR 0145)

# Owner-only powers a custom role can never hold: exporting or deleting the workspace.
OWNER_ONLY_PERMISSIONS: Final = frozenset({Permission.WORKSPACE_DATA})
# Every custom role can at least see its workspace (sign-in, /me, the shell).
ALWAYS_GRANTED: Final = frozenset({Permission.TENANT_READ})
ASSIGNABLE_PERMISSIONS: Final = frozenset(Permission) - OWNER_ONLY_PERMISSIONS
CUSTOM_ROLE_NAME_MAX = 80
MAX_CUSTOM_ROLES = 50


class RoleKind(StrEnum):
    FIXED = "fixed"
    CUSTOM = "custom"


# Fixed roles a webhook subscription may act as (never the owner).
DELEGABLE_ROLES: Final = tuple(r for r in Role if r is not Role.OWNER)

# ---------------------------------------------------------------- API keys (ADR 0146)

API_KEY_PREFIX: Final = "efk_"
# Rotation keeps the old key working for this long by default (and at most for the maximum).
DEFAULT_ROTATION_OVERLAP_HOURS = 24
MAX_ROTATION_OVERLAP_HOURS = 24 * 7
MAX_API_KEYS = 100
MAX_IP_ALLOWLIST = 20
# Throttle for `last_used_at` writes: one per key per this many seconds.
LAST_USED_RESOLUTION_S = 60


class ApiKeyStatus(StrEnum):
    ACTIVE = "active"
    REVOKED = "revoked"


class ApiKeyState(StrEnum):
    """What a key list shows: the stored status refined by the clock."""

    ACTIVE = "active"
    ROTATING = "rotating"  # replaced, still accepted until its overlap ends
    EXPIRED = "expired"
    REVOKED = "revoked"


class ApiScope(StrEnum):
    """What a key may touch, per resource and read/write. Routes outside the public subset are
    refused to keys whatever their scopes."""

    SHIPMENTS_READ = "shipments:read"
    SHIPMENTS_WRITE = "shipments:write"
    ORDERS_READ = "orders:read"
    ORDERS_WRITE = "orders:write"
    PARTIES_READ = "parties:read"
    PARTIES_WRITE = "parties:write"
    PRODUCTS_READ = "products:read"
    PRODUCTS_WRITE = "products:write"
    DOCUMENTS_READ = "documents:read"
    INVOICES_READ = "invoices:read"
    PAYMENTS_READ = "payments:read"
    REFERENCE_READ = "reference:read"


# The most a scope lets a key do; the key's permissions are its member's ∩ the union of these.
SCOPE_PERMISSIONS: Final[dict[ApiScope, frozenset[Permission]]] = {
    ApiScope.SHIPMENTS_READ: frozenset({Permission.TRADE_READ, Permission.MASTER_READ}),
    ApiScope.SHIPMENTS_WRITE: frozenset(
        {Permission.TRADE_READ, Permission.TRADE_WRITE, Permission.MASTER_READ}
    ),
    ApiScope.ORDERS_READ: frozenset({Permission.TRADE_READ, Permission.MASTER_READ}),
    ApiScope.ORDERS_WRITE: frozenset(
        {Permission.TRADE_READ, Permission.TRADE_WRITE, Permission.MASTER_READ}
    ),
    ApiScope.PARTIES_READ: frozenset({Permission.MASTER_READ}),
    ApiScope.PARTIES_WRITE: frozenset({Permission.MASTER_READ, Permission.MASTER_WRITE}),
    ApiScope.PRODUCTS_READ: frozenset({Permission.MASTER_READ}),
    ApiScope.PRODUCTS_WRITE: frozenset({Permission.MASTER_READ, Permission.MASTER_WRITE}),
    ApiScope.DOCUMENTS_READ: frozenset({Permission.TRADE_READ}),
    ApiScope.INVOICES_READ: frozenset({Permission.FINANCE_READ, Permission.MASTER_READ}),
    ApiScope.PAYMENTS_READ: frozenset({Permission.FINANCE_READ, Permission.MASTER_READ}),
    ApiScope.REFERENCE_READ: frozenset(),
}


def scope_permissions(scopes: frozenset[ApiScope] | set[ApiScope]) -> frozenset[Permission]:
    granted: set[Permission] = set(ALWAYS_GRANTED)
    for scope in scopes:
        granted |= SCOPE_PERMISSIONS[scope]
    return frozenset(granted)


class ApiKeyOutcome(StrEnum):
    """One row of a key's request log."""

    ALLOWED = "allowed"
    ROUTE_NOT_PUBLIC = "route_not_public"
    SCOPE_MISSING = "scope_missing"
    IP_DENIED = "ip_denied"
    RATE_LIMITED = "rate_limited"
    ENTITY_FORBIDDEN = "entity_forbidden"  # #617: `X-Entity-Id` outside the member's entities


# ---------------------------------------------------------------- webhooks (ADR 0147)

WEBHOOK_DELIVER_KIND: Final = "webhook.deliver"
WEBHOOK_SECRET_PREFIX: Final = "whsec_"  # noqa: S105 - a format prefix, not a secret
MAX_WEBHOOK_SUBSCRIPTIONS = 25
MAX_WEBHOOK_EVENT_TYPES = 50
WEBHOOK_URL_MAX = 2000
# What a delivery log keeps of the receiver's answer.
RESPONSE_EXCERPT_MAX = 500


class WebhookStatus(StrEnum):
    ACTIVE = "active"
    DISABLED = "disabled"


class WebhookDisabledReason(StrEnum):
    MANUAL = "manual"
    FAILING = "failing"


class WebhookDeliveryStatus(StrEnum):
    """Derived from the delivery's outbox item: pending (queued or retrying), succeeded, failed
    (retries used up or not retryable), cancelled."""

    PENDING = "pending"
    RETRYING = "retrying"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class WebhookTrigger(StrEnum):
    EVENT = "event"
    TEST = "test"
    REDELIVERY = "redelivery"
