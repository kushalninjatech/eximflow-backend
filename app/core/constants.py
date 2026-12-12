"""Fixed value sets every layer shares. Lowest layer: imports nothing from the app."""

from __future__ import annotations

from enum import StrEnum
from typing import Final, Literal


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
    PAYLOAD_TOO_LARGE = "payload-too-large"
    UNSUPPORTED_MEDIA_TYPE = "unsupported-media-type"
    FILE_REJECTED = "file-rejected"
    UNAVAILABLE = "unavailable"
    RATE_LIMITED = "rate-limited"
    HTTP = "http"


class ActorType(StrEnum):
    HUMAN = "human"
    AI = "ai"
    SYSTEM = "system"
    # --- #182 portal session: an outside person acting through the portal (ADR 0410 §5)
    EXTERNAL = "external"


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
    # --- #89 ClamAV scanner (ADR 0431): only checked when VIRUS_SCANNER=clamav
    CLAMAV = "clamav"


class Role(StrEnum):
    """A member's role in a tenant. Permissions per role live in app/core/permissions.py.

    `ops` was renamed `operations` (migration 0042, ADR 0077): `Role.OPS` stays an alias and the
    old value still parses, so stored data and older callers keep working.
    """

    OWNER = "owner"
    ADMIN = "admin"
    SALES = "sales"
    OPERATIONS = "operations"
    PURCHASING = "purchasing"
    FINANCE = "finance"
    VIEWER = "viewer"
    OPS = "operations"  # alias of OPERATIONS (not a separate member)

    @classmethod
    def _missing_(cls, value: object) -> Role | None:
        if isinstance(value, str) and value.strip().lower() == "ops":
            return cls.OPERATIONS
        return None


class TenantStatus(StrEnum):
    ACTIVE = "active"
    SUSPENDED = "suspended"
    # Workspace deleted (ADR 0068): no members, no data except statutory documents until their
    # retention date. The row stays as a tombstone.
    DELETED = "deleted"


class DataRequestKind(StrEnum):
    """Tenant data rights (ADR 0068)."""

    EXPORT = "export"
    DELETE = "delete"


class DataRequestStatus(StrEnum):
    QUEUED = "queued"  # export waiting for a worker
    SCHEDULED = "scheduled"  # deletion waiting for its grace period to end
    RUNNING = "running"
    READY = "ready"  # export archive available
    RETAINING = "retaining"  # deleted; statutory documents kept until their retention date
    COMPLETED = "completed"  # deletion finished, nothing left
    CANCELLED = "cancelled"
    FAILED = "failed"
    EXPIRED = "expired"  # export archive removed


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
    # --- #255 commissions: a sales intermediary paid a commission on orders (ADR 0411).
    AGENT = "agent"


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
    # The handler failed `timer_max_attempts` times in a row: a person looks (ADR 0042).
    PARKED = "parked"


class OutboundSendStatus(StrEnum):
    """Durable sent-key record of one outbound message (ADR 0040)."""

    # The provider call is in flight (or the worker died during it: outcome unknown).
    SENDING = "sending"
    SENT = "sent"
    # The provider refused it before delivering; a retry may send.
    FAILED = "failed"
    # We can't tell whether the provider delivered it; never re-sent automatically.
    UNCONFIRMED = "unconfirmed"


class AuditAction(StrEnum):
    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"
    APPROVE = "approve"
    REJECT = "reject"
    SEND = "send"
    LOGIN = "login"
    # Records are archived, never deleted (ADR 0074).
    ARCHIVE = "archive"
    RESTORE = "restore"


class NumberingReset(StrEnum):
    NEVER = "never"
    FISCAL_YEAR = "fiscal_year"
    CALENDAR_YEAR = "calendar_year"


