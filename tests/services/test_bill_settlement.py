"""Supplier-bill settlement by outgoing payments (#396, ADR 0372), hermetic: the settlement
arithmetic and status table, the minor-unit edge cases, the error builders and the schema fields.
Synthetic amounts only."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.core import copy
from app.core.buying_constants import VendorBillStatus
from app.schemas.money import OutgoingPaymentCreate, OutgoingPaymentRead, OutgoingPaymentUpdate
from app.services.outgoing_payment_service import PAYABLE_BILL_STATUSES, bill_not_payable
from app.services.vendor_bill_service import (
    SETTLED_BILL_STATUSES,
    Settlement,
    apply_payment,
    settled_status,
)

D = Decimal


@pytest.mark.parametrize(
    ("total", "settled", "status"),
    [
        (D("1000.00"), D("0"), VendorBillStatus.APPROVED),
        (D("1000.00"), D("0.01"), VendorBillStatus.PARTIALLY_PAID),
        (D("1000.00"), D("400.00"), VendorBillStatus.PARTIALLY_PAID),
        (D("1000.00"), D("999.99"), VendorBillStatus.PARTIALLY_PAID),
        (D("1000.00"), D("1000.00"), VendorBillStatus.PAID),
        (D("1000.0000"), D("1000"), VendorBillStatus.PAID),
        (D("1000"), D("1000"), VendorBillStatus.PAID),  # JPY, no minor unit
    ],
)
def test_status_follows_what_is_settled(total: Decimal, settled: Decimal, status: str) -> None:
    assert settled_status(total, settled) is status


def test_ac1_two_payments_settle_a_bill_partly_then_fully() -> None:
    first = apply_payment(D("1000.00"), D("0"), D("400.00"))
    assert first == Settlement(D("400.00"), D("600.00"), VendorBillStatus.PARTIALLY_PAID)
    second = apply_payment(D("1000.00"), first.settled, D("600.00"))
    assert second == Settlement(D("1000.00"), D("0.00"), VendorBillStatus.PAID)
    assert second.outstanding == 0


def test_a_payment_of_exactly_the_outstanding_pays_the_bill() -> None:
    after = apply_payment(D("3730.40"), D("1000.00"), D("2730.40"))
    assert (after.outstanding, after.status) == (D("0.00"), VendorBillStatus.PAID)


def test_jpy_without_minor_units() -> None:
    after = apply_payment(D("1000"), D("0"), D("1000"))
    assert after == Settlement(D("1000"), D("0"), VendorBillStatus.PAID)


def test_ac3_reversing_walks_paid_back_to_approved() -> None:
    paid = apply_payment(D("1000.00"), D("400.00"), D("600.00"))
    assert paid.status is VendorBillStatus.PAID
    # Cancelling the second of two payments: partly paid again.
    back = apply_payment(D("1000.00"), paid.settled, -D("600.00"))
    assert back == Settlement(D("400.00"), D("600.00"), VendorBillStatus.PARTIALLY_PAID)
    # Cancelling the first too: nothing settled, approved.
    none = apply_payment(D("1000.00"), back.settled, -D("400.00"))
    assert none == Settlement(D("0.00"), D("1000.00"), VendorBillStatus.APPROVED)


def test_arithmetic_is_exact_decimal() -> None:
    settled = D("0")
    for _ in range(10):
        settled = apply_payment(D("1.00"), settled, D("0.10")).settled
    assert settled == D("1.00")
    assert settled_status(D("1.00"), settled) is VendorBillStatus.PAID


@pytest.mark.parametrize(
    ("settled", "amount"),
    [(D("0"), D("1000.01")), (D("600.00"), D("400.01")), (D("0"), -D("0.01"))],
)
def test_never_outside_zero_and_the_total(settled: Decimal, amount: Decimal) -> None:
    # The services check first (409); the arithmetic refuses rather than break the CHECKs.
    with pytest.raises(ValueError, match="outside"):
        apply_payment(D("1000.00"), settled, amount)


def test_only_approved_and_partly_paid_bills_take_payments() -> None:
    assert {s.value for s in PAYABLE_BILL_STATUSES} == {"approved", "partially_paid"}
    # The stored status is a plain string; the set answers it as well as the enum.
    assert "partially_paid" in PAYABLE_BILL_STATUSES
    assert "paid" not in PAYABLE_BILL_STATUSES


def test_only_partly_paid_and_paid_bills_have_a_settlement_to_reverse() -> None:
    assert {s.value for s in SETTLED_BILL_STATUSES} == {"partially_paid", "paid"}


@pytest.mark.parametrize("status", ["draft", "cancelled", "paid"])
def test_not_payable_is_a_409_with_the_status(status: str) -> None:
    err = bill_not_payable("VB/26-27/0001", status)
    assert err.http_status == 409
    assert err.details == {"code": "vendor_bill_not_payable", "status": status}
    assert "VB/26-27/0001" in err.message
    assert copy.VENDOR_BILL_STATUS_LABELS[status].lower() in err.message


def test_error_copy_exists_and_never_says_agent() -> None:
    keys = (
        copy.MONEY["vendor_bill_not_found"],
        copy.MONEY["vendor_bill_not_payable"],
        copy.MONEY["vendor_bill_wrong_party"],
        copy.MONEY["vendor_bill_currency_mismatch"],
        copy.MONEY["payment_exceeds_outstanding"],
        copy.BUYING["vendor_bill_has_payments"],
        copy.BUYING["bill_settled_by"],
        copy.BUYING["bill_settlement_reversed"],
    )
    assert all(text and "agent" not in text.lower() for text in keys)


def _create_body(**kw: object) -> dict[str, object]:
    return {
        "payee_party_id": str(uuid.uuid4()),
        "amount": "400.00",
        "currency": "USD",
        "payment_date": "2026-11-28",
        **kw,
    }


def test_create_and_update_take_an_optional_bill() -> None:
    bill = uuid.uuid4()
    assert OutgoingPaymentCreate.model_validate(_create_body()).vendor_bill_id is None
    made = OutgoingPaymentCreate.model_validate(_create_body(vendor_bill_id=str(bill)))
    assert made.vendor_bill_id == bill
    patch = OutgoingPaymentUpdate.model_validate({"vendor_bill_id": str(bill)})
    assert (patch.vendor_bill_id, patch.model_fields_set) == (bill, {"vendor_bill_id"})
    # null unlinks a draft.
    cleared = OutgoingPaymentUpdate.model_validate({"vendor_bill_id": None})
    assert "vendor_bill_id" in cleared.model_fields_set
    with pytest.raises(ValidationError):
        OutgoingPaymentCreate.model_validate(_create_body(vendor_bill_id="not-a-uuid"))


def test_read_shows_the_bill_link() -> None:
    fields = OutgoingPaymentRead.model_fields
    assert {"vendor_bill_id", "vendor_bill_number"} <= set(fields)
    assert fields["vendor_bill_id"].is_required()
    assert fields["vendor_bill_number"].is_required()
