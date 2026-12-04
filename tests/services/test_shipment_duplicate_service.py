"""Hermetic checks of what a duplicate copies (BM-92): the field selection and the request."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.shipment_constants import IncotermCode, PaymentMethod, TransportMode
from app.schemas.shipment import ShipmentCreate, ShipmentLineCreate
from app.schemas.shipment_duplicate import ShipmentDuplicateRequest
from app.services.shipment_duplicate_service import (
    LINE_FIELDS,
    PARTY_FIELDS,
    PARTY_TEXT_FIELDS,
    ROUTE_FIELDS,
    create_values,
    line_values,
)


def source() -> Any:
    ids = {name: uuid.uuid4() for name in ("customer_id", *PARTY_FIELDS[:5])}
    return SimpleNamespace(
        trade_direction="export",
        trade_flow="direct",
        mode="sea",
        destination_country="DE",
        origin_country="IN",
        place_of_receipt="Nhava Sheva CFS",
        pol="INNSA",
        pod="DEHAM",
        place_of_delivery="Hamburg",
        incoterm="CIF",
        incoterm_place="Hamburg",
        freight_terms=None,
        insurance_responsibility=None,
        payment_method="lc_sight",
        payment_terms_days=30,
        packing_material=None,
        is_fcl=True,
        consignee_text="Synthetic Consignee",
        notify_text=None,
        sales_order_id=uuid.uuid4(),
        lc_id=uuid.uuid4(),
        notes="internal",
        owner_user_id=uuid.uuid4(),
        **ids,
    )


def test_defaults_copy_parties_and_route_but_not_links() -> None:
    values = create_values(source(), ShipmentDuplicateRequest())
    assert set(PARTY_FIELDS) <= set(values)
    assert set(ROUTE_FIELDS) <= set(values)
    for never in ("sales_order_id", "lc_id", "notes", "owner_user_id", "eta"):
        assert never not in values
    ShipmentCreate(**values)  # the copy is a valid create request


def test_without_parties_only_the_customer_stays() -> None:
    values = create_values(source(), ShipmentDuplicateRequest(copy_parties=False))
    assert not set(PARTY_FIELDS) & set(values)
    assert "customer_id" in values


def test_without_route_only_required_terms_stay() -> None:
    values = create_values(source(), ShipmentDuplicateRequest(copy_route=False))
    assert not set(ROUTE_FIELDS) & set(values)
    assert {"destination_country", "incoterm", "payment_method"} <= set(values)
    assert "mode" not in values
    create = ShipmentCreate(**values)
    assert create.incoterm is IncotermCode.CIF
    assert create.mode is TransportMode.SEA
    assert create.payment_method is PaymentMethod.LC_SIGHT
    assert create.pol is None


def test_flag_combinations_split_parties_and_route() -> None:
    parties = {*PARTY_FIELDS, *PARTY_TEXT_FIELDS}
    for copy_parties in (True, False):
        for copy_route in (True, False):
            values = create_values(
                source(),
                ShipmentDuplicateRequest(copy_parties=copy_parties, copy_route=copy_route),
            )
            assert (parties <= set(values)) is copy_parties
            assert not (parties & set(values)) or copy_parties
            assert (set(ROUTE_FIELDS) <= set(values)) is copy_route
            assert not (set(ROUTE_FIELDS) & set(values)) or copy_route
            assert ("insurance_responsibility" in values) is copy_parties
            assert ("mode" in values) is copy_route


def test_etd_date_becomes_midnight_utc() -> None:
    values = create_values(source(), ShipmentDuplicateRequest(etd=date(2027, 1, 15)))
    assert values["etd"] == datetime(2027, 1, 15, tzinfo=UTC)


def test_line_values_never_carry_the_order_line_link() -> None:
    line = SimpleNamespace(
        **{name: None for name in LINE_FIELDS},
        sales_order_line_id=uuid.uuid4(),
    )
    line.description = "Synthetic resin"
    line.quantity = Decimal("20000.0000")
    line.quantity_unit = "KGM"
    values = line_values(line)  # type: ignore[arg-type]
    assert "sales_order_line_id" not in values
    cargo = ShipmentLineCreate(**values)
    assert cargo.sales_order_line_id is None
    assert cargo.quantity == Decimal("20000")


def test_request_defaults_and_unknown_fields() -> None:
    request = ShipmentDuplicateRequest()
    assert (request.copy_parties, request.copy_route, request.copy_lines) == (True, True, False)
    assert request.etd is None
    with pytest.raises(ValidationError):
        ShipmentDuplicateRequest(copy_all=True)  # type: ignore[call-arg]
