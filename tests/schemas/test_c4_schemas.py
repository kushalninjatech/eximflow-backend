"""Request schemas of customs, LC and bank submissions (C4): what is refused before any service
runs (422)."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from pydantic import ValidationError

from app.schemas.bank_submission import (
    AcceptanceIn,
    BankSubmissionCreate,
    DiscrepancyCreate,
    SubmissionTransitionIn,
)
from app.schemas.customs import (
    ChecklistDecisionIn,
    CustomsJobUpdate,
    DeclarationCreate,
    DeclarationEventIn,
    DeclarationLineIn,
    DeclarationTransitionIn,
)
from app.schemas.letter_of_credit import LCCreate, LCTransitionIn, LCUpdate, ScrutinyUpdate

SID = str(uuid.uuid4())


def _bad(model: type[Any], data: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        model.model_validate(data)


def test_checklist_decisions() -> None:
    assert ChecklistDecisionIn.model_validate({"decision": "approve"}).corrections == []
    _bad(ChecklistDecisionIn, {"decision": "return"})
    _bad(ChecklistDecisionIn, {"decision": "approve", "corrections": [{"field": "FOB"}]})
    _bad(ChecklistDecisionIn, {"decision": "maybe"})
    ok = ChecklistDecisionIn.model_validate(
        {"decision": "return", "corrections": [{"field": " FOB value ", "expected": "45000"}]}
    )
    assert ok.corrections[0].field == "FOB value"


def test_customs_job_money_is_exact() -> None:
    job = CustomsJobUpdate.model_validate(
        {"charges": [{"description": "Agency", "currency": "inr", "amount": "3500.50"}]}
    )
    assert job.charges[0].currency == "INR"
    _bad(CustomsJobUpdate, {"charges": [{"description": "x", "currency": "INR", "amount": 1.5}]})
    _bad(CustomsJobUpdate, {"charges": [{"description": "x", "currency": "INR", "amount": "-1"}]})
    _bad(CustomsJobUpdate, {"colour": "red"})


@pytest.mark.parametrize(
    "line",
    [
        {"description": "x", "quantity": "1"},
        {"description": "x", "quantity_unit": "KGM"},
        {"description": ""},
        {"description": "x", "data": {"rodtep": 1.5}},
        {"description": "x", "value": 10.25},
    ],
)
def test_declaration_lines_refuse(line: dict[str, Any]) -> None:
    _bad(DeclarationLineIn, line)


def test_declaration_create_normalises_codes() -> None:
    d = DeclarationCreate.model_validate(
        {
            "shipment_id": SID,
            "type_code": " shipping_bill ",
            "country": "in",
            "customs_office": "innsa1",
            "exchange_rate": "84.123456",
            "data": {"sb_type": "free", "igst_amount": "100", "rodtep": True},
        }
    )
    assert (d.type_code, d.country, d.customs_office) == ("SHIPPING_BILL", "IN", "INNSA1")
    _bad(DeclarationCreate, {"shipment_id": SID, "type_code": "SB", "exchange_rate": "0"})
    _bad(DeclarationCreate, {"shipment_id": SID, "type_code": "SB", "exchange_rate": "1.1234567"})
    _bad(DeclarationCreate, {"shipment_id": SID, "type_code": "1SB"})


def test_events_and_cancellation() -> None:
    assert DeclarationEventIn.model_validate({"kind": "leo", "date": "2026-11-30"}).date.day == 30
    _bad(DeclarationEventIn, {"kind": "leo"})
    _bad(DeclarationTransitionIn, {"to": "cancelled"})
    _bad(DeclarationTransitionIn, {"to": "filed", "reason": "x"})


def test_lc_create_one_source() -> None:
    manual = LCCreate.model_validate(
        {"lc_number": "LC1", "expiry_date": "2027-01-01", "currency": "usd", "amount": "100"}
    )
    assert manual.mt700 is None
    assert manual.currency == "USD"
    _bad(LCCreate, {"lc_number": "LC1"})
    _bad(LCCreate, {"mt700": ":20:LC1\n:31D:270101X\n:32B:USD1,", "lc_number": "LC1"})
    _bad(
        LCCreate,
        {"lc_number": "LC1", "expiry_date": "2027-01-01", "currency": "USD", "amount": 1.0},
    )
    assert LCCreate.model_validate({"mt700": ":20:LC1\n:31D:270101X\n:32B:USD1,"}).lc_number is None


def test_lc_update_keeps_required_terms() -> None:
    assert LCUpdate.model_validate({"goods_description": None}).goods_description is None
    _bad(LCUpdate, {"amount": None})
    _bad(LCUpdate, {"expiry_date": None})
    _bad(LCUpdate, {"tolerance_plus_pct": "100.5"})
    _bad(LCTransitionIn, {"to": "done"})
    _bad(ScrutinyUpdate, {"items": [{"clause_key": "32B", "decision": "fine"}]})


def test_bank_submission_route_needs_its_lc() -> None:
    base = {
        "route": "lc",
        "bank_id": str(uuid.uuid4()),
        "currency": "USD",
        "amount": "10",
        "shipment_ids": [SID],
    }
    _bad(BankSubmissionCreate, base)
    assert BankSubmissionCreate.model_validate({**base, "lc_id": SID}).tenor_days == 0
    _bad(BankSubmissionCreate, {**base, "route": "dp", "lc_id": SID})
    _bad(BankSubmissionCreate, {**base, "route": "dp", "shipment_ids": [SID, SID]})
    _bad(BankSubmissionCreate, {**base, "route": "dp", "amount": "0"})


def test_acceptance_transitions_and_discrepancies() -> None:
    _bad(AcceptanceIn, {"date": "2026-12-01", "maturity": "2026-11-30"})
    assert AcceptanceIn.model_validate({"date": "2026-12-01", "maturity": "2026-12-01"}).ref is None
    _bad(SubmissionTransitionIn, {"to": "accepted"})
    _bad(SubmissionTransitionIn, {"to": "submitted", "amount": 1.5})
    _bad(DiscrepancyCreate, {"raised_on": "2026-12-01", "description": "x", "fee_amount": "5"})
    d = DiscrepancyCreate.model_validate(
        {"raised_on": "2026-12-01", "description": "x", "document_type_code": " bl "}
    )
    assert d.document_type_code == "BL"
