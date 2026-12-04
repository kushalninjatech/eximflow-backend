"""Value sets for the commercial module: requirements (RFQs), quotations, sales orders / proforma
invoices and purchase orders. Each mirrors a CHECK constraint in migration 0011 (ADR 0006).

Lowest layer: imports nothing from the app.
"""

from __future__ import annotations

from enum import StrEnum


class RequirementStatus(StrEnum):
    NEW = "new"
    ANALYSING = "analysing"
    QUOTED = "quoted"
    WON = "won"
    LOST = "lost"
    CANCELLED = "cancelled"


class QuotationStatus(StrEnum):
    DRAFT = "draft"
    SENT = "sent"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    EXPIRED = "expired"
    SUPERSEDED = "superseded"


class SalesOrderStatus(StrEnum):
    DRAFT = "draft"
    PI_ISSUED = "pi_issued"
    CONFIRMED = "confirmed"
    PARTIALLY_SHIPPED = "partially_shipped"
    SHIPPED = "shipped"
    CLOSED = "closed"
    CANCELLED = "cancelled"


class PurchaseOrderStatus(StrEnum):
    DRAFT = "draft"
    ISSUED = "issued"
    ACKNOWLEDGED = "acknowledged"
    IN_PRODUCTION = "in_production"
    READY = "ready"
    DISPATCHED = "dispatched"
    CLOSED = "closed"
    CANCELLED = "cancelled"


class RequirementSource(StrEnum):
    """Where a requirement came from. `source_message_id` points at the message when there is one."""

    EMAIL = "email"
    WHATSAPP = "whatsapp"
    PHONE = "phone"
    PORTAL = "portal"
    MANUAL = "manual"


class IncotermCode(StrEnum):
    """Incoterms 2020 (FAS kept: still quoted for bulk). Same codes as the `incoterms` table."""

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


class PriceSource(StrEnum):
    """Where a quotation line's unit price came from."""

    MANUAL = "manual"
    LAST_QUOTATION = "last_quotation"
    LAST_SALES_ORDER = "last_sales_order"
    # From a price list (`GET /price-lists/lookup`; its `match.source_ref`), migration 0051.
    PRICE_LIST = "price_list"
    NONE = "none"


class CostSource(StrEnum):
    """Where a line's supplier cost came from."""

    MANUAL = "manual"
    PURCHASE_ORDER = "purchase_order"


class PricingStatus(StrEnum):
    """`complete`: every amount is known and totals are stored. `incomplete`: a draft still misses
    a price, the freight or the insurance its Incoterm needs; totals are empty until it doesn't."""

    COMPLETE = "complete"
    INCOMPLETE = "incomplete"


class FieldStatus(StrEnum):
    """Per-field state of the AI analysis of a requirement (filled by the RequirementGraph later)."""

    STATED = "stated"
    NOT_STATED = "not_stated"
    INFERRED = "inferred"
    CONFIRMED = "confirmed"


class EvidenceSource(StrEnum):
    MESSAGE = "message"
    DOCUMENT = "document"
    MANUAL = "manual"


class RequirementField(StrEnum):
    """Fields the AI analysis reports on, with confidence and evidence per field."""

    CUSTOMER = "customer"
    PRODUCT = "product"
    GRADE = "grade"
    QUANTITY = "quantity"
    PACKING = "packing"
    INCOTERM = "incoterm"
    DELIVERY_WINDOW = "delivery_window"
    PAYMENT_TERMS = "payment_terms"
    DOCUMENTS_REQUESTED = "documents_requested"
    DESTINATION = "destination"
    CURRENCY = "currency"
    TARGET_PRICE = "target_price"


class OrderGroupBy(StrEnum):
    STAGE = "stage"
    CUSTOMER = "customer"


class PurchaseOrderGroupBy(StrEnum):
    STAGE = "stage"
    SUPPLIER = "supplier"


# --- #255 commissions (ADR 0411)
class CommissionBasis(StrEnum):
    """What a commission is calculated on: a percentage of the order's FOB or invoice value, or a
    fixed amount per unit shipped or per order."""

    FOB_VALUE = "fob_value"
    INVOICE_VALUE = "invoice_value"
    FIXED_PER_UNIT = "fixed_per_unit"
    FIXED_PER_ORDER = "fixed_per_order"


# Bases priced as a percentage (`rate_pct`) or as a fixed amount (`amount` + `currency`).
COMMISSION_RATE_BASES: frozenset[CommissionBasis] = frozenset(
    {CommissionBasis.FOB_VALUE, CommissionBasis.INVOICE_VALUE}
)
COMMISSION_FIXED_BASES: frozenset[CommissionBasis] = frozenset(
    {CommissionBasis.FIXED_PER_UNIT, CommissionBasis.FIXED_PER_ORDER}
)


