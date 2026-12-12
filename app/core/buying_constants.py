"""Buying and stock: goods receipts, lots, the stock ledger, allocations and supplier bills
(ADRs 0139-0141). Values are stored as strings with CHECK constraints (ADR 0006)."""

from __future__ import annotations

from enum import StrEnum


class ReceiptDestination(StrEnum):
    """Where received goods go: a warehouse location, or straight into a shipment's container
    (factory stuffing)."""

    WAREHOUSE = "warehouse"
    CONTAINER = "container"


class GoodsReceiptStatus(StrEnum):
    POSTED = "posted"
    REVERSED = "reversed"


class ReceiptStatus(StrEnum):
    """How much of a purchase order has arrived (computed from its lines)."""

    NOT_RECEIVED = "not_received"
    PARTIALLY_RECEIVED = "partially_received"
    RECEIVED = "received"


class LotStatus(StrEnum):
    AVAILABLE = "available"
    # Held by a person (quality check, damage, dispute): not allocated or issued.
    ON_HOLD = "on_hold"
    # Its goods receipt was reversed.
    REVERSED = "reversed"


class LotSource(StrEnum):
    RECEIPT = "receipt"
    # Stock that was there before (opening balance), recorded by hand.
    OPENING = "opening"
    # --- #301 job work: processed goods or returned material back from a job worker (ADR 0414).
    JOB_WORK = "job_work"


class ExpiryState(StrEnum):
    NO_EXPIRY = "no_expiry"
    OK = "ok"
    EXPIRING = "expiring"
    EXPIRED = "expired"


class MovementKind(StrEnum):
    RECEIPT = "receipt"
    RECEIPT_REVERSAL = "receipt_reversal"
    OPENING = "opening"
    ISSUE = "issue"
    ADJUSTMENT = "adjustment"
    WRITE_OFF = "write_off"
    # --- #301 job work: material sent to a job worker (ADR 0414).
    ISSUE_JOB_WORK = "issue_job_work"


class ManualMovementKind(StrEnum):
    """The movements a person records on a lot (`POST /lots/{id}/movements`)."""

    ISSUE = "issue"
    ADJUSTMENT = "adjustment"
    WRITE_OFF = "write_off"


class AllocationTarget(StrEnum):
    SALES_ORDER_LINE = "sales_order_line"
    SHIPMENT_LINE = "shipment_line"


class AllocationStatus(StrEnum):
    ACTIVE = "active"
    RELEASED = "released"
    # Fully issued against.
    CONSUMED = "consumed"


class StockGroupBy(StrEnum):
    PRODUCT = "product"
    LOCATION = "location"
    LOT = "lot"


class VendorBillStatus(StrEnum):
    DRAFT = "draft"
    APPROVED = "approved"
    # Set by outgoing payments (money-gaps) through `settled_amount`.
    PARTIALLY_PAID = "partially_paid"
    PAID = "paid"
    CANCELLED = "cancelled"


# Statuses whose quantities count as billed (everything but cancelled; archived drafts excluded
# separately).
LIVE_BILL_STATUSES = frozenset(
    {
        VendorBillStatus.DRAFT,
        VendorBillStatus.APPROVED,
        VendorBillStatus.PARTIALLY_PAID,
        VendorBillStatus.PAID,
    }
)
# Bills that were approved for payment (they hold the receipts they were matched to).
APPROVED_BILL_STATUSES = frozenset(
    {VendorBillStatus.APPROVED, VendorBillStatus.PARTIALLY_PAID, VendorBillStatus.PAID}
)


class VendorBillTransition(StrEnum):
    """Where a person can move a bill (`POST /vendor-bills/{id}/transitions`)."""

    APPROVED = "approved"
    DRAFT = "draft"
    CANCELLED = "cancelled"


class MatchType(StrEnum):
    # Purchase order <-> bill.
    TWO_WAY = "two_way"
    # Purchase order <-> accepted goods receipts <-> bill.
    THREE_WAY = "three_way"
    # #196: a service bill has no purchase order, so nothing to match (ADR 0370).
    NONE = "none"


class MatchStatus(StrEnum):
    MATCHED = "matched"
    WITHIN_TOLERANCE = "within_tolerance"
    MISMATCH = "mismatch"
    # #196: service bills and their lines (ADR 0370).
    NOT_APPLICABLE = "not_applicable"


class MatchIssueCode(StrEnum):
    PRICE_OVER = "price_over"
    # Billed below the PO price: noted, never a mismatch.
    PRICE_UNDER = "price_under"
    QTY_OVER_ORDERED = "qty_over_ordered"
    QTY_OVER_RECEIVED = "qty_over_received"
    NOT_RECEIVED = "not_received"
    UNIT_NOT_CONVERTIBLE = "unit_not_convertible"
    NO_PRICE_ON_ORDER = "no_price_on_order"
    CHARGES_OVER = "charges_over"
    STATED_TOTAL_DIFFERS = "stated_total_differs"


class DutySource(StrEnum):
    """Where a PO's expected duty came from: typed by a person, or an import declaration
    (import-core)."""

    MANUAL = "manual"
    DECLARATION = "declaration"


LOT_EXPIRY_TIMER = "lot.expiry"
# Days before expiry the first alert fires (workspace setting) and the bounds a person may set.
DEFAULT_EXPIRY_ALERT_DAYS = 30
MAX_EXPIRY_ALERT_DAYS = 365


# --- #196 service bills (ADR 0370)


class VendorBillKind(StrEnum):
    """A supplier's bill for goods against a purchase order (ADR 0141), or a bill for a service
    (freight, customs broker, transport...) charged to shipments and sales orders (ADR 0370)."""

    GOODS = "goods"
    SERVICE = "service"


class CostCategory(StrEnum):
    """What a service-bill line pays for."""

    FREIGHT = "freight"
    CUSTOMS_BROKER = "customs_broker"
    TRANSPORT = "transport"
    INSPECTION = "inspection"
    BANK_CHARGES = "bank_charges"
    INSURANCE = "insurance"
    PORT = "port"
    OTHER = "other"
    # --- #301 job work: a job worker's processing charge (ADR 0414).
    PROCESSING = "processing"


class BillAllocationSubject(StrEnum):
    """What a service-bill line's amount is charged to."""

    SHIPMENT = "shipment"
    SALES_ORDER = "sales_order"
    # --- #301 job work: reserved for charging a line to a job work order (ADR 0414); the order
    # links its bills itself until vendor-bill allocations carry a job work order.
    JOB_WORK_ORDER = "job_work_order"


# A service line given as one amount: quantity 1, UN/ECE Rec 20 "one".
SERVICE_LINE_UNIT = "C62"
