"""Status machines for requirements, quotations, sales orders and purchase orders (ADR 0024).

Every status change goes through `ensure_transition` with an explicit table of allowed moves; there
are no ad-hoc status updates. Pure: no I/O.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum

from app.core import copy
from app.core.exceptions import ConflictError
from app.core.order_constants import (
    PurchaseOrderStatus,
    QuotationStatus,
    RequirementStatus,
    SalesOrderStatus,
)

R = RequirementStatus
Q = QuotationStatus
S = SalesOrderStatus
P = PurchaseOrderStatus

REQUIREMENT_TRANSITIONS: Mapping[RequirementStatus, frozenset[RequirementStatus]] = {
    R.NEW: frozenset({R.ANALYSING, R.QUOTED, R.LOST, R.CANCELLED}),
    R.ANALYSING: frozenset({R.NEW, R.QUOTED, R.LOST, R.CANCELLED}),
    # quoted -> analysing: the buyer changed the requirement and it needs another look.
    R.QUOTED: frozenset({R.ANALYSING, R.WON, R.LOST, R.CANCELLED}),
    R.WON: frozenset(),
    # Reopen a lost requirement when the buyer comes back.
    R.LOST: frozenset({R.NEW}),
    R.CANCELLED: frozenset(),
}

QUOTATION_TRANSITIONS: Mapping[QuotationStatus, frozenset[QuotationStatus]] = {
    Q.DRAFT: frozenset({Q.SENT}),
    Q.SENT: frozenset({Q.ACCEPTED, Q.REJECTED, Q.EXPIRED, Q.SUPERSEDED}),
    Q.REJECTED: frozenset({Q.SUPERSEDED}),
    Q.EXPIRED: frozenset({Q.SUPERSEDED}),
    Q.ACCEPTED: frozenset(),
    Q.SUPERSEDED: frozenset(),
}

SALES_ORDER_TRANSITIONS: Mapping[SalesOrderStatus, frozenset[SalesOrderStatus]] = {
    S.DRAFT: frozenset({S.PI_ISSUED, S.CONFIRMED, S.CANCELLED}),
    S.PI_ISSUED: frozenset({S.CONFIRMED, S.CANCELLED}),
    S.CONFIRMED: frozenset({S.PARTIALLY_SHIPPED, S.SHIPPED, S.CANCELLED}),
    S.PARTIALLY_SHIPPED: frozenset({S.SHIPPED}),
    S.SHIPPED: frozenset({S.CLOSED}),
    S.CLOSED: frozenset(),
    S.CANCELLED: frozenset(),
}

PURCHASE_ORDER_TRANSITIONS: Mapping[PurchaseOrderStatus, frozenset[PurchaseOrderStatus]] = {
    P.DRAFT: frozenset({P.ISSUED, P.CANCELLED}),
    P.ISSUED: frozenset({P.ACKNOWLEDGED, P.IN_PRODUCTION, P.READY, P.DISPATCHED, P.CANCELLED}),
    P.ACKNOWLEDGED: frozenset({P.IN_PRODUCTION, P.READY, P.DISPATCHED, P.CANCELLED}),
    P.IN_PRODUCTION: frozenset({P.READY, P.DISPATCHED, P.CANCELLED}),
    P.READY: frozenset({P.DISPATCHED, P.CANCELLED}),
    P.DISPATCHED: frozenset({P.CLOSED}),
    P.CLOSED: frozenset(),
    P.CANCELLED: frozenset(),
}

# Moving into these needs a reason (kept on the record and in the audit log).
REASON_REQUIRED: frozenset[str] = frozenset(
    {R.LOST, R.CANCELLED, Q.REJECTED, S.CANCELLED, P.CANCELLED}
)

# Where a record's content (lines, prices, terms) may still change.
REQUIREMENT_EDITABLE = frozenset({R.NEW, R.ANALYSING, R.QUOTED, R.LOST})
QUOTATION_EDITABLE = frozenset({Q.DRAFT})
SALES_ORDER_PRICES_EDITABLE = frozenset({S.DRAFT})
SALES_ORDER_OPEN = frozenset({S.DRAFT, S.PI_ISSUED, S.CONFIRMED, S.PARTIALLY_SHIPPED, S.SHIPPED})
PURCHASE_ORDER_PRICES_EDITABLE = frozenset({P.DRAFT})
PURCHASE_ORDER_OPEN = frozenset(set(P) - {P.CLOSED, P.CANCELLED})

# Quotations that count on boards by default (superseded revisions would double the value).
QUOTATION_LIVE = frozenset(set(Q) - {Q.SUPERSEDED})
REVISABLE = frozenset({Q.SENT, Q.REJECTED, Q.EXPIRED})


def label(status: str) -> str:
    return copy.ORDER_STATUS_LABELS.get(status, status.replace("_", " ").capitalize())


def can_transition[E: StrEnum](table: Mapping[E, frozenset[E]], current: E, target: E) -> bool:
    return target in table.get(current, frozenset())


def ensure_transition[E: StrEnum](
    kind: str,
    table: Mapping[E, frozenset[E]],
    current: E,
    target: E,
    *,
    reason: str | None = None,
) -> None:
    """Raise 409 unless `current -> target` is in `table`, and 422-style 409 if a reason is due."""
    if not can_transition(table, current, target):
        raise ConflictError(
            copy.ORDERS["bad_transition"].format(
                kind=kind, current=label(current), target=label(target)
            ),
            details={"from": current.value, "to": target.value},
        )
    if target in REASON_REQUIRED and not (reason and reason.strip()):
        raise ConflictError(copy.ORDERS["reason_required"], details={"to": target.value})
