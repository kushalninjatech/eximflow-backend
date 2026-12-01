"""Value sets for shipments, bookings, containers, milestones, tasks and saved views.

Mirrored by CHECK constraints in migration 0010 (ADR 0006: no Postgres enums). Imports nothing from
the app, like `app.core.constants`.
"""

from __future__ import annotations

from enum import StrEnum


class ShipmentStage(StrEnum):
    """Where a shipment is. Transitions live in `app/services/shipments/state.py` (ADR 0020)."""

    PLANNING = "planning"
    BOOKING = "booking"
    DOCS = "docs"
    CUSTOMS = "customs"
    AT_SEA = "at_sea"
    ARRIVED = "arrived"
    PAYMENT = "payment"
    CLOSED = "closed"
    ON_HOLD = "on_hold"
    CANCELLED = "cancelled"


# The main path, in order. `on_hold` and `cancelled` sit beside it.
STAGE_PATH: tuple[ShipmentStage, ...] = (
    ShipmentStage.PLANNING,
    ShipmentStage.BOOKING,
    ShipmentStage.DOCS,
    ShipmentStage.CUSTOMS,
    ShipmentStage.AT_SEA,
    ShipmentStage.ARRIVED,
    ShipmentStage.PAYMENT,
    ShipmentStage.CLOSED,
)
TERMINAL_STAGES = frozenset({ShipmentStage.CLOSED, ShipmentStage.CANCELLED})
# Order the board and grouped lists show stages in.
STAGE_ORDER: tuple[ShipmentStage, ...] = (
    *STAGE_PATH,
    ShipmentStage.ON_HOLD,
    ShipmentStage.CANCELLED,
)


class RiskLevel(StrEnum):
    BLOCKING = "blocking"
    WATCH = "watch"
    ON_TRACK = "on_track"


RISK_ORDER: tuple[RiskLevel, ...] = (RiskLevel.BLOCKING, RiskLevel.WATCH, RiskLevel.ON_TRACK)


class TransportMode(StrEnum):
    SEA = "sea"
    AIR = "air"
    ROAD = "road"
    RAIL = "rail"
    MULTIMODAL = "multimodal"


class IncotermCode(StrEnum):
    """Incoterms 2020 (FAS kept: sea-only rule some buyers still use)."""

    EXW = "EXW"
    FCA = "FCA"
    FAS = "FAS"
    FOB = "FOB"
    CFR = "CFR"
    CIF = "CIF"
    CPT = "CPT"
    CIP = "CIP"
    DAP = "DAP"
    DPU = "DPU"
    DDP = "DDP"


class PaymentMethod(StrEnum):
    ADVANCE = "advance"
    LC_SIGHT = "lc_sight"
    LC_USANCE = "lc_usance"
    CAD = "cad"
    DP = "dp"
    DA = "da"
    OPEN_ACCOUNT = "open_account"
    MIXED = "mixed"


class PackingMaterial(StrEnum):
    WOOD_ISPM15 = "wood_ispm15"
    NON_WOOD = "non_wood"
    MIXED = "mixed"
    BULK = "bulk"
    UNKNOWN = "unknown"


class BookingStatus(StrEnum):
    """DCSA Booking 2.0 statuses."""

    REQUESTED = "requested"
    RECEIVED = "received"
    CONFIRMED = "confirmed"
    PENDING_AMENDMENT = "pending_amendment"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    COMPLETED = "completed"


class CutoffKind(StrEnum):
    """Booking cut-offs. The value is also the booking column prefix (`si` -> `si_cutoff`)."""

    SI = "si"
    VGM = "vgm"
    DG = "dg"
    CY = "cy"
    DOCUMENTS = "doc"


class MilestoneCode(StrEnum):
    """Shipment milestones. DCSA Track & Trace equivalents are in `DCSA_EVENT_CODES`."""

    CARGO_READY = "CARGO_READY"
    EMPTY_PICKUP = "EMPTY_PICKUP"
    STUFFED = "STUFFED"
    SI_SUBMITTED = "SI_SUBMITTED"
    VGM_SUBMITTED = "VGM_SUBMITTED"
    DG_SUBMITTED = "DG_SUBMITTED"
    DOCS_SUBMITTED = "DOCS_SUBMITTED"
    GATE_IN = "GATE_IN"
    # Export clearance granted (India: LEO; EU: MRN released; US: ITN). Country packs name it.
    CUSTOMS_CLEARED = "CUSTOMS_CLEARED"
    LOADED = "LOADED"
    SAILED = "SAILED"
    TRANSHIPMENT = "TRANSHIPMENT"
    ARRIVED = "ARRIVED"
    DISCHARGED = "DISCHARGED"
    IMPORT_CLEARED = "IMPORT_CLEARED"
    DELIVERED = "DELIVERED"
    DOCS_TO_BANK = "DOCS_TO_BANK"
    PAYMENT_RECEIVED = "PAYMENT_RECEIVED"


