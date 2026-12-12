"""Scrip sales (#868): a `transfer` movement is a sale. Pure rules for its payment status, the
discount and the register report, and the read builders for sales and their receipts. No I/O."""

from __future__ import annotations

import builtins
from collections.abc import Callable, Mapping, Sequence
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from app.core.copy import scrip_sales as _copy
from app.models.scrip import (
    OPEN_SALE_PAYMENT_STATUSES,
    Scrip,
    ScripMovement,
    ScripSalePaymentStatus,
    ScripSaleReceipt,
)
from app.repositories.scrip import SaleTotalsRow, ScripTotalsRow
from app.schemas.scrip import (
    ScripSaleRead,
    ScripSaleReceiptRead,
    ScripSummaryLine,
)

ZERO = Decimal(0)
_HUNDRED = Decimal(100)
_CENT = Decimal("0.01")


def sale_payment_status(
    price: Decimal, received: Decimal, *, tracked: bool
) -> ScripSalePaymentStatus:
    """The status the amounts call for. A sale recorded before payments were tracked stays
    `not_tracked` until a receipt is recorded; a price of 0 is `paid` at once."""
    if not tracked:
        return ScripSalePaymentStatus.NOT_TRACKED
    if received >= price:
        return ScripSalePaymentStatus.PAID
    if received > 0:
        return ScripSalePaymentStatus.PART_PAID
    return ScripSalePaymentStatus.UNPAID


def outstanding(
    price: Decimal, received: Decimal, status: ScripSalePaymentStatus
) -> Decimal | None:
    """What the buyer still owes; None while the sale isn't tracked."""
    if status is ScripSalePaymentStatus.NOT_TRACKED:
        return None
    return max(price - received, ZERO)


def discount_pct(amount: Decimal, price: Decimal) -> Decimal:
    """(amount - price) / amount * 100, 2 decimals, half up. A sale at face value is 0.00."""
    if amount <= 0:
        return Decimal("0.00")
    return ((amount - price) / amount * _HUNDRED).quantize(_CENT, rounding=ROUND_HALF_UP)


def days_overdue(status: ScripSalePaymentStatus, due: date | None, today: date) -> int | None:
    """Days past the due date while the sale is still open, else None."""
    if status not in OPEN_SALE_PAYMENT_STATUSES or due is None or due >= today:
        return None
    return (today - due).days


def receipt_read(r: ScripSaleReceipt) -> ScripSaleReceiptRead:
    return ScripSaleReceiptRead(
        id=r.id,
        amount=r.amount,
        received_on=r.received_on,
        payment_id=r.payment_id,
        reference=r.reference,
        created_at=r.created_at,
        created_by=r.created_by,
        reversed_at=r.reversed_at,
        reversal_reason=r.reversal_reason,
    )


def live(receipts: Sequence[ScripSaleReceipt]) -> builtins.list[ScripSaleReceipt]:
    return [r for r in receipts if r.reversed_at is None]


def sale_outstanding(movements: Sequence[ScripMovement]) -> Decimal:
    """Σ outstanding over the live, tracked transfers."""
    total = ZERO
    for m in movements:
        if m.reversed_at is not None or m.payment_status is None or m.price is None:
            continue
        left = outstanding(m.price, m.received_amount, ScripSalePaymentStatus(m.payment_status))
        total += left or ZERO
    return total


def sale_read(
    m: ScripMovement,
    s: Scrip,
    programme_name: str,
    today: date,
) -> ScripSaleRead:
    assert m.price is not None
    assert m.counterparty is not None
    assert m.payment_status is not None
    status = ScripSalePaymentStatus(m.payment_status)
    return ScripSaleRead(
        movement_id=m.id,
        scrip_id=s.id,
        scrip_number=s.number,
        programme_code=s.programme_code,
        programme_name=programme_name,
        currency=s.currency,
        amount=m.amount,
        price=m.price,
        discount=m.amount - m.price,
        discount_pct=discount_pct(m.amount, m.price),
        on=m.on,
        counterparty=m.counterparty,
        buyer_party_id=m.buyer_party_id,
        payment_due_on=m.payment_due_on,
        received_amount=m.received_amount,
        outstanding_amount=outstanding(m.price, m.received_amount, status),
        payment_status=status,
        payment_status_label=_copy.SCRIP_SALE_PAYMENT_STATUS_LABELS[status.value],
        days_overdue=days_overdue(status, m.payment_due_on, today),
    )


def summary_lines(
    scrips: Sequence[ScripTotalsRow],
    sales: Sequence[SaleTotalsRow],
    received: Mapping[tuple[str, str], Decimal],
    programme_name: Callable[[str], str],
) -> builtins.list[ScripSummaryLine]:
    """One line per programme and currency (never summed across currencies), ordered by
    programme code then currency. The average discount weights each sale by its amount."""
    sold = {(r.programme_code, r.currency): r for r in sales}
    lines: builtins.list[ScripSummaryLine] = []
    for row in sorted(scrips, key=lambda r: (r.programme_code, r.currency)):
        key = (row.programme_code, row.currency)
        sale = sold.get(key)
        sale_amount = sale.sale_amount if sale else ZERO
        sale_price = sale.sale_price if sale else ZERO
        lines.append(
            ScripSummaryLine(
                programme_code=row.programme_code,
                programme_name=programme_name(row.programme_code),
                currency=row.currency,
                scrip_count=row.scrip_count,
                issued=row.issued,
                used=row.used,
                sold=row.sold,
                lapsed=row.lapsed,
                balance=row.balance,
                sales_count=sale.sales_count if sale else 0,
                sale_price=sale_price,
                discount=sale_amount - sale_price,
                average_discount_pct=discount_pct(sale_amount, sale_price) if sale else None,
                received=received.get(key, ZERO),
                outstanding=sale.outstanding if sale else ZERO,
                open_sales_count=sale.open_sales_count if sale else 0,
            )
        )
    return lines
