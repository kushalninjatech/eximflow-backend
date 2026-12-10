"""Component demand arithmetic (ADR 0731), pure: required quantity, need-by date, lead time,
the suggestion walk and an order's coverage. Exact `Decimal`; never floats."""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal

QTY = Decimal("0.0001")
PER_UNIT = Decimal("0.000001")
_ONE_DP = Decimal("0.1")
_HUNDRED = Decimal(100)
ZERO = Decimal(0)


def stored_per_unit(per_unit: Decimal) -> Decimal:
    """A BOM quantity converted to the component's unit, as stored (NUMERIC(18,6)): rounded up, so
    a tiny component never becomes 0."""
    return per_unit.quantize(PER_UNIT, rounding=ROUND_CEILING)


def stored_order_qty(order_qty: Decimal) -> Decimal:
    """A sales line's quantity converted to the finished product's unit, as stored (NUMERIC(18,4)):
    rounded up, so demand is never short."""
    return order_qty.quantize(QTY, rounding=ROUND_CEILING)


def required_quantity(per_unit: Decimal, order_qty: Decimal, scrap_pct: Decimal) -> Decimal:
    """`per_unit` (component unit) x `order_qty` x (1 + scrap %), rounded up to 4 decimals."""
    exact = per_unit * order_qty * (1 + scrap_pct / _HUNDRED)
    return exact.quantize(QTY, rounding=ROUND_CEILING)


@dataclass(frozen=True)
class SupplierLead:
    """A live supplier of a component: whether it is preferred, and its lead time (may be unset)."""

    preferred: bool
    lead_time_days: int | None


def lead_time(suppliers: Iterable[SupplierLead]) -> int:
    """The lead time used (ADR 0731 §3): the preferred live supplier's (unset counts as 0), else the
    smallest set one among the live suppliers, else 0."""
    found = list(suppliers)
    for s in found:
        if s.preferred:
            return s.lead_time_days or 0
    known = [s.lead_time_days for s in found if s.lead_time_days is not None]
    return min(known) if known else 0


def need_by(latest_ship_date: date | None, lead_time_days: int) -> date | None:
    """The latest ship date less the lead time; None without a ship date."""
    if latest_ship_date is None:
        return None
    return latest_ship_date - timedelta(days=lead_time_days)


@dataclass(frozen=True)
class OpenRow:
    """A demand row's place in the suggestion walk."""

    id: uuid.UUID
    need_by: date | None
    created_at: datetime
    open_qty: Decimal


def walk_key(row: OpenRow) -> tuple[bool, date, datetime, uuid.UUID]:
    """`(need_by NULLS LAST, created_at, id)`."""
    return (row.need_by is None, row.need_by or date.min, row.created_at, row.id)


def suggest(
    rows: Sequence[OpenRow], available: Decimal, on_order: Decimal
) -> tuple[Decimal, dict[uuid.UUID, Decimal]]:
    """Supply (`available + on_order`) covers the open rows in need-by order; what is left of
    each row is its suggestion. Returns the component's suggestion and each row's; they add up."""
    supply = max(ZERO, available) + max(ZERO, on_order)
    per_row: dict[uuid.UUID, Decimal] = {}
    for row in sorted(rows, key=walk_key):
        need = max(ZERO, row.open_qty)
        used = min(supply, need)
        supply -= used
        per_row[row.id] = need - used
    return sum(per_row.values(), ZERO), per_row


def open_quantity(required: Decimal, covered: Decimal) -> Decimal:
    return max(ZERO, required - covered)


def coverage(rows: Iterable[tuple[Decimal, Decimal]]) -> Decimal | None:
    """Mean over `(required, covered)` of `min(covered, required) / required`, as a percentage to
    one decimal (half up); None without rows. A row that needs nothing counts as covered."""
    shares = [
        Decimal(1) if required <= 0 else min(covered, required) / required
        for required, covered in rows
    ]
    if not shares:
        return None
    mean = sum(shares, ZERO) / len(shares)
    return (mean * _HUNDRED).quantize(_ONE_DP, rounding=ROUND_HALF_UP)
