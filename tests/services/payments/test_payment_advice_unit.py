"""Payment advice suggestions (ADR 0063): deterministic invoice matching, and payments from an
advice email are never auto-applied."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest

from app.models.payments import Invoice, PaymentReceived
from app.services.payment_advice_service import match_invoices, normalise_ref
from app.services.payment_service import PaymentService


def inv(ref: str, amount: str, currency: str = "USD", **kw: str) -> Invoice:
    return Invoice(
        id=uuid.uuid4(),
        ref=ref,
        currency=currency,
        outstanding_amount=Decimal(amount),
        due_date=date(2026, 12, 15),
        **kw,
    )


@pytest.mark.parametrize(
    ("a", "b"),
    [("INV/26-27/0311", "inv 26-27-0311"), ("PI/26-27/088", "pi26 27 088"), ("PO-77", "po77")],
)
def test_references_compare_without_punctuation_or_case(a: str, b: str) -> None:
    assert normalise_ref(a) == normalise_ref(b)


def test_quoted_reference_wins_then_exact_amount() -> None:
    by_ref = inv("INV/26-27/0311", "5000.0000")
    by_pi = inv("INV/26-27/0312", "100.0000", pi_number="PI/26-27/088")
    by_amount = inv("INV/26-27/0313", "12450.0000")
    other_ccy = inv("INV/26-27/0314", "12450.0000", currency="EUR")
    out = match_invoices(
        [by_ref, by_pi, by_amount, other_ccy],
        references=["inv 26-27/0311", "PI/26-27/088"],
        amount=Decimal("12450"),
        currency="USD",
    )
    assert [(c.ref, c.matched_by) for c in out] == [
        ("INV/26-27/0311", "reference"),
        ("INV/26-27/0312", "reference"),
        ("INV/26-27/0313", "amount"),
    ]


def test_nothing_matches_without_references_or_amount() -> None:
    assert match_invoices([inv("A", "1")], references=[], amount=None, currency=None) == []


async def test_advice_payments_are_never_auto_applied() -> None:
    service = PaymentService.__new__(PaymentService)  # no repositories: must not be touched
    payment = PaymentReceived(source="advice_email", amount=Decimal(1), currency="USD")
    assert await service._auto_apply(payment) is False