class AIRunStatus(StrEnum):
    """Outcome of one `ModelRouter` run (`ai_runs.status`)."""

    RUNNING = "running"
    SUCCEEDED = "succeeded"
    # A person must look: every model failed validation, models disagreed, or output was refused.
    NEEDS_REVIEW = "needs_review"
    # Nothing was decided: providers down, rate limit or budget hit. Re-queue and run later.
    DEFERRED = "deferred"
    FAILED = "failed"


class LLMCallStatus(StrEnum):
    """Outcome of one provider call (`llm_calls.status`)."""

    OK = "ok"
    INVALID_OUTPUT = "invalid_output"
    UNAVAILABLE = "unavailable"
    REJECTED = "rejected"
    REFUSED = "refused"


class LLMCallPurpose(StrEnum):
    PRIMARY = "primary"
    VALIDATION_RETRY = "validation_retry"
    FALLBACK = "fallback"
    SECOND_OPINION = "second_opinion"
    CHAT = "chat"


class ModelTier(StrEnum):
    DECIDE = "decide"
    FAST = "fast"
    FRONTIER = "frontier"


# `ai_runs.tier` of a speech-to-text run (`transcribe` tasks have no quality tier).
SPEECH_TIER: Final = "speech"
type RunTier = ModelTier | Literal["speech"]


class RunMode(StrEnum):
    """How a router run reached its provider (ADR 0013 amendment). Kept in
    `ai_runs.input_refs["mode"]` for batch and transcribe runs; a run without it is `sync`."""

    SYNC = "sync"
    BATCH = "batch"
    TRANSCRIBE = "transcribe"


# --- #38 trade flow (ADR 0301)
class TradeFlow(StrEnum):
    """How goods move relative to the home country, next to the trade direction (ADR 0301).
    Packs key declaration, tax and licence rules on it; the core never branches on a country."""

    DIRECT = "direct"  # produced or consumed in the home country (the default, today's behaviour)
    RE_EXPORT = "re_export"  # imported, then exported again without substantial transformation
    TRANSSHIPMENT = "transshipment"  # passes through on a through bill of lading, never imported
    MERCHANT = "merchant"  # third-country trade: bought in A, sold to C, never touches home


# Flows whose goods must come from outside the home country, and those whose goods must also go
# to a destination outside it (ADR 0301 §3).
FOREIGN_ORIGIN_FLOWS: Final = frozenset(
    {TradeFlow.RE_EXPORT, TradeFlow.TRANSSHIPMENT, TradeFlow.MERCHANT}
)
FOREIGN_DESTINATION_FLOWS: Final = frozenset({TradeFlow.TRANSSHIPMENT, TradeFlow.MERCHANT})
# --- end #38


# --- #78 import side contracts (ADR 0283)
class AdvanceFilingStatus(StrEnum):
    """`advance_filings.status`: where a filing the destination pack requires stands. EximFlow
    records what the named filer did; it never files anything itself (hard rule 9)."""

    PENDING = "pending"
    FILED = "filed"
    NOT_REQUIRED = "not_required"
    LATE = "late"


class DutySource(StrEnum):
    """`customs_duty_lines.source`: computed from the pack's levies, or entered by a person."""

    PACK = "pack"
    ENTERED = "entered"


# --- #173 external users
class ExternalUserKind(StrEnum):
    """`external_users.kind`: what an outside person is to the workspace (ADR 0410 §1). Each kind
    needs its party to carry one role (`EXTERNAL_KIND_PARTY_ROLE`)."""

    CHA = "cha"
    FORWARDER = "forwarder"
    BUYER = "buyer"
    SUPPLIER = "supplier"


class ExternalUserStatus(StrEnum):
    """`external_users.status`: `invited` until the first portal sign-in, then `active`;
    `suspended` by a member (or by archiving)."""

    INVITED = "invited"
    ACTIVE = "active"
    SUSPENDED = "suspended"


