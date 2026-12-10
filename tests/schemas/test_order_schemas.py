"""Order request schemas: exact decimals, codes, analysis placeholders, required pairs."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.order_constants import FieldStatus, RequirementField
from app.schemas.orders import (
    FieldAnalysis,
    PurchaseOrderUpdate,
    QuotationAccept,
    QuotationCreate,
    QuotationUpdate,
    RequirementCreate,
    RequirementLineIn,
    RequirementUpdate,
    SalesOrderCreate,
    SalesOrderUpdate,
)

CUSTOMER = str(uuid.uuid4())


def quotation(**kw: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "customer_id": CUSTOMER,
        "currency": "usd",
        "incoterm": "CIF",
        "lines": [
            {"description": " Acetone ", "quantity": "10", "unit": "kgm", "unit_price": "1.5"}
        ],
    }
    body.update(kw)
    return body


def test_quotation_normalises_codes_and_keeps_decimals_exact() -> None:
    q = QuotationCreate.model_validate(quotation(freight_amount="1850.25"))
    assert q.currency == "USD"
    assert q.lines[0].unit == "KGM"
    assert q.lines[0].description == "Acetone"
    assert q.lines[0].unit_price == Decimal("1.5")
    assert q.freight_amount == Decimal("1850.25")
    assert q.insurance_cover_pct == Decimal(110)
    assert q.lines[0].discount_pct == Decimal(0)


@pytest.mark.parametrize(
    "overrides",
    [
        {"currency": "XAU"},
        {"currency": "ABC"},
        {"currency": "US"},
        {"incoterm": "C&F"},
        {"lines": []},
        {"freight_amount": 10.5},
        {"freight_amount": "-1"},
        {"freight_amount": "1.12345"},
        {"insurance_rate_pct": "0"},
        {"insurance_rate_pct": "101"},
        {"insurance_cover_pct": "99.99"},
        {"insurance_cover_pct": "201"},
        {"discount_pct": "100.5"},
        {"lines": [{"description": "x", "quantity": "0", "unit": "KGM"}]},
        {"lines": [{"description": "x", "quantity": "1", "unit": "kilograms"}]},
        {"lines": [{"description": "", "quantity": "1", "unit": "KGM"}]},
        {"lines": [{"description": "x", "quantity": "1", "unit": "KGM", "unit_cost": 0.5}]},
        {"lines": [{"description": "x", "quantity": "1", "unit": "KGM", "colour": "red"}]},
        {"extra": 1},
    ],
)
def test_quotation_rejects(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        QuotationCreate.model_validate(quotation(**overrides))


def test_updates_cannot_blank_required_fields() -> None:
    for model, name in (
        (QuotationUpdate, "currency"),
        (QuotationUpdate, "incoterm"),
        (SalesOrderUpdate, "incoterm"),
        (PurchaseOrderUpdate, "order_date"),
        (RequirementUpdate, "received_at"),
    ):
        with pytest.raises(ValidationError):
            model.model_validate({name: None})
    # Optional fields can be cleared.
    assert PurchaseOrderUpdate.model_validate({"incoterm": None}).incoterm is None
    assert QuotationUpdate.model_validate({"freight_amount": None}).model_fields_set == {
        "freight_amount"
    }


def test_requirement_line_quantity_and_unit_go_together() -> None:
    RequirementLineIn.model_validate({"description": "x"})
    RequirementLineIn.model_validate({"description": "x", "quantity": "5", "unit": "TNE"})
    with pytest.raises(ValidationError, match="quantity and its unit"):
        RequirementLineIn.model_validate({"description": "x", "quantity": "5"})
    with pytest.raises(ValidationError):
        RequirementLineIn.model_validate({"description": "x", "unit": "TNE"})


def test_requirement_fields() -> None:
    r = RequirementCreate.model_validate(
        {
            "destination_port": "deham",
            "destination_country": "de",
            "received_at": "2026-12-01T08:00:00+05:30",
            "analysis": {"incoterm": {"status": "not_stated"}},
        }
    )
    assert r.destination_port == "DEHAM"
    assert r.analysis[RequirementField.INCOTERM].status is FieldStatus.NOT_STATED
    with pytest.raises(ValidationError):
        RequirementCreate.model_validate({"received_at": "2026-12-01T08:00:00"})  # naive
    with pytest.raises(ValidationError):
        RequirementCreate.model_validate(
            {"delivery_from": "2027-02-02", "delivery_to": "2027-02-01"}
        )
    with pytest.raises(ValidationError):
        RequirementCreate.model_validate({"documents_requested": ["x"] * 31})


def test_field_analysis() -> None:
    fa = FieldAnalysis.model_validate(
        {
            "status": "stated",
            "confidence": "0.91",
            "evidence": [
                {"source": "document", "ref_id": str(uuid.uuid4()), "page": 2, "quote": "16 MT"}
            ],
        }
    )
    assert fa.confidence == Decimal("0.91")
    for bad in (
        {"status": "stated", "confidence": 0.9},
        {"status": "stated", "confidence": "1.01"},
        {"status": "stated", "evidence": [{"source": "rumour"}]},
        {"status": "stated", "evidence": [{"source": "message", "page": 0}]},
        {"status": "stated", "evidence": [{"source": "message"}] * 11},
    ):
        with pytest.raises(ValidationError):
            FieldAnalysis.model_validate(bad)


def test_advance_is_percent_or_amount() -> None:
    QuotationAccept.model_validate({"advance_pct": "30"})
    QuotationAccept.model_validate({"advance_amount": "1000"})
    with pytest.raises(ValidationError, match="not both"):
        QuotationAccept.model_validate({"advance_pct": "30", "advance_amount": "1"})
    base = {
        "customer_id": CUSTOMER,
        "currency": "EUR",
        "incoterm": "FOB",
        "lines": [
            {"product_id": str(uuid.uuid4()), "description": "x", "quantity": "1", "unit": "KGM"}
        ],
    }
    with pytest.raises(ValidationError):
        SalesOrderCreate.model_validate({**base, "advance_pct": "10", "advance_amount": "1"})
    with pytest.raises(ValidationError):
        SalesOrderCreate.model_validate(
            {**base, "lines": [{"description": "x", "quantity": "1", "unit": "KGM"}]}
        )