class CommissionEarnedOn(StrEnum):
    """When the commission is earned: the invoice is finalised, or the buyer has paid."""

    INVOICE_FINALISED = "invoice_finalised"
    PAYMENT_RECEIVED = "payment_received"


class CommissionAgreementStatus(StrEnum):
    ACTIVE = "active"
    SUSPENDED = "suspended"
    ENDED = "ended"


# --- #235 supplier rfqs
class SupplierRfqStatus(StrEnum):
    """A request for quotation sent to suppliers (RFQ-01); the buyer's RFQs are `requirements`."""

    DRAFT = "draft"
    SENT = "sent"
    QUOTED = "quoted"
    AWARDED = "awarded"
    CLOSED = "closed"
    CANCELLED = "cancelled"


# Where a supplier RFQ may go next. `cancelled` and `closed` are terminal; `cancelled` is allowed
# from every non-terminal state (ticket #235), an awarded one included.
SUPPLIER_RFQ_TRANSITIONS: dict[SupplierRfqStatus, frozenset[SupplierRfqStatus]] = {
    SupplierRfqStatus.DRAFT: frozenset({SupplierRfqStatus.SENT, SupplierRfqStatus.CANCELLED}),
    SupplierRfqStatus.SENT: frozenset({SupplierRfqStatus.QUOTED, SupplierRfqStatus.CANCELLED}),
    SupplierRfqStatus.QUOTED: frozenset({SupplierRfqStatus.AWARDED, SupplierRfqStatus.CANCELLED}),
    SupplierRfqStatus.AWARDED: frozenset({SupplierRfqStatus.CLOSED, SupplierRfqStatus.CANCELLED}),
    SupplierRfqStatus.CLOSED: frozenset(),
    SupplierRfqStatus.CANCELLED: frozenset(),
}
# Statuses that accept no more changes: quotes, PATCH and award answer 409 `not_editable`.
SUPPLIER_RFQ_LOCKED: frozenset[SupplierRfqStatus] = frozenset(
    {SupplierRfqStatus.AWARDED, SupplierRfqStatus.CLOSED, SupplierRfqStatus.CANCELLED}
)
SUPPLIER_RFQ_SERIES = "supplier_rfq"
SUPPLIER_RFQ_SUBJECT = "supplier_rfq"
SUPPLIER_RFQ_MAX_SUPPLIERS = 20


# --- #294 returns
class ReturnStatus(StrEnum):
    """A return of goods the buyer rejected (RET-01, ADR 0413)."""

    OPEN = "open"
    AGREED = "agreed"
    IN_TRANSIT = "in_transit"
    RECEIVED = "received"
    CLOSED = "closed"
    CANCELLED = "cancelled"


class ReturnResolution(StrEnum):
    CREDIT_NOTE = "credit_note"
    REPLACEMENT = "replacement"
    REPAIR = "repair"
    DISCOUNT_KEPT = "discount_kept"
    WRITE_OFF = "write_off"


class ReturnReason(StrEnum):
    QUALITY = "quality"
    DAMAGE = "damage"
    WRONG_ITEM = "wrong_item"
    SHORT_SHELF_LIFE = "short_shelf_life"
    EXCESS = "excess"
    OTHER = "other"


# Where `POST /returns/{id}/transitions` may move a return. `agreed` is reached only through
# `POST …/agree`; `in_transit` needs a physical return and `closed` straight from `agreed` needs
# none (the service checks both); `closed` and `cancelled` are terminal.
RETURN_TRANSITIONS: dict[ReturnStatus, frozenset[ReturnStatus]] = {
    ReturnStatus.OPEN: frozenset({ReturnStatus.CANCELLED}),
    ReturnStatus.AGREED: frozenset(
        {ReturnStatus.IN_TRANSIT, ReturnStatus.CLOSED, ReturnStatus.CANCELLED}
    ),
    ReturnStatus.IN_TRANSIT: frozenset({ReturnStatus.RECEIVED}),
    ReturnStatus.RECEIVED: frozenset({ReturnStatus.CLOSED}),
    ReturnStatus.CLOSED: frozenset(),
    ReturnStatus.CANCELLED: frozenset(),
}
# Statuses a re-import shipment can be created in (the return is agreed, goods not yet closed).
RETURN_REIMPORT_STATUSES: frozenset[ReturnStatus] = frozenset(
    {ReturnStatus.AGREED, ReturnStatus.IN_TRANSIT, ReturnStatus.RECEIVED}
)
RETURN_SERIES = "return"
RETURN_SUBJECT = "return"
# --- end #294
