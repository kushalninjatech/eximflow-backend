"""Value sets for shipments, bookings, containers, milestones, tasks and saved views.

Mirrored by CHECK constraints in migrations 0010 and 0040 (ADR 0006: no Postgres enums). Imports
nothing from the app, like `app.core.constants`.
"""

from __future__ import annotations

from enum import StrEnum


class Track(StrEnum):
    """The parallel status tracks of a shipment (ADR 0071), plus `shipment` for the shipment as a
    whole (hold, resume, close, cancel). Machines live in `app/services/shipments/tracks.py`."""

    OPS = "ops"
    DOCUMENTS = "documents"
    MONEY = "money"
    REGULATORY = "regulatory"
    SHIPMENT = "shipment"


# The four tracks shown side by side (`shipment` is the lifecycle around them).
PARALLEL_TRACKS: tuple[Track, ...] = (Track.OPS, Track.DOCUMENTS, Track.MONEY, Track.REGULATORY)


class ShipmentStatus(StrEnum):
    """The shipment as a whole. Closing needs all four tracks complete (ADR 0071)."""

    OPEN = "open"
    ON_HOLD = "on_hold"
    CLOSED = "closed"
    CANCELLED = "cancelled"


TERMINAL_STATUSES = frozenset({ShipmentStatus.CLOSED, ShipmentStatus.CANCELLED})
ACTIVE_STATUSES = frozenset({ShipmentStatus.OPEN, ShipmentStatus.ON_HOLD})


class OpsState(StrEnum):
    """Where the cargo is. Imports use the same line (sailed = left the origin port)."""

    PLANNING = "planning"
    BOOKED = "booked"
    CARGO_READY = "cargo_ready"
    GATED_IN = "gated_in"
    SAILED = "sailed"
    ARRIVED = "arrived"
    DELIVERED = "delivered"


class DocumentsState(StrEnum):
    """Where the shipment's paperwork is (required documents, ADR 0041)."""

    NOT_STARTED = "not_started"
    IN_PROGRESS = "in_progress"
    # Every mandatory required document approved or waived.
    APPROVED = "approved"
    # Transport document released / the set presented to the bank or buyer.
    RELEASED = "released"


class MoneyState(StrEnum):
    """Where the money for the shipment is (receivables, ADR 0043; realisation, ADR 0045)."""

    NOT_INVOICED = "not_invoiced"
    INVOICED = "invoiced"
    PARTLY_PAID = "partly_paid"
    PAID = "paid"
    # Proceeds realised under the country pack's scheme (only when the pack has one).
    REALISED = "realised"


class RegulatoryState(StrEnum):
    """Customs and post-shipment obligations. Country packs name the documents (ADR 0003)."""

    NOT_STARTED = "not_started"
    # Export: shipping bill / export declaration. Import: bill of entry / import declaration.
    FILED = "filed"
    # Export: LEO / MRN released / ITN. Import: out of charge.
    CLEARED = "cleared"
    # e-BRC, incentives and other post-shipment obligations of the pack still open.
    POST_SHIPMENT = "post_shipment"
    COMPLETE = "complete"
    # A person decided this shipment has no customs formalities (with a reason).
    NOT_APPLICABLE = "not_applicable"


# Each track's main line, in order. `not_applicable` sits beside the regulatory line.
TRACK_PATHS: dict[Track, tuple[str, ...]] = {
    Track.OPS: tuple(OpsState),
    Track.DOCUMENTS: tuple(DocumentsState),
    Track.MONEY: tuple(MoneyState),
    Track.REGULATORY: (
        RegulatoryState.NOT_STARTED,
        RegulatoryState.FILED,
        RegulatoryState.CLEARED,
        RegulatoryState.POST_SHIPMENT,
        RegulatoryState.COMPLETE,
    ),
    Track.SHIPMENT: tuple(ShipmentStatus),
}
# Every state a track can be in.
TRACK_STATES: dict[Track, tuple[str, ...]] = {
    Track.OPS: tuple(OpsState),
    Track.DOCUMENTS: tuple(DocumentsState),
    Track.MONEY: tuple(MoneyState),
    Track.REGULATORY: tuple(RegulatoryState),
    Track.SHIPMENT: tuple(ShipmentStatus),
}


