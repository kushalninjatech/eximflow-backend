"""Request validation for the payments API (no database)."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.schemas.payments import (
    AllocateRequest,
    FxRateCreate,
    FxRateRead,
    IncentiveCreate,
    IncentiveUpdate,
    InvoiceCreate,
    PaymentCreate,
    PaymentSettingsUpdate,
    StageRecord,
)

SO = uuid.uuid4()


def test_invoice_create_defaults_and_dates() -> None:
    body = InvoiceCreate(sales_order_id=SO)
    assert body.kind == "commercial"
    with pytest.raises(ValidationError, match="before the issue date"):
        InvoiceCreate(sales_order_id=SO, issue_date=date(2026, 12, 2), due_date=date(2026, 12, 1))
    with pytest.raises(ValidationError, match="not both"):
        InvoiceCreate(sales_order_id=SO, due_date=date(2026, 12, 1), payment_terms_days=10)
    with pytest.raises(ValidationError):
        InvoiceCreate.model_validate({"sales_order_id": str(SO), "amount": 10.5})
    with pytest.raises(ValidationError):
        InvoiceCreate.model_validate({"sales_order_id": str(SO), "surprise": 1})


def test_payment_create() -> None:
    p = PaymentCreate.model_validate(
        {"amount": "12450.00", "currency": "usd", "value_date": "2026-12-01"}
    )
    assert p.currency == "USD"
    assert p.amount == Decimal("12450.00")
    for bad in (
        {"amount": "0"},
        {"amount": 1.0},
        {"amount": "1", "source": "statement_line"},
        {"amount": "1", "bank_charges": "-1"},
        {"amount": "1", "fx_rate": "1.123456789"},
    ):
        with pytest.raises(ValidationError):
            PaymentCreate.model_validate({"currency": "USD", "value_date": "2026-12-01", **bad})


def test_allocate_request() -> None:
    inv = uuid.uuid4()
    req = AllocateRequest.model_validate({"lines": [{"invoice_id": str(inv), "amount": "1"}]})
    assert req.lines[0].bank_charges == 0
    with pytest.raises(ValidationError, match="once"):
        AllocateRequest.model_validate({"lines": [{"invoice_id": str(inv), "amount": "1"}] * 2})
    with pytest.raises(ValidationError):
        AllocateRequest.model_validate({"lines": []})
    with pytest.raises(ValidationError):
        AllocateRequest.model_validate(
            {"lines": [{"invoice_id": str(inv), "amount": "1"}], "confidence": "1.5"}
        )


def test_fx_rate_eight_decimals() -> None:
    body = FxRateCreate.model_validate(
        {"base": "eur", "quote": "usd", "rate_date": "2026-12-01", "rate": "1.08500000"}
    )
    assert (body.base, body.quote) == ("EUR", "USD")
    read = FxRateRead(
        id=uuid.uuid4(),
        base="EUR",
        quote="USD",
        rate_date=date(2026, 12, 1),
        rate=Decimal("1.085"),
        source="manual",  # type: ignore[arg-type]
        created_at="2026-12-01T00:00:00Z",  # type: ignore[arg-type]
    )
    assert read.model_dump(mode="json")["rate"] == "1.08500000"


def test_settings_update_pairs_limit_and_currency() -> None:
    assert PaymentSettingsUpdate().auto_apply_max_amount is None
    with pytest.raises(ValidationError, match="together"):
        PaymentSettingsUpdate.model_validate({"auto_apply_max_amount": "100"})
    s = PaymentSettingsUpdate.model_validate({"charges_caps": {"eur": "50"}})
    assert s.charges_caps == {"EUR": Decimal(50)}


def test_incentive_create_facts_and_amounts() -> None:
    ship = uuid.uuid4()
    body = IncentiveCreate.model_validate(
        {
            "shipment_id": str(ship),
            "programme_code": " rodtep ",
            "declaration_data": {"rodtep_claimed": True, "invoice_value": "1.00"},
        }
    )
    assert body.programme_code == "RODTEP"
    bad: list[dict[str, object]] = [
        {"declaration_data": {"Bad Key": 1}},
        {"declaration_data": {"x": [1]}},
        {"declaration_data": {"x": 1.5}},
        {"declaration_data": {"x": "y" * 201}},
        {"expected_amount": "10"},
        {"programme_code": "1BAD"},
    ]
    for extra in bad:
        with pytest.raises(ValidationError):
            IncentiveCreate.model_validate(
                {"shipment_id": str(ship), "programme_code": "RODTEP", **extra}
            )
    update = IncentiveUpdate.model_validate({"declaration_data": {"egm_filed": True}})
    assert update.model_fields_set == {"declaration_data"}


def test_stage_record() -> None:
    assert StageRecord(stage="bank_advice").reference is None
    with pytest.raises(ValidationError):
        StageRecord(stage="Bank Advice")
