"""Request validation for invoice drafts, notes, remittance lines and country packs (ADR 0102,
0104, 0105): exact decimals only, the right pairs of fields, clear refusals."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.core.payment_constants import InvoiceNoteKind, InvoiceNoteStatus
from app.schemas.country_pack import WorkspacePacksUpdate
from app.schemas.payments import (
    InvoiceCreate,
    InvoiceNoteCreate,
    InvoiceNoteUpdate,
    InvoiceTransitionRequest,
    InvoiceUpdate,
    RemittanceCreate,
    RemittanceLine,
)


def test_invoice_create_draft_flag_defaults_off() -> None:
    body = InvoiceCreate(sales_order_id=uuid.uuid4())
    assert body.draft is False
    assert InvoiceCreate(sales_order_id=uuid.uuid4(), draft=True).draft


def test_invoice_update_due_date_or_terms_not_both() -> None:
    with pytest.raises(ValidationError, match="not both"):
        InvoiceUpdate(due_date=date(2026, 12, 31), payment_terms_days=30)
    assert InvoiceUpdate(amount="10.50").amount == Decimal("10.50")


@pytest.mark.parametrize("amount", [10.5, "0", "-1", "1.23456"])
def test_amounts_are_exact_positive_strings(amount: object) -> None:
    with pytest.raises(ValidationError):
        InvoiceNoteCreate(kind=InvoiceNoteKind.CREDIT, amount=amount, reason="Quality claim")


def test_note_tax_part_within_amount() -> None:
    with pytest.raises(ValidationError, match="tax part"):
        InvoiceNoteCreate(
            kind=InvoiceNoteKind.DEBIT, amount="10", tax_amount="10.01", reason="Freight"
        )
    note = InvoiceNoteCreate(kind="credit", amount="10", tax_amount="1.80", reason=" Discount ")
    assert (note.kind, note.reason) == (InvoiceNoteKind.CREDIT, "Discount")


@pytest.mark.parametrize("reason", ["", "   ", "x" * 501])
def test_note_reason_required(reason: str) -> None:
    with pytest.raises(ValidationError):
        InvoiceNoteCreate(kind=InvoiceNoteKind.CREDIT, amount="1", reason=reason)


def test_note_cancel_needs_a_reason_and_only_cancels() -> None:
    with pytest.raises(ValidationError, match="reason"):
        InvoiceNoteUpdate(status=InvoiceNoteStatus.CANCELLED)
    with pytest.raises(ValidationError, match="goes with"):
        InvoiceNoteUpdate(cancel_reason="x")
    with pytest.raises(ValidationError, match="only be cancelled"):
        InvoiceNoteUpdate(status=InvoiceNoteStatus.ISSUED)
    ok = InvoiceNoteUpdate(status="cancelled", cancel_reason="Issued twice")
    assert ok.status is InvoiceNoteStatus.CANCELLED


def test_invoice_transition_only_cancel_with_reason() -> None:
    with pytest.raises(ValidationError):
        InvoiceTransitionRequest(to="paid", reason="x")
    with pytest.raises(ValidationError):
        InvoiceTransitionRequest(to="cancelled", reason=" ")
    assert InvoiceTransitionRequest(to="cancelled", reason="Duplicate").reason == "Duplicate"


def test_remittance_codes_are_normalised() -> None:
    body = RemittanceCreate(
        reference="IRM-1",
        remittance_date=date(2026, 6, 20),
        currency="usd",
        amount="100",
        purpose_code=" p0102 ",
        bank_code="synb0001234",
        remitter_country="de",
    )
    assert (body.currency, body.purpose_code, body.bank_code, body.remitter_country) == (
        "USD",
        "P0102",
        "SYNB0001234",
        "DE",
    )


def test_remittance_line_needs_a_target_and_whole_shipping_bill() -> None:
    with pytest.raises(ValidationError, match="invoice or a shipping bill"):
        RemittanceLine(amount="1")
    with pytest.raises(ValidationError, match="shipping bill number"):
        RemittanceLine(amount="1", invoice_id=uuid.uuid4(), port_code="INNSA1")
    line = RemittanceLine(
        amount="1", declaration_ref="7800001", declaration_date=date(2026, 6, 1), port_code="innsa1"
    )
    assert line.port_code == "INNSA1"
    assert RemittanceLine(amount="1", customs_declaration_id=uuid.uuid4()).invoice_id is None


def test_workspace_packs_codes() -> None:
    assert WorkspacePacksUpdate(codes=["ae", " eu "]).codes == ["AE", "EU"]
    with pytest.raises(ValidationError):
        WorkspacePacksUpdate(codes=["USA"])
    with pytest.raises(ValidationError):
        WorkspacePacksUpdate(codes=["AE"] * 41)