# DCSA Track & Trace event codes (transport: DEPA/ARRI; equipment: GTIN, LOAD, DISC, STUF ...).
DCSA_EVENT_CODES: dict[MilestoneCode, str] = {
    MilestoneCode.EMPTY_PICKUP: "GTOT",
    MilestoneCode.STUFFED: "STUF",
    MilestoneCode.GATE_IN: "GTIN",
    MilestoneCode.LOADED: "LOAD",
    MilestoneCode.SAILED: "DEPA",
    MilestoneCode.ARRIVED: "ARRI",
    MilestoneCode.DISCHARGED: "DISC",
}

# The milestone that marks a cut-off as done (its reminders stop, it no longer counts for risk).
CUTOFF_DONE_MILESTONE: dict[CutoffKind, MilestoneCode] = {
    CutoffKind.SI: MilestoneCode.SI_SUBMITTED,
    CutoffKind.VGM: MilestoneCode.VGM_SUBMITTED,
    CutoffKind.DG: MilestoneCode.DG_SUBMITTED,
    CutoffKind.CY: MilestoneCode.GATE_IN,
    CutoffKind.DOCUMENTS: MilestoneCode.DOCS_SUBMITTED,
}


class MilestoneSource(StrEnum):
    MANUAL = "manual"
    EMAIL = "email"
    CARRIER_API = "carrier_api"
    AI = "ai"
    SYSTEM = "system"


class VgmMethod(StrEnum):
    METHOD_1 = "method_1"
    METHOD_2 = "method_2"


class TaskStatus(StrEnum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    WAITING_EXTERNAL = "waiting_external"
    BLOCKED = "blocked"
    DONE = "done"
    CANCELLED = "cancelled"


OPEN_TASK_STATUSES = frozenset(
    {TaskStatus.OPEN, TaskStatus.IN_PROGRESS, TaskStatus.WAITING_EXTERNAL, TaskStatus.BLOCKED}
)


class TaskAssigneeType(StrEnum):
    HUMAN = "human"
    AI = "ai"
    SYSTEM = "system"


class TaskSource(StrEnum):
    MANUAL = "manual"
    TIMER = "timer"
    AI = "ai"
    # Raised by live tracking (rolled container, delays, free days) (ADR 0056).
    TRACKING = "tracking"


class ViewPage(StrEnum):
    """Pages whose layout, grouping and filters are remembered per user."""

    SHIPMENTS = "shipments"
    ORDERS = "orders"
    PAYMENTS = "payments"
    PARTIES = "parties"
    INBOX = "inbox"
    APPROVALS = "approvals"


class ViewLayout(StrEnum):
    LIST = "list"
    BOARD = "board"
    TIMELINE = "timeline"
    CALENDAR = "calendar"
    MAP = "map"
    SPLIT = "split"


class ShipmentGroupBy(StrEnum):
    STAGE = "stage"
    RISK = "risk"
    CUSTOMER = "customer"
    NONE = "none"


class SavedViewScope(StrEnum):
    USER = "user"
    TEAM = "team"


class TimerKind(StrEnum):
    """Timer kinds dispatched by `app/services/timer_handlers.py`."""

    CUTOFF_REMINDER = "shipment.cutoff_reminder"


class CalendarItemKind(StrEnum):
    CUTOFF = "cutoff"
    SAILING = "sailing"
    ARRIVAL = "arrival"
    TASK_DUE = "task_due"


class TimelineItemKind(StrEnum):
    EVENT = "event"
    MILESTONE = "milestone"


# Reminders before each cut-off (BUILD_PROMPT §8.4).
CUTOFF_REMINDER_HOURS: tuple[int, ...] = (48, 24, 6)


class RequiredDocStatus(StrEnum):
    """Where one required document of a shipment stands (ADR 0041), from the documents module."""

    MISSING = "missing"  # nothing on file (or only a rejected / requested-but-not-received copy)
    RECEIVED = "received"  # a file is on the shipment, nobody is reviewing it yet (draft)
    IN_REVIEW = "in_review"  # being reviewed, or a mismatch was found
    APPROVED = "approved"  # approved, issued, submitted or accepted
    WAIVED = "waived"  # a person decided this shipment doesn't need it (with a reason)


# The statuses that satisfy the docs -> customs guard.
REQUIREMENT_DONE = frozenset({RequiredDocStatus.APPROVED, RequiredDocStatus.WAIVED})
