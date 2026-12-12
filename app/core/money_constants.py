"""Value sets for advances against orders, payments out, realised FX and the owner dashboard
(ADR 0121-0123). Each mirrors a CHECK constraint in migration 0062 (ADR 0006). Lowest layer:
imports nothing from the app."""

from __future__ import annotations

from enum import StrEnum

# ---------------------------------------------------------------- advances (ADR 0121)


class AdvanceStatus(StrEnum):
    """An advance's balance: nothing applied, part applied, all applied, or given back to the
    receipt (`released`, kept for the record)."""

    HELD = "held"
    PARTIALLY_APPLIED = "partially_applied"
    APPLIED = "applied"
    RELEASED = "released"


# Advances whose money still sits with the order (counted as advances held when not all applied).
LIVE_ADVANCE_STATUSES = frozenset(
    {AdvanceStatus.HELD, AdvanceStatus.PARTIALLY_APPLIED, AdvanceStatus.APPLIED}
)
UNAPPLIED_ADVANCE_STATUSES = frozenset({AdvanceStatus.HELD, AdvanceStatus.PARTIALLY_APPLIED})


class StatementLineKind(StrEnum):
    """Lines of a buyer's statement of account (ADR 0121 §8)."""

    INVOICE = "invoice"
    DEBIT_NOTE = "debit_note"
    CREDIT_NOTE = "credit_note"
    RECEIPT = "receipt"
    BANK_CHARGES = "bank_charges"
    ADVANCE_RECEIVED = "advance_received"
    ADVANCE_APPLIED = "advance_applied"
    UNMATCHED_RECEIPT = "unmatched_receipt"


# ---------------------------------------------------------------- payments out (ADR 0122)


class OutgoingPaymentKind(StrEnum):
    ADVANCE = "advance"
    PAYMENT = "payment"


class OutgoingPaymentStatus(StrEnum):
    DRAFTED = "drafted"
    RECORDED = "recorded"
    CANCELLED = "cancelled"


class OutgoingPaymentTransition(StrEnum):
    """Moves a person asks for with `POST /outgoing-payments/{id}/transitions`."""

    RECORDED = "recorded"
    CANCELLED = "cancelled"


class OutgoingPaymentMethod(StrEnum):
    BANK_TRANSFER = "bank_transfer"
    CHEQUE = "cheque"
    CARD = "card"
    CASH = "cash"
    OTHER = "other"


# ---------------------------------------------------------------- realised FX (ADR 0123)


class RealisedFxKind(StrEnum):
    # Money that settled the invoice directly.
    RECEIPT = "receipt"
    # An advance applied to the invoice: fixed at the advance's rate, no gain or loss.
    ADVANCE = "advance"


class RealisedFxStatus(StrEnum):
    COMPUTED = "computed"
    BOOKED_RATE_MISSING = "booked_rate_missing"
    REALISED_RATE_MISSING = "realised_rate_missing"


class FxRateBasis(StrEnum):
    """Where a rate to the base currency came from."""

    # The currency is the base currency: 1.
    BASE = "base"
    # Copied onto the invoice when it was issued.
    STORED = "stored"
    # Looked up in the recorded rates (ADR 0103 rule).
    RATE_TABLE = "rate_table"
    # The bank converted the receipt into the base currency (its own rate).
    BANK_CONVERSION = "bank_conversion"


class RealisedFxGroupBy(StrEnum):
    MONTH = "month"
    CUSTOMER = "customer"
    SHIPMENT = "shipment"
    INVOICE = "invoice"
    PAYMENT = "payment"


# ---------------------------------------------------------------- owner dashboard (ADR 0123)


class DashboardPeriod(StrEnum):
    MONTH = "month"
    QUARTER = "quarter"
    # The workspace's fiscal year.
    YEAR = "year"


class AlertSeverity(StrEnum):
    CRITICAL = "critical"
    WARNING = "warning"
    INFO = "info"


ALERT_SEVERITY_ORDER: tuple[AlertSeverity, ...] = tuple(AlertSeverity)


class AlertCode(StrEnum):
    OVERDUE_90_PLUS = "overdue_90_plus"
    OVERDUE = "overdue"
    SHIPMENT_BLOCKING = "shipment_blocking"
    PROCEEDS_DEADLINE_PASSED = "proceeds_deadline_passed"
    PROCEEDS_DEADLINE_NEAR = "proceeds_deadline_near"
    APPROVALS_WAITING = "approvals_waiting"
    FX_RATES_MISSING = "fx_rates_missing"
    RECEIPTS_UNMATCHED = "receipts_unmatched"
    ADVANCE_ON_CLOSED_ORDER = "advance_on_closed_order"


class ProceedsSource(StrEnum):
    """Why an export's proceeds deadline is at risk."""

    # Not (fully) paid yet.
    INVOICE = "invoice"
    # Paid, but the realisation (certificate) is not complete.
    REALISATION = "realisation"


# --- #241 bank facilities
class FacilityKind(StrEnum):
    """Trade-finance lines a bank sanctions. Jurisdiction-neutral in the core (rule 9): the
    workspace's country pack gives the local name (India: "Packing credit", "PCFC")."""

    PRE_SHIPMENT = "pre_shipment"
    PRE_SHIPMENT_FC = "pre_shipment_fc"
    BILL_DISCOUNTING = "bill_discounting"
    BILL_NEGOTIATION = "bill_negotiation"
    OVERDRAFT = "overdraft"
    IMPORT_LOAN = "import_loan"
    TRADE_LOAN = "trade_loan"


