"""Hermetic checks of the buying request schemas (ADRs 0139-0141) and the shared helpers: places,
dates, targets, movements, bill edits, expiry alert offsets, error shapes and display numbers."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.buying_constants import LotStatus
from app.models.buying import Lot
from app.schemas.buying import (
    GoodsReceiptCreate,
    GoodsReceiptUpdate,
    LotAllocationCreate,
    LotCreate,
    LotUpdate,
    PurchasingSettingsUpdate,
    VendorBillCreate,
    VendorBillUpdate,
)
from app.schemas.orders import PurchaseOrderCreate
from app.services.buying.quantities import QuantityError
from app.services.buying.support import (
    expiry_offsets,
    fmt,
    lot_available,
    quantity_error,
)
from app.services.vendor_bill_service import bill_key

ID = str(uuid.UUID(int=7))
LINE = {"purchase_order_line_id": ID, "received_qty": "10", "accepted_qty": "10"}


def receipt(**kw: Any) -> dict[str, Any]:
    return {"purchase_order_id": ID, "location_id": ID, "lines": [LINE], **kw}


# ---------------------------------------------------------------- receipts and lots


def test_a_receipt_goes_to_a_location_by_default() -> None:
    made = GoodsReceiptCreate.model_validate(receipt())
    assert made.destination.value == "warehouse"


@pytest.mark.parametrize(
    "body",
    [
        receipt(location_id=None),
        receipt(container_id=ID),
        receipt(destination="container", location_id=None),
        receipt(destination="container", container_id=ID),
        receipt(lines=[]),
        receipt(lines=[{**LINE, "received_qty": 10.0}]),
        receipt(lines=[{**LINE, "received_qty": "0"}]),
        receipt(lines=[{**LINE, "accepted_qty": "-1"}]),
        receipt(lines=[{**LINE, "received_qty": "1.00001"}]),
        receipt(extra="x"),
    ],
)
def test_receipt_shapes_that_are_refused(body: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        GoodsReceiptCreate.model_validate(body)


def test_goods_into_a_container() -> None:
    made = GoodsReceiptCreate.model_validate(
        receipt(destination="container", location_id=None, container_id=ID)
    )
    assert made.container_id == uuid.UUID(ID)


def test_receipt_lot_dates_in_order() -> None:
    lot = {"manufactured_on": "2026-12-02", "expires_on": "2026-12-01"}
    with pytest.raises(ValidationError, match="manufacture date"):
        GoodsReceiptCreate.model_validate(receipt(lines=[{**LINE, "lot": lot}]))


def test_a_receipt_edit_must_change_something() -> None:
    with pytest.raises(ValidationError):
        GoodsReceiptUpdate.model_validate({})
    assert GoodsReceiptUpdate.model_validate({"notes": None}).model_fields_set == {"notes"}


def test_opening_stock_cost_needs_its_currency() -> None:
    base = {"product_id": ID, "quantity": "5", "location_id": ID, "reason": "Opening"}
    with pytest.raises(ValidationError, match="currency"):
        LotCreate.model_validate({**base, "unit_cost": "1.5"})
    made = LotCreate.model_validate({**base, "unit_cost": "1.5", "cost_currency": "usd"})
    assert made.cost_currency == "USD"
    with pytest.raises(ValidationError):
        LotCreate.model_validate({**base, "unit_cost": "1.5", "cost_currency": "XAU"})


@pytest.mark.parametrize("body", [{}, {"status": "reversed"}, {"status": None}, {"surprise": 1}])
def test_lot_edits_that_are_refused(body: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        LotUpdate.model_validate(body)


@pytest.mark.parametrize(
    "body",
    [
        {"quantity": "1"},
        {"quantity": "1", "sales_order_line_id": ID, "shipment_line_id": ID},
        {"quantity": "0", "sales_order_line_id": ID},
    ],
)
def test_an_allocation_has_one_target_and_a_quantity(body: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        LotAllocationCreate.model_validate(body)


# ---------------------------------------------------------------- bills and settings


BILL = {
    "purchase_order_id": ID,
    "supplier_bill_number": "INV-1",
    "bill_date": "2026-12-01",
    "lines": [{"purchase_order_line_id": ID, "quantity": "1", "unit_price": "1"}],
}


def test_bill_due_date_after_its_date() -> None:
    with pytest.raises(ValidationError, match="due date"):
        VendorBillCreate.model_validate({**BILL, "due_date": "2026-11-30"})


@pytest.mark.parametrize(
    "body", [{}, {"bill_date": None}, {"lines": None}, {"match_type": None}, {"lines": []}]
)
def test_bill_edits_that_are_refused(body: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        VendorBillUpdate.model_validate(body)


@pytest.mark.parametrize(
    ("number", "key"),
    [("NB/2026/0042", "NB/2026/0042"), ("nb/2026/ 0042", "NB/2026/0042"), (" a b\tc ", "ABC")],
)
def test_bill_numbers_compare_without_case_or_spaces(number: str, key: str) -> None:
    assert bill_key(number) == key


@pytest.mark.parametrize(
    "change",
    [{"price_tolerance_pct": "100.0001"}, {"over_receipt_pct": "-1"}, {"expiry_alert_days": 366}],
)
def test_settings_ranges(change: dict[str, Any]) -> None:
    body = {
        "quantity_tolerance_pct": "0",
        "price_tolerance_pct": "0",
        "amount_tolerance_pct": "0",
        "over_receipt_pct": "0",
        "default_match_type": "three_way",
        "expiry_alert_days": 30,
    }
    PurchasingSettingsUpdate.model_validate(body)
    with pytest.raises(ValidationError):
        PurchasingSettingsUpdate.model_validate({**body, **change})


# ---------------------------------------------------------------- import purchase orders


def test_import_po_fields() -> None:
    body = {
        "supplier_id": ID,
        "trade_direction": "import",
        "currency": "USD",
        "origin_country": "cn",
        "port_of_loading": "cnngb",
        "transport_mode": "sea",
        "lines": [
            {"product_id": ID, "description": "x", "quantity": "1", "unit": "KGM"},
        ],
    }
    made = PurchaseOrderCreate.model_validate(body)
    assert (made.origin_country, made.port_of_loading) == ("CN", "CNNGB")
    with pytest.raises(ValidationError):
        PurchaseOrderCreate.model_validate({**body, "expected_duty_amount": "10"})
    with pytest.raises(ValidationError):
        PurchaseOrderCreate.model_validate({**body, "port_of_loading": "NINGBO"})
    with pytest.raises(ValidationError):
        PurchaseOrderCreate.model_validate({**body, "transport_mode": "pipeline"})


# ---------------------------------------------------------------- helpers


TODAY = date(2026, 12, 2)


@pytest.mark.parametrize(
    ("expires", "alert", "expected"),
    [
        # Both ahead.
        (date(2027, 3, 1), 30, [(30, date(2027, 1, 30)), (0, date(2027, 3, 1))]),
        # The alert day passed: one alert now, then the expiry day.
        (date(2026, 12, 12), 30, [(30, date(2026, 11, 12)), (0, date(2026, 12, 12))]),
        # Expired already: only the most recent alert.
        (date(2026, 11, 1), 30, [(0, date(2026, 11, 1))]),
        # Expires today.
        (TODAY, 30, [(0, TODAY)]),
        # Alert on the day only.
        (date(2027, 1, 1), 0, [(0, date(2027, 1, 1))]),
    ],
)
def test_expiry_offsets(expires: date, alert: int, expected: list[tuple[int, date]]) -> None:
    assert expiry_offsets(expires, TODAY, alert) == expected


@pytest.mark.parametrize(
    ("value", "text"),
    [("1000.0000", "1000"), ("0.5000", "0.5"), ("0", "0"), ("-0.0000", "0"), ("1E+3", "1000")],
)
def test_fmt(value: str, text: str) -> None:
    assert fmt(Decimal(value)) == text


def _lot(status: str, on_hand: str, allocated: str, expires: date | None) -> Lot:
    return Lot(
        status=status,
        on_hand_qty=Decimal(on_hand),
        allocated_qty=Decimal(allocated),
        expires_on=expires,
    )


@pytest.mark.parametrize(
    ("lot", "free"),
    [
        (_lot(LotStatus.AVAILABLE.value, "100", "30", None), "70"),
        (_lot(LotStatus.AVAILABLE.value, "100", "30", TODAY), "70"),
        (_lot(LotStatus.AVAILABLE.value, "100", "30", date(2026, 12, 1)), "0"),
        (_lot(LotStatus.ON_HOLD.value, "100", "0", None), "0"),
        (_lot(LotStatus.REVERSED.value, "0", "0", None), "0"),
    ],
)
def test_lot_available(lot: Lot, free: str) -> None:
    assert lot_available(lot, TODAY) == Decimal(free)


def test_quantity_errors_are_422_with_their_code_and_units() -> None:
    err = quantity_error(QuantityError("unit_not_convertible", from_unit="C62", to_unit="KGM"))
    assert err.http_status == 422
    assert err.details == {"code": "unit_not_convertible", "from_unit": "C62", "to_unit": "KGM"}
    assert "C62" in err.message
    inexact = quantity_error(
        QuantityError("quantity_not_exact", quantity="1", from_unit="KGM", to_unit="XDR")
    )
    assert inexact.details is not None
    assert inexact.details["code"] == "quantity_not_exact"
    assert "XDR" in inexact.message
