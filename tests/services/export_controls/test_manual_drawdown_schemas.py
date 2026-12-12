"""Drawdowns by hand (#510): the request bodies refuse floats, unknown fields and empty reasons."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from app.schemas.export_controls import DrawdownCreate, DrawdownRead, DrawdownReverse

SHIPMENT = str(uuid.uuid4())


def create(**kw: Any) -> DrawdownCreate:
    return DrawdownCreate.model_validate({"shipment_id": SHIPMENT, "note": "Short shipped", **kw})


def test_drawdown_create_takes_exact_amounts() -> None:
    d = create(value="15000.00", quantity=5)
    assert (d.value, d.quantity, d.shipment_line_id) == (Decimal("15000.00"), Decimal(5), None)
    assert d.note == "Short shipped"


@pytest.mark.parametrize(
    "body",
    [
        {"value": 15000.5},  # a JSON float
        {"quantity": 2.5},
        {"value": "0"},  # positive only
        {"quantity": "-1"},
        {"value": "1.12345"},  # 4 decimals at most
        {"value": "100", "currency": "USD"},  # the licence's currency, never sent
        {"value": "100", "source": "clearance"},
        {"value": "100", "note": ""},
        {"value": "100", "note": "x" * 501},
    ],
)
def test_drawdown_create_refuses_floats_and_unknown_fields(body: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        create(**body)


def test_drawdown_create_needs_a_shipment_and_a_note() -> None:
    with pytest.raises(ValidationError):
        DrawdownCreate.model_validate({"note": "x", "value": "1"})
    with pytest.raises(ValidationError):
        DrawdownCreate.model_validate({"shipment_id": SHIPMENT, "value": "1"})


def test_drawdown_reverse_needs_a_reason() -> None:
    assert DrawdownReverse(reason="  Shut out  ").reason == "Shut out"
    for body in ({}, {"reason": ""}, {"reason": "   "}, {"reason": "x" * 501}):
        with pytest.raises(ValidationError):
            DrawdownReverse.model_validate(body)
    with pytest.raises(ValidationError):
        DrawdownReverse.model_validate({"reason": "Shut out", "by": "me"})


def test_drawdown_read_ends_with_the_by_hand_fields() -> None:
    assert list(DrawdownRead.model_fields)[-4:] == [
        "source",
        "reversed_by",
        "reversal_reason",
        "note",
    ]
