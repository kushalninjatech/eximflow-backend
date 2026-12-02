"""Sell-side extras (P1, ADRs 0136-0138): buyer purchase orders compared with the quotation,
sample requests and dispatch, LC terms sheets. Fixed value sets; each stored one is mirrored by a
CHECK constraint in migration 0072 (ADR 0006)."""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from typing import Final

# ---------------------------------------------------------------- buyer purchase orders (ADR 0136)


class BuyerPoStatus(StrEnum):
    CURRENT = "current"
    # A later capture (the buyer's revised PO) replaced it.
    SUPERSEDED = "superseded"


class CaptureMethod(StrEnum):
    MANUAL = "manual"  # typed by a person
    AI = "ai"  # read from the PO document by a reader, with evidence on every value


class BaselineKind(StrEnum):
    """What the buyer's PO is compared with: the quotation the order was accepted from, or the
    order itself when it was typed in without one."""

    QUOTATION = "quotation"
    SALES_ORDER = "sales_order"


class DifferenceSeverity(StrEnum):
    BLOCKING = "blocking"
    WARNING = "warning"
    INFO = "info"


class DifferenceStatus(StrEnum):
    OPEN = "open"
    # The latest comparison no longer finds it (the capture was corrected).
    RESOLVED = "resolved"


class DifferenceDecision(StrEnum):
    PENDING = "pending"
    # We accept the PO as it is on this point.
    ACCEPTED = "accepted"
    # We don't: the buyer is asked to amend the PO.
    REJECTED = "rejected"


class DifferenceCode(StrEnum):
    CURRENCY = "currency"
    INCOTERM = "incoterm"
    INCOTERM_PLACE = "incoterm_place"
    PAYMENT_METHOD = "payment_method"
    PAYMENT_TERMS = "payment_terms"
    LINE_NOT_QUOTED = "line_not_quoted"
    LINE_NOT_ORDERED = "line_not_ordered"
    LINE_PRODUCT = "line_product"
    LINE_MATCHED_BY_POSITION = "line_matched_by_position"
    LINE_UNIT = "line_unit"
    LINE_QUANTITY = "line_quantity"
    LINE_PRICE_LOWER = "line_price_lower"
    LINE_PRICE_HIGHER = "line_price_higher"
    LINE_AMOUNT = "line_amount"
    TOTAL = "total"
    LATEST_SHIP_DATE = "latest_ship_date"
    PARTIAL_SHIPMENT = "partial_shipment"
    TRANSHIPMENT = "transhipment"
    DOCUMENT_NOT_PLANNED = "document_not_planned"
    DOCUMENT_UNKNOWN = "document_unknown"
    MARKING = "marking"
    QUOTATION_EXPIRED = "quotation_expired"


# Severities that need a person's decision before the order is confirmed.
DECIDABLE: Final = frozenset({DifferenceSeverity.BLOCKING, DifferenceSeverity.WARNING})

# ---------------------------------------------------------------- samples (ADR 0137)


class SampleStatus(StrEnum):
    REQUESTED = "requested"
    PREPARED = "prepared"
    DISPATCHED = "dispatched"
    APPROVED = "approved"  # the buyer's feedback
    REJECTED = "rejected"  # the buyer's feedback
    CONVERTED = "converted"  # a quotation was drafted from it
    CANCELLED = "cancelled"


class SampleFeedback(StrEnum):
    APPROVED = "approved"
    REJECTED = "rejected"


S = SampleStatus
SAMPLE_TRANSITIONS: Final[Mapping[SampleStatus, frozenset[SampleStatus]]] = {
    S.REQUESTED: frozenset({S.PREPARED, S.DISPATCHED, S.CANCELLED}),
    S.PREPARED: frozenset({S.REQUESTED, S.DISPATCHED, S.CANCELLED}),
    S.DISPATCHED: frozenset({S.APPROVED, S.REJECTED}),
    S.APPROVED: frozenset({S.CONVERTED}),
    S.REJECTED: frozenset(),
    S.CONVERTED: frozenset(),
    S.CANCELLED: frozenset(),
}
# Moves `POST /samples/{id}/transitions` makes; dispatch, feedback and conversion have actions.
SAMPLE_MANUAL_TARGETS: Final = frozenset({S.REQUESTED, S.PREPARED, S.CANCELLED})
# Where lines and the request itself may still change.
SAMPLE_EDITABLE: Final = frozenset({S.REQUESTED, S.PREPARED})
# Past dispatch: the courier and its tracking number are known.
SAMPLE_SHIPPED: Final = frozenset({S.DISPATCHED, S.APPROVED, S.REJECTED, S.CONVERTED})
SAMPLE_CLOSED: Final = frozenset({S.REJECTED, S.CONVERTED, S.CANCELLED})

SAMPLE_SERIES: Final = "sample"
SAMPLE_FEEDBACK_TIMER: Final = "sample.feedback_due"
# Days after dispatch to ask for feedback when the person sets no date.
DEFAULT_FEEDBACK_DAYS: Final = 14
SAMPLE_SUBJECT: Final = "sample"

# ---------------------------------------------------------------- LC terms sheets (ADR 0137)


class TermsSheetStatus(StrEnum):
    DRAFT = "draft"
    SENT = "sent"  # recorded as sent to the buyer (the sending itself goes through messages)
    SUPERSEDED = "superseded"


TERMS_SHEET_LIVE: Final = frozenset({TermsSheetStatus.DRAFT, TermsSheetStatus.SENT})
LC_TERMS_SERIES: Final = "lc_terms_sheet"


class TermSource(StrEnum):
    """Where a clause of the terms sheet came from (shown beside it)."""

    ORDER = "order"  # the sales order (amount, dates, flags, goods)
    RULE_PACK = "rule_pack"  # required documents from the rule-pack engine
    UCP_600 = "ucp_600"  # a UCP 600 default (presentation period, tolerance for bulk goods)
    DEFAULT = "default"  # our standard beneficiary-friendly wording
    PERSON = "person"  # changed by a person


class DeviationSeverity(StrEnum):
    BLOCKING = "blocking"
    WARNING = "warning"
    INFO = "info"
