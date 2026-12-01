"""Tracking and freight request schemas: normalisation and validation."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.tracking_constants import TrackingRefType
from app.schemas.freight import FreightCompareRequest, FreightQuoteCreate, FreightQuoteRequest
from app.schemas.tracking import ExceptionPlanRequest, TrackingSubscribe, money_out


def test_container_numbers_are_normalised_and_check_digit_validated() -> None:
    sub = TrackingSubscribe(ref_type=TrackingRefType.CONTAINER, ref_value=" csqu 305438-3 ")
    assert sub.ref_value == "CSQU3054383"
    with pytest.raises(ValidationError):
        TrackingSubscribe(ref_type=TrackingRefType.CONTAINER, ref_value="CSQU3054384")


@pytest.mark.parametrize(
    ("ref_type", "value", "expected"),
    [("booking", "syn bk-1", "SYNBK-1"), ("bill_of_lading", "synbl/0001", "SYNBL/0001")],
)
def test_booking_and_bl_numbers(ref_type: str, value: str, expected: str) -> None:
    assert (
        TrackingSubscribe.model_validate({"ref_type": ref_type, "ref_value": value}).ref_value
        == expected
    )


@pytest.mark.parametrize(
    "body",
    [
        {"ref_type": "booking", "ref_value": "AB"},
        {"ref_type": "booking", "ref_value": "B1<script>"},
        {"ref_type": "booking", "ref_value": "B123", "carrier_scac": "TOOLONG"},
        {"ref_type": "booking", "ref_value": "B123", "provider": "vizion"},
        {"ref_type": "parcel", "ref_value": "B123"},
        {"ref_type": "booking", "ref_value": "B123", "email": "x@example.test"},
    ],
)
def test_invalid_subscriptions(body: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        TrackingSubscribe.model_validate(body)


def test_exception_plan_request() -> None:
    assert ExceptionPlanRequest.model_validate({"kind": "rolled_container"}).note is None
    with pytest.raises(ValidationError):
        ExceptionPlanRequest.model_validate({"kind": "flood"})


QUOTE: dict[str, Any] = {
    "provider_party_id": str(uuid.uuid4()),
    "origin": "innsa",
    "destination": "DEHAM",
    "equipment": "40hc",
    "charges": [{"code": "OCEAN", "side": "freight", "unit_amount": "1800", "currency": "usd"}],
}


def test_quote_create_normalises_codes() -> None:
    q = FreightQuoteCreate.model_validate(QUOTE)
    assert (q.origin, q.equipment, q.container_count) == ("INNSA", "45G1", 1)
    assert q.charges[0].currency == "USD"
    assert q.charges[0].unit_amount == Decimal("1800")
    assert q.charges[0].basis.value == "per_container"


@pytest.mark.parametrize(
    "change",
    [
        {"origin": "ZZ1"},
        {"equipment": "foo"},
        {"container_count": 0},
        {"charges": []},
        {"charges": [{"code": "OCEAN", "side": "freight", "unit_amount": 1.5, "currency": "USD"}]},
        {"charges": [{"code": "OCEAN", "side": "freight", "unit_amount": "-1", "currency": "USD"}]},
        {"charges": [{"code": "OCEAN", "side": "freight", "unit_amount": "1", "currency": "XAU"}]},
        {"charges": [{"code": "FUEL", "side": "freight", "unit_amount": "1", "currency": "USD"}]},
        {"per_diem": {"amount": "50", "currency": "XXX"}},
        {"free_days_destination": 400},
    ],
)
def test_invalid_quotes(change: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        FreightQuoteCreate.model_validate({**QUOTE, **change})


def test_request_and_compare_bodies() -> None:
    req = FreightQuoteRequest.model_validate(
        {"lane": {"origin": "INNSA", "destination": "DEHAM"}, "equipment": "20GP"}
    )
    assert req.equipment == "22G1"
    with pytest.raises(ValidationError):
        FreightQuoteRequest.model_validate(
            {
                "lane": {"origin": "INNSA", "destination": "DEHAM"},
                "equipment": "20GP",
                "provider_party_ids": [str(uuid.uuid4()) for _ in range(11)],
            }
        )
    cmp = FreightCompareRequest.model_validate(
        {
            "lane": {"origin": "INNSA", "destination": "DEHAM"},
            "equipment": "40HC",
            "assumed_per_diem": {"amount": "75", "currency": "usd"},
        }
    )
    assert cmp.assumed_per_diem is not None
    assert cmp.assumed_per_diem.currency == "USD"


def test_money_out() -> None:
    assert money_out(None, "USD") is None
    assert money_out(Decimal("1"), None) is None
    assert money_out(Decimal("1.5"), "USD").model_dump(mode="json") == {  # type: ignore[union-attr]
        "amount": "1.5000",
        "currency": "USD",
    }
