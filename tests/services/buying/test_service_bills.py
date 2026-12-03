"""Service bills, hermetic (ADR 0370): line amounts and allocation rounding (USD, JPY, a line with
tax), the create body's goods/service discriminator, 422 `service_bill_fields` for fields of the
other kind, and goods-only match types."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any, get_args

import pytest
from pydantic import TypeAdapter, ValidationError

from app.core.buying_constants import (
    SERVICE_LINE_UNIT,
    BillAllocationSubject,
    MatchType,
)
from app.core.exceptions import UnprocessableError
from app.schemas.buying import (
    AllocationIn,
    AllocationsPut,
    AnyBillCreate,
    GoodsMatchType,
    PurchasingSettingsUpdate,
    ServiceBillCreate,
    ServiceBillLineIn,
    VendorBillCreate,
    VendorBillUpdate,
)
from app.services.vendor_bill_service import allocation_amounts, service_line_amounts

ID = str(uuid.UUID(int=7))
OTHER = str(uuid.UUID(int=8))
BODY = TypeAdapter(AnyBillCreate)


def line(**kw: Any) -> ServiceBillLineIn:
    return ServiceBillLineIn.model_validate(
        {"cost_category": "freight", "description": "Ocean freight", **kw}
    )


def allocations(*amounts: str, sales_order: bool = False) -> list[AllocationIn]:
    key = "sales_order_id" if sales_order else "shipment_id"
    return [
        AllocationIn.model_validate({key: str(uuid.UUID(int=100 + i)), "amount": a})
        for i, a in enumerate(amounts)
    ]


def service_body(**kw: Any) -> dict[str, Any]:
    return {
        "kind": "service",
        "supplier_id": ID,
        "supplier_bill_number": "SW-26-1187",
        "bill_date": "2026-11-28",
        "currency": "USD",
        "lines": [{"cost_category": "freight", "description": "Ocean freight", "amount": "10"}],
        **kw,
    }


def goods_body(**kw: Any) -> dict[str, Any]:
    return {
        "purchase_order_id": ID,
        "supplier_bill_number": "INV-1",
        "bill_date": "2026-11-28",
        "lines": [{"purchase_order_line_id": ID, "quantity": "1", "unit_price": "2"}],
        **kw,
    }


def code_of(exc: pytest.ExceptionInfo[UnprocessableError]) -> str:
    return str(exc.value.details["code"])


# ---------------------------------------------------------------- line amounts


def test_a_typed_amount_is_one_unit_of_the_service() -> None:
    assert service_line_amounts(1, line(amount="3400.00"), "USD") == (
        Decimal(1),
        SERVICE_LINE_UNIT,
        Decimal("3400.00"),
        Decimal("3400.00"),
    )


@pytest.mark.parametrize(
    ("quantity", "price", "currency", "amount"),
    [
        ("3", "0.3333", "USD", "1.00"),
        ("2", "1700.005", "USD", "3400.01"),
        ("3", "333.5", "JPY", "1001"),
        ("2", "1250.25", "JPY", "2501"),
        ("1", "1.2345", "KWD", "1.235"),
    ],
)
def test_quantity_times_price_is_rounded_once_half_up(
    quantity: str, price: str, currency: str, amount: str
) -> None:
    got = service_line_amounts(2, line(quantity=quantity, unit="XCN", unit_price=price), currency)
    assert got == (Decimal(quantity), "XCN", Decimal(price), Decimal(amount))


@pytest.mark.parametrize(("amount", "currency"), [("10.005", "USD"), ("1250.5", "JPY")])
def test_a_typed_amount_must_fit_the_currency(amount: str, currency: str) -> None:
    with pytest.raises(UnprocessableError) as exc:
        service_line_amounts(3, line(amount=amount), currency)
    assert code_of(exc) == "too_precise"
    assert exc.value.details["line"] == 3


# ---------------------------------------------------------------- allocations


def test_allocations_up_to_the_line_amount() -> None:
    assert allocation_amounts(1, Decimal("3400.00"), allocations("1700", "1700"), "USD") == [
        Decimal("1700.00"),
        Decimal("1700.00"),
    ]
    # Less than the line is fine: the rest is unallocated overhead.
    assert allocation_amounts(1, Decimal("3400.00"), allocations("1000"), "USD") == [
        Decimal("1000.00")
    ]
    assert allocation_amounts(1, Decimal("3400.00"), [], "USD") == []


def test_jpy_allocations_are_each_rounded_once() -> None:
    assert allocation_amounts(
        1, Decimal("5000"), allocations("1700.4", "1700.5", "0.5"), "JPY"
    ) == [Decimal("1700"), Decimal("1701"), Decimal("1")]


def test_rounding_each_allocation_can_push_them_over_the_line() -> None:
    with pytest.raises(UnprocessableError) as exc:
        allocation_amounts(4, Decimal("1000"), allocations("500.5", "499.5"), "JPY")
    assert code_of(exc) == "allocation_exceeds_line"
    assert exc.value.details == {
        "code": "allocation_exceeds_line",
        "line": 4,
        "allocated": "1001",
        "line_amount": "1000",
    }


def test_tax_is_never_allocated() -> None:
    """A port line of 280.00 + 50.40 tax: allocations cap at 280.00."""
    assert allocation_amounts(2, Decimal("280.00"), allocations("280.00"), "USD") == [
        Decimal("280.00")
    ]
    with pytest.raises(UnprocessableError) as exc:
        allocation_amounts(2, Decimal("280.00"), allocations("280.01"), "USD")
    assert code_of(exc) == "allocation_exceeds_line"


def test_an_allocation_that_rounds_to_zero_is_refused() -> None:
    with pytest.raises(UnprocessableError) as exc:
        allocation_amounts(1, Decimal("100"), allocations("0.4"), "JPY")
    assert code_of(exc) == "allocation_zero"


def test_one_allocation_per_shipment_or_order_on_a_line() -> None:
    same = AllocationIn.model_validate({"shipment_id": OTHER, "amount": "1"})
    with pytest.raises(UnprocessableError) as exc:
        allocation_amounts(1, Decimal("10"), [same, same], "USD")
    assert code_of(exc) == "allocation_duplicate"
    # A shipment and a sales order with the same id are different subjects.
    order = AllocationIn.model_validate({"sales_order_id": OTHER, "amount": "1"})
    assert allocation_amounts(1, Decimal("10"), [same, order], "USD") == [
        Decimal("1.00"),
        Decimal("1.00"),
    ]


# ---------------------------------------------------------------- schemas


def test_an_allocation_names_one_shipment_or_one_order() -> None:
    assert (
        AllocationIn.model_validate({"shipment_id": ID, "amount": "1"}).subject_type
        is BillAllocationSubject.SHIPMENT
    )
    assert (
        AllocationIn.model_validate({"sales_order_id": ID, "amount": "1"}).subject_type
        is BillAllocationSubject.SALES_ORDER
    )
    for bad in (
        {"amount": "1"},
        {"shipment_id": ID, "sales_order_id": ID, "amount": "1"},
        {"shipment_id": ID, "amount": "0"},
        {"shipment_id": ID, "amount": 1.5},
        {"shipment_id": ID, "amount": "1.00001"},
    ):
        with pytest.raises(ValidationError):
            AllocationIn.model_validate(bad)
    with pytest.raises(ValidationError):
        AllocationsPut.model_validate({"allocations": [{"shipment_id": ID, "amount": "1"}] * 101})


@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"amount": "10", "quantity": "1", "unit": "C62", "unit_price": "10"},
        {"amount": "10", "unit_price": "10"},
        {"quantity": "1", "unit_price": "10"},
        {"amount": "0"},
        {"amount": "10", "tax_amount": "-1"},
    ],
)
def test_a_service_line_has_an_amount_or_a_priced_quantity(fields: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        line(**fields)


def test_the_create_body_is_goods_by_default_and_service_by_kind() -> None:
    goods = BODY.validate_python(goods_body())
    assert isinstance(goods, VendorBillCreate)
    assert goods.kind == "goods"
    assert isinstance(BODY.validate_python(goods_body(kind="goods")), VendorBillCreate)
    service = BODY.validate_python(service_body())
    assert isinstance(service, ServiceBillCreate)
    assert service.lines[0].tax_amount == Decimal(0)
    assert service.lines[0].allocations == []
    with pytest.raises(ValidationError):
        BODY.validate_python(service_body(kind="other"))
    with pytest.raises(ValidationError):
        BODY.validate_python(service_body(currency=None))


@pytest.mark.parametrize(
    ("body", "fields"),
    [
        (service_body(purchase_order_id=ID), ["purchase_order_id"]),
        (service_body(match_type="two_way"), ["match_type"]),
        (service_body(freight_amount="1", tax_amount="2"), ["freight_amount", "tax_amount"]),
        (
            service_body(
                lines=[
                    {
                        "cost_category": "port",
                        "description": "THC",
                        "amount": "1",
                        "purchase_order_line_id": ID,
                    }
                ]
            ),
            ["purchase_order_line_id"],
        ),
        (
            goods_body(
                lines=[
                    {
                        "purchase_order_line_id": ID,
                        "quantity": "1",
                        "unit_price": "2",
                        "cost_category": "freight",
                    }
                ]
            ),
            ["cost_category"],
        ),
        (
            goods_body(
                lines=[
                    {
                        "purchase_order_line_id": ID,
                        "quantity": "1",
                        "unit_price": "2",
                        "allocations": [],
                    }
                ]
            ),
            ["allocations"],
        ),
    ],
)
def test_fields_of_the_other_kind_are_service_bill_fields(
    body: dict[str, Any], fields: list[str]
) -> None:
    with pytest.raises(UnprocessableError) as exc:
        BODY.validate_python(body)
    assert code_of(exc) == "service_bill_fields"
    assert exc.value.details["fields"] == fields


def test_a_goods_edit_with_service_line_fields_is_refused() -> None:
    with pytest.raises(UnprocessableError) as exc:
        VendorBillUpdate.model_validate(
            {
                "lines": [
                    {
                        "purchase_order_line_id": ID,
                        "quantity": "1",
                        "unit_price": "2",
                        "cost_category": "port",
                    }
                ]
            }
        )
    assert code_of(exc) == "service_bill_fields"
    # A PATCH doesn't say which kind of bill it edits: the message names neither kind.
    assert exc.value.details == {"code": "service_bill_fields", "fields": ["cost_category"]}
    assert "goods bill doesn't take" not in str(exc.value)


def test_none_is_not_a_goods_match_type() -> None:
    assert set(get_args(GoodsMatchType)) == {MatchType.TWO_WAY, MatchType.THREE_WAY}
    with pytest.raises(ValidationError):
        VendorBillCreate.model_validate(goods_body(match_type="none"))
    with pytest.raises(ValidationError):
        VendorBillUpdate.model_validate({"match_type": "none"})
    settings = {
        "quantity_tolerance_pct": "0",
        "price_tolerance_pct": "0",
        "amount_tolerance_pct": "0",
        "over_receipt_pct": "0",
        "expiry_alert_days": 30,
    }
    with pytest.raises(ValidationError):
        PurchasingSettingsUpdate.model_validate({**settings, "default_match_type": "none"})
    ok = PurchasingSettingsUpdate.model_validate({**settings, "default_match_type": "two_way"})
    assert ok.default_match_type is MatchType.TWO_WAY
    assert VendorBillCreate.model_validate(goods_body(match_type="three_way")).match_type is (
        MatchType.THREE_WAY
    )