class DrawdownStatus(StrEnum):
    """`outstanding` until repaid; `overdue` once the due date has passed unpaid (timer)."""

    OUTSTANDING = "outstanding"
    REPAID = "repaid"
    OVERDUE = "overdue"


# Drawdowns that still count against the limit.
OPEN_DRAWDOWN_STATUSES = frozenset({DrawdownStatus.OUTSTANDING, DrawdownStatus.OVERDUE})

FACILITY_SUBJECT = "bank_facility"
DRAWDOWN_SUBJECT = "facility_drawdown"
FACILITY_DRAWDOWN_TIMER = "facility_drawdown_due"


def drawdown_timer_key(drawdown_id: object) -> str:
    return f"facility_drawdown:{drawdown_id}:due"


# --- #284 guarantees
class GuaranteeDirection(StrEnum):
    """`issued`: our bank issued it for us in favour of someone; `received`: in our favour."""

    ISSUED = "issued"
    RECEIVED = "received"


class GuaranteeInstrument(StrEnum):
    GUARANTEE = "guarantee"
    STANDBY_LC = "standby_lc"


class GuaranteePurpose(StrEnum):
    ADVANCE_PAYMENT = "advance_payment"
    PERFORMANCE = "performance"
    BID = "bid"
    CUSTOMS = "customs"
    PAYMENT = "payment"
    WARRANTY = "warranty"
    OTHER = "other"


class GuaranteeRules(StrEnum):
    """The rules the instrument is governed by."""

    URDG_758 = "urdg_758"
    ISP98 = "isp98"
    UCP600 = "ucp600"
    LOCAL_LAW = "local_law"
    NONE = "none"


class GuaranteeStatus(StrEnum):
    DRAFT = "draft"
    ACTIVE = "active"
    REDUCED = "reduced"
    CLAIMED = "claimed"
    RELEASED = "released"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


class GuaranteeTransition(StrEnum):
    """The moves a person may ask for; `reduced`, `claimed` and `expired` happen by themselves."""

    ACTIVE = "active"
    RELEASED = "released"
    CANCELLED = "cancelled"


class GuaranteeEventKind(StrEnum):
    REDUCTION = "reduction"
    CLAIM = "claim"
    RELEASE = "release"
    EXTENSION = "extension"


class ClaimResult(StrEnum):
    PAID = "paid"
    REFUSED = "refused"
    PENDING = "pending"


# The state machine, as a table: where each status may go by a person's request.
GUARANTEE_TRANSITIONS: dict[GuaranteeStatus, frozenset[GuaranteeTransition]] = {
    GuaranteeStatus.DRAFT: frozenset({GuaranteeTransition.ACTIVE, GuaranteeTransition.CANCELLED}),
    GuaranteeStatus.ACTIVE: frozenset(
        {GuaranteeTransition.RELEASED, GuaranteeTransition.CANCELLED}
    ),
    GuaranteeStatus.REDUCED: frozenset(
        {GuaranteeTransition.RELEASED, GuaranteeTransition.CANCELLED}
    ),
    GuaranteeStatus.CLAIMED: frozenset({GuaranteeTransition.RELEASED}),
    GuaranteeStatus.RELEASED: frozenset(),
    GuaranteeStatus.EXPIRED: frozenset(),
    GuaranteeStatus.CANCELLED: frozenset(),
}
# Statuses in which the guarantee is in force: it can be reduced, extended, claimed and it times out.
LIVE_GUARANTEE_STATUSES = frozenset({GuaranteeStatus.ACTIVE, GuaranteeStatus.REDUCED})

GUARANTEE_SUBJECT = "bank_guarantee"
GUARANTEE_DEADLINE_TIMER = "guarantee_deadline"


class GuaranteeDeadline(StrEnum):
    """The timers armed for a live guarantee (dedupe per guarantee and threshold)."""

    EXPIRY_30 = "expiry_30"
    EXPIRY_7 = "expiry_7"
    CLAIM_END = "claim_end"
    LAPSE = "lapse"


def guarantee_timer_key(guarantee_id: object, threshold: str, on: object) -> str:
    return f"bank_guarantee:{guarantee_id}:{threshold}:{on}"


# --- #652 pipeline
class PipelineStageKey(StrEnum):
    """The owner dashboard's pipeline, in order (HOM-04)."""

    QUOTED = "quoted"
    ORDERED = "ordered"
    IN_PRODUCTION = "in_production"
    READY_TO_SHIP = "ready_to_ship"
    ON_THE_WATER = "on_the_water"


# --- end #652


# --- #260 commissions payable (ADR 0411)
class OutgoingPaymentPurpose(StrEnum):
    """Why a payment out was made, when it isn't a supplier payment (null = a supplier payment)."""

    COMMISSION = "commission"


class CommissionAccrualStatus(StrEnum):
    """Where an accrued commission stands: owed, on a drafted payment, paid, or reversed."""

    ACCRUED = "accrued"
    IN_SETTLEMENT = "in_settlement"
    SETTLED = "settled"
    REVERSED = "reversed"


class CommissionSourceEvent(StrEnum):
    """What caused an accrual; with the source reference it is the accrual's identity."""

    INVOICE_FINALISED = "invoice_finalised"
    PAYMENT_ALLOCATED = "payment_allocated"
    ALLOCATION_REVERSED = "allocation_reversed"
    CREDIT_NOTE = "credit_note"
    CREDIT_NOTE_ADJUSTED = "credit_note_adjusted"
    INVOICE_CANCELLED = "invoice_cancelled"
    ORDER_FIRST_INVOICE = "order_first_invoice"


# --- end #260
