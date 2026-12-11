"""Request schemas of products and pricing (ADRs 0082-0083): exact decimals, codes, required
pairs and the rules a grid row must keep."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from app.schemas.price_list import (
    BulkUpdate,
    PriceListClone,
    PriceListCreate,
    PriceListLineWrite,
    PriceListUpdate,
)
from app.schemas.product import ProductCreate, ProductDuplicate, ProductUpdate
from app.schemas.product_catalog import (
    ClassificationWrite,
    PackingCreate,
    PackingUpdate,
    UnitConversionWrite,
)

PID = uuid.uuid4()


def test_product_cas_and_new_fields() -> None:
    p = ProductCreate(sku="A-1", name="x", unit="kgm", cas_number="7732 18 5", grade=" Tech ")
    assert (p.unit, p.cas_number, p.grade) == ("KGM", "7732-18-5", "Tech")
    assert ProductUpdate(cas_number=None).cas_number is None
    with pytest.raises(ValidationError, match="check digit"):
        ProductCreate(sku="A-1", name="x", unit="KGM", cas_number="7732-18-4")
    with pytest.raises(ValidationError):
        ProductDuplicate(sku="has space")


@pytest.mark.parametrize(
    "body",
    [
        {"export_code": "2914.11.00"},
        {"import_code": "2914 11 00 00"},
        {"export_code": "29141100", "import_code": "2914110000", "notes": "x"},
    ],
)
def test_classification_accepts(body: dict[str, Any]) -> None:
    ClassificationWrite.model_validate(body)


@pytest.mark.parametrize(
    "body",
    [{}, {"notes": "x"}, {"export_code": "29a1"}, {"export_code": "291"}, {"extra": 1}],
)
def test_classification_refuses(body: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ClassificationWrite.model_validate(body)


def test_unit_factor_is_exact_and_positive() -> None:
    assert UnitConversionWrite(unit="xbg", factor=Decimal("25")).unit == "XBG"
    for bad in (0, -1, 1.5):
        with pytest.raises(ValidationError):
            UnitConversionWrite.model_validate({"unit": "XBG", "factor": bad})


def test_packing_codes_and_required_fields() -> None:
    p = PackingCreate.model_validate(
        {"name": "Drum", "package_type": "dr", "quantity_per_package": "160",
         "container_fill": [{"container_type": "22g1", "packages": 80}]}
    )  # fmt: skip
    assert (p.package_type, p.container_fill[0].container_type if p.container_fill else None) == (
        "DR",
        "22G1",
    )
    for bad in (
        {"name": "Drum", "package_type": "STEELDRUMS", "quantity_per_package": "160"},
        {"name": "Drum", "package_type": "DR", "quantity_per_package": "0"},
        {"name": "Drum", "package_type": "DR", "quantity_per_package": 1.5},
        {"name": "", "package_type": "DR", "quantity_per_package": "1"},
    ):
        with pytest.raises(ValidationError):
            PackingCreate.model_validate(bad)
    with pytest.raises(ValidationError, match="can't be empty"):
        PackingUpdate(name=None)


def test_price_list_header_rules() -> None:
    created = PriceListCreate(name="x", currency="usd", countries=["de"])
    assert (created.currency, created.countries) == ("USD", ["DE"])
    for bad in (
        {"name": "x", "currency": "XAU"},
        {"name": "x", "currency": "USD", "valid_from": "2026-02-01", "valid_to": "2026-01-01"},
        {"name": "x", "currency": "USD", "status": "active"},
    ):
        with pytest.raises(ValidationError):
            PriceListCreate.model_validate(bad)
    with pytest.raises(ValidationError, match="can't be empty"):
        PriceListUpdate(status=None)


def test_grid_line_rules() -> None:
    PriceListLineWrite.model_validate(
        {"product_id": str(PID), "unit_price": "1.25", "moq": "100",
         "breaks": [{"min_quantity": "500", "unit_price": "1.2"}]}
    )  # fmt: skip
    for bad in (
        {"product_id": str(PID), "unit_price": 1.25},
        {"product_id": str(PID), "unit_price": "1.25001"},
        {"product_id": str(PID), "unit_price": "-1"},
        {"product_id": str(PID), "unit_price": "1", "moq": "100",
         "breaks": [{"min_quantity": "100", "unit_price": "1"}]},
        {"product_id": str(PID), "unit_price": "1",
         "breaks": [{"min_quantity": "5", "unit_price": "1"}, {"min_quantity": "5", "unit_price": "2"}]},
    ):  # fmt: skip
        with pytest.raises(ValidationError):
            PriceListLineWrite.model_validate(bad)


def test_bulk_update_and_clone_rules() -> None:
    assert BulkUpdate(method="percent", value=Decimal("-99.99")).include_breaks is True  # type: ignore[arg-type]
    for bad in ({"method": "percent", "value": "-100"}, {"method": "amount", "value": "0"}):
        with pytest.raises(ValidationError):
            BulkUpdate.model_validate(bad)
    PriceListClone.model_validate({"name": "x", "currency": "EUR", "exchange_rate": "0.9234567891"})
    with pytest.raises(ValidationError):
        PriceListClone.model_validate({"name": "x", "exchange_rate": "0"})
