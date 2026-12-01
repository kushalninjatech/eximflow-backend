"""An invoice's balance with credit and debit notes (ADR 0102): exact, and the status it implies."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.core.payment_constants import InvoiceStatus
from app.services.payments.balance import Balance

D = Decimal


@pytest.mark.parametrize(
    ("balance", "adjusted", "outstanding", "status"),
    [
        (Balance(D("100")), D("100"), D("100"), InvoiceStatus.OPEN),
        (Balance(D("100"), settled=D("40")), D("100"), D("60"), InvoiceStatus.PARTIALLY_PAID),
        (Balance(D("100"), settled=D("100")), D("100"), D("0"), InvoiceStatus.PAID),
        (Balance(D("100"), credited=D("100")), D("0"), D("0"), InvoiceStatus.CREDITED),
        (
            Balance(D("100"), credited=D("5"), settled=D("95")),
            D("95"),
            D("0"),
            InvoiceStatus.PAID,
        ),
        (
            Balance(D("100"), debited=D("12.50"), settled=D("100")),
            D("112.50"),
            D("12.50"),
            InvoiceStatus.PARTIALLY_PAID,
        ),
        (
            Balance(D("100"), debited=D("10"), credited=D("10")),
            D("100"),
            D("100"),
            InvoiceStatus.OPEN,
        ),
        (
            Balance(D("0.03"), credited=D("0.01"), settled=D("0.02")),
            D("0.02"),
            D("0.00"),
            InvoiceStatus.PAID,
        ),
        (
            Balance(D("12450.0000"), credited=D("0.0001"), settled=D("12449.9999")),
            D("12449.9999"),
            D("0"),
            InvoiceStatus.PAID,
        ),
    ],
)
def test_balance_and_status(
    balance: Balance, adjusted: Decimal, outstanding: Decimal, status: InvoiceStatus
) -> None:
    assert balance.adjusted == adjusted
    assert balance.outstanding == outstanding
    assert balance.valid
    assert balance.status() is status


@pytest.mark.parametrize(
    "balance",
    [
        Balance(D("100"), credited=D("100.01")),
        Balance(D("100"), settled=D("60"), credited=D("40.0001")),
        Balance(D("100"), settled=D("-1")),
        Balance(D("0")),
        Balance(D("100"), debited=D("-1")),
    ],
)
def test_invalid_balances(balance: Balance) -> None:
    assert not balance.valid


def test_notes_and_settlements_move_exactly() -> None:
    b = Balance(D("1000.00"), settled=D("400.00"))
    credited = b.with_note(credit=D("100.10"))
    assert credited.outstanding == D("499.90")
    assert credited.with_note(credit=D("-100.10")) == b
    debited = b.with_note(debit=D("0.01"))
    assert debited.outstanding == D("600.01")
    assert b.with_settlement(D("-400.00")).status() is InvoiceStatus.OPEN


def test_floats_are_refused() -> None:
    with pytest.raises(TypeError):
        Balance(100.0)  # type: ignore[arg-type]