class ShipmentPhase(StrEnum):
    """Board column computed from the tracks (ADR 0071). Never set directly."""

    PLANNING = "planning"
    PRE_SHIPMENT = "pre_shipment"
    IN_TRANSIT = "in_transit"
    POST_SHIPMENT = "post_shipment"
    READY_TO_CLOSE = "ready_to_close"
    ON_HOLD = "on_hold"
    CLOSED = "closed"
    CANCELLED = "cancelled"


PHASE_ORDER: tuple[ShipmentPhase, ...] = tuple(ShipmentPhase)
# Phases of shipments that are still open or on hold.
ACTIVE_PHASES = frozenset(PHASE_ORDER) - {ShipmentPhase.CLOSED, ShipmentPhase.CANCELLED}


class TrackChangeSource(StrEnum):
    """Who moved a track: a person (or an API client), or the coordinator from recorded facts."""

    MANUAL = "manual"
    DERIVED = "derived"
    # Where an imported shipment stood when the workspace started (ADR 0113): set once, audited.
    OPENING_BALANCE = "opening_balance"


class ShipmentStage(StrEnum):
    """DEPRECATED (ADR 0071): the single stage line before status tracks. Kept only for the
    read-only `stage` alias on shipment responses for one release; computed from the tracks by
    `app.core.shipment_status.legacy_stage`. Nothing reads or writes it."""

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
    # Created by applying a playbook to a shipment (ADR 0390).
    PLAYBOOK = "playbook"


class ViewPage(StrEnum):
    """Pages whose layout, grouping and filters are remembered per user."""

    SHIPMENTS = "shipments"
    ORDERS = "orders"
    PAYMENTS = "payments"
    PARTIES = "parties"
    INBOX = "inbox"
    APPROVALS = "approvals"
    # Reports (RPT-02, ADR 0111): `report:<key>`, one per report in the catalogue.
    REPORT_ORDER_BOOK = "report:order-book"
    REPORT_SHIPMENT_REGISTER = "report:shipment-register"
    REPORT_PENDING_DOCUMENTS = "report:pending-documents"
    REPORT_RECEIVABLES_AGEING = "report:receivables-ageing"
    REPORT_REALISATION_PENDING = "report:realisation-pending"
    REPORT_INCENTIVES_PENDING = "report:incentives-pending"
    REPORT_EXPORT_REGISTER = "report:export-register"
    # --- #19 view pages: the web app's list pages (W-01)
    ACTIVITY = "activity"
    BANK_SUBMISSIONS = "bank-submissions"
    CERTIFICATES = "certificates"
    CLAIMS = "claims"
    CUSTOMS_DECLARATIONS = "customs-declarations"
    DOCUMENTS = "documents"
    FORWARDS = "forwards"
    GOODS_RECEIPTS = "goods-receipts"
    INCENTIVES = "incentives"
    INVOICES = "invoices"
    LETTERS_OF_CREDIT = "letters-of-credit"
    LICENCES = "licences"
    PRICE_LISTS = "price-lists"
    PRODUCTS = "products"
    PURCHASE_ORDERS = "purchase-orders"
    REALISATION_REQUESTS = "realisation-requests"
    REALISATIONS = "realisations"
    RECEIPTS = "receipts"
    REMINDERS = "reminders"
    REMITTANCES = "remittances"
    RFQS = "rfqs"
    SALES_ENQUIRIES = "sales-enquiries"
    SALES_ORDERS = "sales-orders"
    SALES_PIPELINE = "sales-pipeline"
    SALES_QUOTATIONS = "sales-quotations"
    SCREENING = "screening"
    SCRIPS = "scrips"
    SHARE_LINKS = "share-links"
    STOCK = "stock"
    TASKS = "tasks"
    VENDOR_BILLS = "vendor-bills"
    VOICE_NOTES = "voice-notes"
    # --- #295 lc report page
    REPORT_LC = "report:lc"
    # --- end #295
    # --- #299 sales report page
    REPORT_SALES = "report:sales"
    # --- end #299
    # --- #313 margin and freight reports
    REPORT_MARGIN = "report:margin"
    REPORT_FREIGHT = "report:freight"
    # --- end #313
    # --- #873 cases view page
    CASES = "cases"
    # --- end #873
    # --- #979 returns, guarantees and job-work list pages (FE #147, #146, #148)
    RETURNS = "returns"
    GUARANTEES = "guarantees"
    JOB_WORK = "job-work"
    # --- end #979
    # --- #1029 igst-check and commissions list pages (FE #355, FE #144)
    IGST_CHECK = "igst-check"
    COMMISSIONS = "commissions"
    # --- end #1029
    # --- #314 licences report page
    REPORT_LICENCES = "report:licences"
    # --- end #314


