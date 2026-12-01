"""Supplier bill matching (ADR 0141 §2), pure.

Two-way: purchase order ↔ bill. Three-way: purchase order ↔ accepted goods receipts ↔ bill.
Quantities are compared cumulatively per purchase-order line (this bill plus every other live bill
of that line), in the PO line's unit. Prices are compared as amounts, so the comparison is exact:
the bill line's amount against round(quantity x PO net unit price), rounded once like every
printed amount (ADR 0023). Tolerances are percentages of the reference value.

Every finding is an issue with a severity: `mismatch` (needs a person), `within_tolerance`
(accepted by the workspace's tolerance) or `info` (noted only, e.g. a price below the order's).
A line's status is its worst issue; the bill's is the worst of its lines and its own issues.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum

from app.core.buying_constants import MatchIssueCode, MatchStatus, MatchType
from app.services.buying.quantities import with_tolerance
from app.services.pricing import round_money


class Severity(StrEnum):
    INFO = "info"
    WITHIN_TOLERANCE = "within_tolerance"
    MISMATCH = "mismatch"


_RANK = {Severity.INFO: 0, Severity.WITHIN_TOLERANCE: 1, Severity.MISMATCH: 2}


@dataclass(frozen=True, slots=True)
class Tolerances:
    quantity_pct: Decimal = Decimal(0)
    price_pct: Decimal = Decimal(0)
    amount_pct: Decimal = Decimal(0)


@dataclass(frozen=True, slots=True)
class OrderLineFacts:
    """A purchase-order line as the match sees it, in its own unit."""

    po_line_id: uuid.UUID
    line_no: int
    unit: str
    ordered: Decimal
    accepted: Decimal
    # The PO's unit price after the line discount, exact (None: the PO line has no price).
    net_unit_price: Decimal | None
    # Quantity on other live bills of this PO line.
    billed_elsewhere: Decimal = Decimal(0)


@dataclass(frozen=True, slots=True)
class BillLineFacts:
    line_no: int
    po_line_id: uuid.UUID
    # The billed quantity in the PO line's unit; None when the units don't convert.
    quantity: Decimal | None
    line_amount: Decimal
    unit: str


@dataclass(frozen=True, slots=True)
class ChargesFacts:
    """Freight and other charges: this bill's, other live bills' of the PO, and what the PO
    itself carries (freight + insurance)."""

    this_bill: Decimal = Decimal(0)
    elsewhere: Decimal = Decimal(0)
    on_order: Decimal = Decimal(0)


@dataclass(frozen=True, slots=True)
class Issue:
    code: MatchIssueCode
    severity: Severity
    detail: Mapping[str, str] = field(default_factory=dict)

    def as_json(self) -> dict[str, str]:
        return {"code": self.code.value, "severity": self.severity.value, **self.detail}


@dataclass(frozen=True, slots=True)
class LineMatch:
    line_no: int
    status: MatchStatus
    issues: tuple[Issue, ...]
    expected_amount: Decimal | None
    variance: Decimal | None


@dataclass(frozen=True, slots=True)
class BillMatch:
    status: MatchStatus
    issues: tuple[Issue, ...]
    lines: tuple[LineMatch, ...]


def _status(issues: Sequence[Issue]) -> MatchStatus:
    worst = max((_RANK[i.severity] for i in issues), default=0)
    if worst == _RANK[Severity.MISMATCH]:
        return MatchStatus.MISMATCH
    if worst == _RANK[Severity.WITHIN_TOLERANCE]:
        return MatchStatus.WITHIN_TOLERANCE
    return MatchStatus.MATCHED


def _s(value: Decimal) -> str:
    """An amount as computed (rounded once to the currency's minor unit)."""
    return format(value, "f")


def _q(value: Decimal) -> str:
    """A quantity as people read it: no trailing zeros, never exponent notation."""
    text = format(value.normalize(), "f")
    return "0" if text == "-0" else text


def _over(actual: Decimal, limit: Decimal, pct: Decimal) -> Severity | None:
    """None when `actual` is within `limit`; otherwise how bad it is."""
    if actual <= limit:
        return None
    return Severity.WITHIN_TOLERANCE if actual <= with_tolerance(limit, pct) else Severity.MISMATCH


def _price_issues(
    line: BillLineFacts, order: OrderLineFacts, currency: str, tol: Tolerances
) -> tuple[list[Issue], Decimal | None, Decimal | None]:
    if line.quantity is None:
        return [], None, None
    if order.net_unit_price is None:
        return [Issue(MatchIssueCode.NO_PRICE_ON_ORDER, Severity.MISMATCH)], None, None
    expected = round_money(line.quantity * order.net_unit_price, currency)
    variance = line.line_amount - expected
    detail = {"expected": _s(expected), "billed": _s(line.line_amount), "variance": _s(variance)}
    if variance < 0:
        return [Issue(MatchIssueCode.PRICE_UNDER, Severity.INFO, detail)], expected, variance
    severity = _over(line.line_amount, expected, tol.price_pct)
    if severity is None:
        return [], expected, variance
    return [Issue(MatchIssueCode.PRICE_OVER, severity, detail)], expected, variance


def _quantity_issues(
    order: OrderLineFacts, billed_here: Decimal, match_type: MatchType, tol: Tolerances
) -> list[Issue]:
    total = order.billed_elsewhere + billed_here
    issues: list[Issue] = []
    base = {"billed": _q(total), "unit": order.unit}
    severity = _over(total, order.ordered, tol.quantity_pct)
    if severity is not None:
        issues.append(
            Issue(MatchIssueCode.QTY_OVER_ORDERED, severity, {**base, "ordered": _s(order.ordered)})
        )
    if match_type is MatchType.THREE_WAY:
        if order.accepted <= 0:
            issues.append(Issue(MatchIssueCode.NOT_RECEIVED, Severity.MISMATCH, base))
        else:
            severity = _over(total, order.accepted, tol.quantity_pct)
            if severity is not None:
                issues.append(
                    Issue(
                        MatchIssueCode.QTY_OVER_RECEIVED,
                        severity,
                        {**base, "accepted": _q(order.accepted)},
                    )
                )
    return issues


def match_bill(
    *,
    match_type: MatchType,
    currency: str,
    lines: Sequence[BillLineFacts],
    order_lines: Mapping[uuid.UUID, OrderLineFacts],
    charges: ChargesFacts,
    computed_total: Decimal,
    stated_total: Decimal | None,
    tolerances: Tolerances,
) -> BillMatch:
    """Match one bill against its purchase order (and its receipts, three-way)."""
    billed: dict[uuid.UUID, Decimal] = defaultdict(Decimal)
    for ln in lines:
        if ln.quantity is not None:
            billed[ln.po_line_id] += ln.quantity
    qty_issues = {
        po_line_id: _quantity_issues(order_lines[po_line_id], qty, match_type, tolerances)
        for po_line_id, qty in billed.items()
    }
    out: list[LineMatch] = []
    for ln in lines:
        order = order_lines[ln.po_line_id]
        issues: list[Issue] = []
        if ln.quantity is None:
            issues.append(
                Issue(
                    MatchIssueCode.UNIT_NOT_CONVERTIBLE,
                    Severity.MISMATCH,
                    {"unit": ln.unit, "order_unit": order.unit},
                )
            )
        price, expected, variance = _price_issues(ln, order, currency, tolerances)
        issues.extend(price)
        issues.extend(qty_issues.get(ln.po_line_id, []))
        out.append(LineMatch(ln.line_no, _status(issues), tuple(issues), expected, variance))

    header: list[Issue] = []
    if charges.this_bill > 0:
        total_charges = charges.elsewhere + charges.this_bill
        severity = _over(total_charges, charges.on_order, tolerances.amount_pct)
        if severity is not None:
            header.append(
                Issue(
                    MatchIssueCode.CHARGES_OVER,
                    severity,
                    {"billed": _s(total_charges), "on_order": _s(charges.on_order)},
                )
            )
    if stated_total is not None and stated_total != computed_total:
        header.append(
            Issue(
                MatchIssueCode.STATED_TOTAL_DIFFERS,
                Severity.MISMATCH,
                {"stated": _s(stated_total), "computed": _s(computed_total)},
            )
        )
    every = [i for m in out for i in m.issues] + header
    return BillMatch(status=_status(every), issues=tuple(header), lines=tuple(out))
