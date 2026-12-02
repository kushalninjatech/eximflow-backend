"""The bridge protocol is one contract (docs/plans/C7-tally.md): the API's schemas read the
bridge package's recorded fixtures, and the API's voucher builders produce the very entries the
bridge's XML fixtures were made from. Reads files only; never imports the bridge."""

from __future__ import annotations

import json
import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.schemas.tally import JobResult, LeaseResponse
from app.services.tally.vouchers import (
    AllocationFacts,
    Booking,
    InvoiceFacts,
    Ledgers,
    NoteFacts,
    PaymentFacts,
    VoucherTypes,
    bank_side,
    note_voucher,
    receipt_voucher,
    sales_voucher,
)

CONTRACT = Path(__file__).resolve().parents[3] / "connectors/tally-bridge/tests/fixtures/contract"
D = Decimal
PARTY = "Rhein Chemie Synthetic GmbH"


def load(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((CONTRACT / name).read_text(encoding="utf-8"))
    return data


@pytest.mark.parametrize("name", sorted(p.name for p in CONTRACT.glob("lease_*.json")))
def test_the_api_lease_schema_reads_every_bridge_fixture(name: str) -> None:
    raw = load(name)
    lease = LeaseResponse.model_validate(raw)
    dumped = lease.model_dump(mode="json")
    for job_in, job_out in zip(raw["jobs"], dumped["jobs"], strict=True):
        assert job_out["items"] == job_in["items"]


@pytest.mark.parametrize("name", sorted(p.name for p in CONTRACT.glob("result_*.json")))
def test_the_api_result_schema_reads_every_bridge_fixture(name: str) -> None:
    JobResult.model_validate(load(name))


def _entries(raw: dict[str, Any], op_index: int = 0) -> dict[str, Any]:
    items = [i for job in raw["jobs"] for i in job["items"] if i["op"] == "voucher.create"]
    voucher: dict[str, Any] = items[op_index]["voucher"]
    return voucher


def test_sales_fixture_matches_the_builder() -> None:
    expected = _entries(load("lease_sales.json"))
    built = sales_voucher(
        InvoiceFacts(uuid.uuid4(), "INV/26-27/0001", "USD", date(2026, 11, 20), D("12450.00")),
        party_ledger=PARTY,
        booking=Booking("USD", "INR", D("83.25")),
        ledgers=Ledgers(sales="Export Sales"),
        types=VoucherTypes(),
    ).model_dump(mode="json")
    for key in ("type", "number", "date", "entries"):
        assert built[key] == expected[key], key


def test_receipt_fixture_matches_the_builder() -> None:
    expected = _entries(load("lease_receipt.json"))
    payment = PaymentFacts(
        uuid.uuid4(),
        "USD",
        D("12425.00"),
        date(2026, 12, 1),
        None,
        None,
        converted_amount=D("1032517.50"),
        converted_currency="INR",
    )
    allocation = AllocationFacts(uuid.uuid4(), D("12425.00"), D("12425.00"), D("25.00"))
    bank = bank_side(
        payment, allocation, allocated_before=D(0), base="INR", payment_rate=None, label="x"
    )
    built = receipt_voucher(
        allocation,
        payment,
        InvoiceFacts(uuid.uuid4(), "INV/26-27/0001", "USD", date(2026, 11, 20), D("12450.00")),
        number="INV/26-27/0001/R1",
        party_ledger=PARTY,
        booking=Booking("USD", "INR", D("83.25")),
        cleared_before=D(0),
        bank=bank,
        ledgers=Ledgers(
            bank="Synthetic Bank Current Account",
            bank_charges="Bank Charges",
            forex="Forex Gain/Loss",
        ),
        types=VoucherTypes(),
    ).model_dump(mode="json")
    for key in ("type", "number", "date", "entries"):
        assert built[key] == expected[key], key


def test_credit_note_fixture_matches_the_builder() -> None:
    expected = _entries(load("lease_mixed.json"))
    built = note_voucher(
        NoteFacts(
            uuid.uuid4(),
            "CN/26-27/0001",
            "credit",
            date(2026, 11, 28),
            D("11800.00"),
            D("1800.00"),
            "short supply",
        ),
        InvoiceFacts(uuid.uuid4(), "INV/26-27/0002", "INR", date(2026, 11, 20), D("118000.00")),
        party_ledger='Sharma & Sons "Synthetic" Traders',
        booking=Booking("INR", "INR"),
        before=D(0),
        ledgers=Ledgers(credit_note="Sales Returns", tax="GST"),
        types=VoucherTypes(),
    ).model_dump(mode="json")
    for key in ("type", "number", "date", "entries"):
        assert built[key] == expected[key], key