class ViewLayout(StrEnum):
    LIST = "list"
    BOARD = "board"
    TIMELINE = "timeline"
    CALENDAR = "calendar"
    MAP = "map"
    SPLIT = "split"


class ShipmentGroupBy(StrEnum):
    PHASE = "phase"
    OPS = "ops"
    DOCUMENTS = "documents"
    MONEY = "money"
    REGULATORY = "regulatory"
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
    # A status track moved (manual or derived), from `shipment_track_changes` (ADR 0071).
    TRACK = "track"


# Reminders before each cut-off (BUILD_PROMPT §8.4).
CUTOFF_REMINDER_HOURS: tuple[int, ...] = (48, 24, 6)


class RequiredDocStatus(StrEnum):
    """Where one required document of a shipment stands (ADR 0041), from the documents module."""

    MISSING = "missing"  # nothing on file (or only a rejected / requested-but-not-received copy)
    RECEIVED = "received"  # a file is on the shipment, nobody is reviewing it yet (draft)
    IN_REVIEW = "in_review"  # being reviewed, or a mismatch was found
    APPROVED = "approved"  # approved, issued, submitted or accepted
    WAIVED = "waived"  # a person decided this shipment doesn't need it (with a reason)


# The statuses that count as done for the documents track and the regulatory filing guard.
REQUIREMENT_DONE = frozenset({RequiredDocStatus.APPROVED, RequiredDocStatus.WAIVED})


# --- #186 inland trips (ADR 0350)
class TripLeg(StrEnum):
    """Which inland leg a trip is: factory to port, or port to the buyer."""

    PRE_CARRIAGE = "pre_carriage"
    ON_CARRIAGE = "on_carriage"


class TripStatus(StrEnum):
    PLANNED = "planned"
    DISPATCHED = "dispatched"
    IN_TRANSIT = "in_transit"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"


# The one-way flow; a trip may skip ahead (recorded after the fact) but never go back.
TRIP_FLOW: tuple[TripStatus, ...] = (
    TripStatus.PLANNED,
    TripStatus.DISPATCHED,
    TripStatus.IN_TRANSIT,
    TripStatus.DELIVERED,
)
TRIP_FINAL = frozenset({TripStatus.DELIVERED, TripStatus.CANCELLED})
# Statuses a trip has left its origin in (they carry a departure time).
TRIP_DEPARTED = frozenset({TripStatus.DISPATCHED, TripStatus.IN_TRANSIT, TripStatus.DELIVERED})


def trip_transition_allowed(current: TripStatus, target: TripStatus) -> bool:
    """Forward along `TRIP_FLOW`, or cancel from any non-final status. Staying put is not a move."""
    if current in TRIP_FINAL or current is target:
        return False
    if target is TripStatus.CANCELLED:
        return True
    return TRIP_FLOW.index(target) > TRIP_FLOW.index(current)


# --- end #186