class ExternalAccessMode(StrEnum):
    """`external_users.access_mode`: every record of their party in their role, or exactly the
    records granted in `external_access_grants` (ADR 0410 §2)."""

    ALL_FOR_PARTY = "all_for_party"
    SELECTED = "selected"


class ExternalGrantSubject(StrEnum):
    """`external_access_grants.subject_type`: the records an outside person can be granted."""

    SHIPMENT = "shipment"
    PURCHASE_ORDER = "purchase_order"


EXTERNAL_KIND_PARTY_ROLE: dict[ExternalUserKind, PartyRole] = {
    ExternalUserKind.CHA: PartyRole.CUSTOMS_BROKER,
    ExternalUserKind.FORWARDER: PartyRole.FREIGHT_FORWARDER,
    ExternalUserKind.BUYER: PartyRole.CUSTOMER,
    ExternalUserKind.SUPPLIER: PartyRole.SUPPLIER,
}


# --- #308 cases
class CaseCategory(StrEnum):
    """`cases.category`: what a buyer or supplier raised."""

    DOCUMENTS = "documents"
    QUALITY = "quality"
    DELIVERY = "delivery"
    PAYMENT = "payment"
    COMMERCIAL = "commercial"
    OTHER = "other"


class CasePriority(StrEnum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"


class CaseStatus(StrEnum):
    OPEN = "open"
    WAITING_ON_PARTY = "waiting_on_party"
    WAITING_ON_US = "waiting_on_us"
    RESOLVED = "resolved"
    CLOSED = "closed"
    REOPENED = "reopened"


class CaseSource(StrEnum):
    MANUAL = "manual"
    INBOX = "inbox"


# Statuses in which the response clock runs and the overdue timer is armed.
CASE_ACTIVE_STATUSES: Final = frozenset(
    {
        CaseStatus.OPEN,
        CaseStatus.WAITING_ON_PARTY,
        CaseStatus.WAITING_ON_US,
        CaseStatus.REOPENED,
    }
)
# Where a case may go next. A resolved or closed case comes back through `reopened`.
CASE_TRANSITIONS: Final[dict[CaseStatus, frozenset[CaseStatus]]] = {
    CaseStatus.OPEN: frozenset(
        {CaseStatus.WAITING_ON_PARTY, CaseStatus.WAITING_ON_US, CaseStatus.RESOLVED}
    ),
    CaseStatus.WAITING_ON_PARTY: frozenset(
        {CaseStatus.OPEN, CaseStatus.WAITING_ON_US, CaseStatus.RESOLVED}
    ),
    CaseStatus.WAITING_ON_US: frozenset(
        {CaseStatus.OPEN, CaseStatus.WAITING_ON_PARTY, CaseStatus.RESOLVED}
    ),
    CaseStatus.REOPENED: frozenset(
        {
            CaseStatus.OPEN,
            CaseStatus.WAITING_ON_PARTY,
            CaseStatus.WAITING_ON_US,
            CaseStatus.RESOLVED,
        }
    ),
    CaseStatus.RESOLVED: frozenset({CaseStatus.CLOSED, CaseStatus.REOPENED}),
    CaseStatus.CLOSED: frozenset({CaseStatus.REOPENED}),
}
# Kinds of record a case can point at (`return` has no record kind yet: it answers 422 until it has).
CASE_LINK_TYPES: Final = ("sales_order", "purchase_order", "shipment", "invoice", "return")
CASE_SUBJECT: Final = "case"
CASE_SERIES: Final = "case"
CASE_OVERDUE_TIMER: Final = "case.overdue"
# Response targets in hours per priority (the workspace can change them, `case_settings`).
DEFAULT_CASE_RESPONSE_HOURS: Final[dict[str, int]] = {
    CasePriority.URGENT.value: 4,
    CasePriority.HIGH.value: 24,
    CasePriority.NORMAL.value: 48,
    CasePriority.LOW.value: 120,
}
CASE_MAX_RESPONSE_HOURS: Final = 24 * 60
# --- end #308
