"""Fixed value sets every layer shares. Lowest layer: imports nothing from the app."""

from __future__ import annotations

from enum import StrEnum


class AppEnv(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    STAGING = "staging"
    PRODUCTION = "production"


class ErrorClass(StrEnum):
    """Machine-readable error kind. Becomes the problem+json `type` slug."""

    UNKNOWN = "internal"
    BAD_REQUEST = "bad-request"
    VALIDATION = "validation"
    NOT_FOUND = "not-found"
    UNAUTHORIZED = "unauthenticated"
    PERMISSION = "forbidden"
    CONFLICT = "conflict"
    PRECONDITION_FAILED = "precondition-failed"
    PRECONDITION_REQUIRED = "precondition-required"
    HTTP = "http"


class ActorType(StrEnum):
    HUMAN = "human"
    AI = "ai"
    SYSTEM = "system"


class TaskQueueName(StrEnum):
    DEFAULT = "default"
    INGEST = "ingest"
    AI_FAST = "ai_fast"
    AI_HEAVY = "ai_heavy"
    INTEGRATIONS = "integrations"


class DependencyName(StrEnum):
    POSTGRES = "postgres"
    REDIS = "redis"
    VECTORS = "vectors"
    STORAGE = "storage"


class Role(StrEnum):
    """A member's role in a tenant. Permissions per role live in app/core/permissions.py."""

    OWNER = "owner"
    ADMIN = "admin"
    OPS = "ops"
    FINANCE = "finance"
    VIEWER = "viewer"


class TenantStatus(StrEnum):
    ACTIVE = "active"
    SUSPENDED = "suspended"


class MembershipStatus(StrEnum):
    ACTIVE = "active"
    INVITED = "invited"
    DISABLED = "disabled"


class TradeRole(StrEnum):
    """What a tenant does: export, import, or both (ADR 0003)."""

    EXPORTER = "exporter"
    IMPORTER = "importer"
    TRADER = "trader"


class TradeDirection(StrEnum):
    EXPORT = "export"
    IMPORT = "import"


class PartyRole(StrEnum):
    CUSTOMER = "customer"
    SUPPLIER = "supplier"
    SHIPPING_LINE = "shipping_line"
    FREIGHT_FORWARDER = "freight_forwarder"
    CUSTOMS_BROKER = "customs_broker"
    CERTIFYING_BODY = "certifying_body"
    INSPECTION_AGENCY = "inspection_agency"
    BANK = "bank"
    INSURER = "insurer"
    NOTIFY_PARTY = "notify_party"
    CONSIGNEE = "consignee"
    TRUCKER = "trucker"
    OTHER = "other"


class AddressKind(StrEnum):
    REGISTERED = "registered"
    BILLING = "billing"
    SHIPPING = "shipping"
    PICKUP = "pickup"
    OTHER = "other"


class Channel(StrEnum):
    EMAIL = "email"
    WHATSAPP = "whatsapp"
    PHONE = "phone"
    PORTAL = "portal"


class ProductCategory(StrEnum):
    CHEMICALS = "chemicals"
    PHARMA = "pharma"
    TEXTILES = "textiles"
    AGRI = "agri"
    FOOD = "food"
    ENGINEERING = "engineering"
    CERAMICS = "ceramics"
    ELECTRONICS = "electronics"
    OTHER = "other"


class OutboxStatus(StrEnum):
    PENDING = "pending"
    DISPATCHING = "dispatching"
    SENT = "sent"
    FAILED = "failed"
    CANCELLED = "cancelled"


class TimerStatus(StrEnum):
    PENDING = "pending"
    FIRED = "fired"
    CANCELLED = "cancelled"


class AuditAction(StrEnum):
    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"
    APPROVE = "approve"
    REJECT = "reject"
    SEND = "send"
    LOGIN = "login"


class NumberingReset(StrEnum):
    NEVER = "never"
    FISCAL_YEAR = "fiscal_year"
    CALENDAR_YEAR = "calendar_year"
