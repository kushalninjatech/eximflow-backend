"""Shipment and view request schemas: normalisation and validation (no database)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.shipment_constants import BookingStatus, MilestoneCode
from app.schemas.shipment import (
    BookingConfirm,
    BookingCreate,
    BookingUpdate,
    ContainerContentCreate,
    ContainerCreate,
    ContainerUpdate,
    MilestoneRead,
    MilestoneRecord,
    ShipmentCreate,
    ShipmentFilters,
    ShipmentLineCreate,
    ShipmentLineUpdate,
    ShipmentUpdate,
    TaskCreate,
    TaskUpdate,
    TrackChangeRead,
    TransitionRequest,
    check_incoterm,
    tracks_of,
)
from app.schemas.view import SavedViewCreate, SavedViewUpdate, ViewPreferenceWrite

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
CID = str(uuid.UUID("01936f1e-0000-7000-8000-000000000001"))


def shipment(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "customer_id": CID,
        "destination_country": "de",
        "incoterm": "CIF",
        "incoterm_place": "Hamburg",
        "payment_method": "cad",
    }
    body.update(overrides)
    return body


# ---------------------------------------------------------------- shipment


def test_shipment_create_defaults_and_normalisation() -> None:
    s = ShipmentCreate.model_validate(shipment(pol="in-nsa", pod=" deham "))
    assert s.destination_country == "DE"
    assert (s.pol, s.pod) == ("INNSA", "DEHAM")
    assert s.trade_direction.value == "export"
    assert s.mode.value == "sea"
    assert s.is_fcl is True


@pytest.mark.parametrize(
    "overrides",
    [
        {"pol": "XXABC"},  # not a country
        {"pol": "INNS1"},  # 0/1 aren't allowed in the location part
        {"pod": "DEHAMB"},
        {"incoterm": "DAF"},  # not Incoterms 2020
        {"incoterm": "FOB", "mode": "air"},  # sea-only rule by air
        {"incoterm": "CIF", "mode": "road"},
        {"etd": NOW.isoformat(), "eta": (NOW - timedelta(days=1)).isoformat()},
        {"etd": "2026-12-01T09:00:00"},  # naive
        {"unknown": 1},
    ],
)
def test_shipment_create_rejects(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ShipmentCreate.model_validate(shipment(**overrides))


def test_sea_only_rule_message_names_the_alternative() -> None:
    with pytest.raises(ValidationError, match="use FCA for air"):
        ShipmentCreate.model_validate(shipment(incoterm="FOB", mode="air"))
    assert check_incoterm("FCA", None, "air") is None
    assert check_incoterm("FOB", "Nhava Sheva", "sea") is None
    assert check_incoterm("CFR", None, "multimodal") is not None


def test_shipment_update_keeps_required_fields() -> None:
    assert ShipmentUpdate.model_validate({"notes": None}).notes is None
    for field in ("customer_id", "destination_country", "incoterm", "payment_method", "mode"):
        with pytest.raises(ValidationError, match="can't be empty"):
            ShipmentUpdate.model_validate({field: None})
    for field, value in (("stage", "closed"), ("ops_state", "sailed"), ("phase", "closed")):
        with pytest.raises(ValidationError):
            ShipmentUpdate.model_validate({field: value})


# ---------------------------------------------------------------- status tracks (ADR 0071)


@pytest.mark.parametrize(
    ("track", "to"),
    [
        ("ops", "sailed"),
        ("documents", "released"),
        ("money", "realised"),
        ("regulatory", "not_applicable"),
        ("shipment", "on_hold"),
    ],
)
def test_transition_request_accepts_each_tracks_states(track: str, to: str) -> None:
    body = TransitionRequest.model_validate({"track": track, "to": to, "reason": " r "})
    assert (body.track.value, body.to, body.reason) == (track, to, "r")


@pytest.mark.parametrize(
    "body",
    [
        {"to": "at_sea"},  # the old single-stage body
        {"track": "ops", "to": "at_sea"},
        {"track": "money", "to": "sailed"},
        {"track": "stage", "to": "docs"},
        {"track": "shipment", "to": "sailed"},
        {"track": "ops", "to": "sailed", "reason": ""},
        {"track": "ops", "to": "sailed", "extra": 1},
    ],
)
def test_transition_request_rejects_unknown_moves(body: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        TransitionRequest.model_validate(body)


def _row(**kw: object) -> SimpleNamespace:
    now = datetime(2026, 12, 1, tzinfo=UTC)
    values: dict[str, object] = {
        "status": "open",
        "status_since": now,
        "ops_state": "sailed",
        "ops_since": now,
        "documents_state": "released",
        "documents_since": now,
        "money_state": "paid",
        "money_since": now,
        "regulatory_state": "post_shipment",
        "regulatory_since": now,
        "trade_direction": "export",
        "realisation_required": True,
    }
    return SimpleNamespace(**{**values, **kw})


def test_tracks_of_a_row() -> None:
    out = tracks_of(_row())
    assert out["stage"].value == "at_sea"
    t = out["tracks"]
    assert t["ops"] == {
        "state": "sailed",
        "label": "Sailed",
        "since": datetime(2026, 12, 1, tzinfo=UTC),
        "complete": False,
    }
    assert t["documents"]["complete"] is True
    # The pack realises proceeds: paid isn't the end of the money track.
    assert t["money"]["complete"] is False
    assert tracks_of(_row(realisation_required=False))["tracks"]["money"]["complete"] is True
    assert t["regulatory"]["label"] == "Post-shipment pending"


def test_track_change_read_adds_labels() -> None:
    row = SimpleNamespace(
        id=uuid.uuid4(),
        track="regulatory",
        from_state="cleared",
        to_state="post_shipment",
        source="derived",
        reason=None,
        evidence=["milestone:CUSTOMS_CLEARED"],
        proposal="milestone_recorded",
        actor_type="human",
        actor_id=None,
        at=datetime(2026, 12, 1, tzinfo=UTC),
    )
    read = TrackChangeRead.model_validate(row)
    assert (read.from_label, read.to_label) == ("Cleared", "Post-shipment pending")


def test_filters_strip_q() -> None:
    assert ShipmentFilters(q="  ").q is None
    assert ShipmentFilters(q=" EXP ").q == "EXP"
    assert ShipmentFilters().q is None


# ---------------------------------------------------------------- lines


def line(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"description": "Cumin", "quantity": "10", "quantity_unit": "kgm"}
    body.update(overrides)
    return body


def test_line_create_normalises() -> None:
    x = ShipmentLineCreate.model_validate(
        line(hs_code="0909.31", package_type="bg", value_amount="10.5", value_currency="usd")
    )
    assert x.hs_code == "090931"
    assert x.quantity == Decimal("10")
    assert (x.quantity_unit, x.package_type, x.value_currency) == ("KGM", "BG", "USD")


@pytest.mark.parametrize(
    "overrides",
    [
        {"quantity": 10.0},
        {"quantity": "0"},
        {"quantity": "-1"},
        {"net_weight": "1"},
        {"net_weight": "5", "gross_weight": "4", "weight_unit": "KGM"},
        {"volume": "1"},
        {"value_amount": "1"},
        {"value_currency": "USD"},
        {"hs_code": "12"},
        {"package_type": "BAGS-OF-50"},
    ],
)
def test_line_create_rejects(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ShipmentLineCreate.model_validate(line(**overrides))


def test_line_update_rules() -> None:
    assert ShipmentLineUpdate.model_validate({"net_weight": "5"}).net_weight == Decimal(5)
    with pytest.raises(ValidationError):
        ShipmentLineUpdate.model_validate({"description": None})
    with pytest.raises(ValidationError):
        ShipmentLineUpdate.model_validate({"net_weight": "5", "gross_weight": "4"})


# ---------------------------------------------------------------- bookings


def test_booking_create_needs_carrier_or_forwarder_and_sane_dates() -> None:
    with pytest.raises(ValidationError, match="carrier or the forwarder"):
        BookingCreate.model_validate({})
    ok = BookingCreate.model_validate({"forwarder_id": CID, "status": "confirmed"})
    assert ok.status is BookingStatus.CONFIRMED
    with pytest.raises(ValidationError):
        BookingCreate.model_validate({"carrier_id": CID, "status": "completed"})
    with pytest.raises(ValidationError):
        BookingCreate.model_validate(
            {"carrier_id": CID, "etd": NOW.isoformat(), "eta": (NOW - timedelta(1)).isoformat()}
        )
    with pytest.raises(ValidationError):
        BookingCreate.model_validate({"carrier_id": CID, "vessel_imo": "12345"})


def test_booking_update_and_confirm() -> None:
    assert BookingUpdate.model_validate({"status": "cancelled"}).status is BookingStatus.CANCELLED
    with pytest.raises(ValidationError):
        BookingUpdate.model_validate({"status": None})
    with pytest.raises(ValidationError):
        BookingUpdate.model_validate({"status": "confirmed"})
    with pytest.raises(ValidationError):
        BookingConfirm.model_validate({})
    assert BookingConfirm.model_validate({"booking_number": " 123 "}).booking_number == "123"
    with pytest.raises(ValidationError):
        BookingConfirm.model_validate(
            {
                "booking_number": "1",
                "etd": NOW.isoformat(),
                "eta": (NOW - timedelta(1)).isoformat(),
            }
        )


# ---------------------------------------------------------------- containers


def test_container_numbers_use_the_iso_6346_validator() -> None:
    c = ContainerCreate.model_validate({"container_number": "csqu 305438-3"})
    assert c.container_number == "CSQU3054383"
    with pytest.raises(ValidationError, match="check digit should be 3, not 4"):
        ContainerCreate.model_validate({"container_number": "CSQU3054384"})
    with pytest.raises(ValidationError, match="must be U, J or Z"):
        ContainerCreate.model_validate({"container_number": "CSQX3054383"})
    with pytest.raises(ValidationError):
        ContainerUpdate.model_validate({"container_number": "ABC"})


@pytest.mark.parametrize(("raw", "code"), [("22g1", "22G1"), ("40HC", "45G1"), ("20RF", "22R1")])
def test_size_types_accept_iso_codes_and_trade_shorthand(raw: str, code: str) -> None:
    assert ContainerCreate.model_validate({"size_type": raw}).size_type == code


def test_unknown_size_type_is_rejected() -> None:
    with pytest.raises(ValidationError, match="not recognised"):
        ContainerCreate.model_validate({"size_type": "99Z9"})


def test_container_weights_need_a_unit() -> None:
    with pytest.raises(ValidationError, match="weight unit"):
        ContainerCreate.model_validate({"vgm_weight": "100"})
    with pytest.raises(ValidationError):
        ContainerUpdate.model_validate({"seal_numbers": None})
    with pytest.raises(ValidationError):
        ContainerCreate.model_validate({"reefer_temp_c": "-100"})
    ok = ContainerContentCreate.model_validate(
        {"shipment_line_id": CID, "packages_count": 3, "gross_weight": "5", "weight_unit": "KGM"}
    )
    assert ok.packages_count == 3
    with pytest.raises(ValidationError):
        ContainerContentCreate.model_validate(
            {"shipment_line_id": CID, "packages_count": 3, "volume": "1"}
        )


# ---------------------------------------------------------------- milestones and tasks


def test_milestones_need_a_time_and_valid_location() -> None:
    with pytest.raises(ValidationError, match="planned or the actual"):
        MilestoneRecord.model_validate({"code": "SAILED"})
    m = MilestoneRecord.model_validate(
        {"code": "SAILED", "actual_at": NOW.isoformat(), "location": "innsa"}
    )
    assert m.location == "INNSA"
    with pytest.raises(ValidationError):
        MilestoneRecord.model_validate({"code": "SAILED", "actual_at": NOW, "location": "ZZ1"})


def test_milestone_read_has_a_label() -> None:
    read = MilestoneRead.model_validate(
        {
            "id": CID,
            "shipment_id": CID,
            "code": MilestoneCode.CUSTOMS_CLEARED,
            "planned_at": None,
            "actual_at": NOW,
            "location": None,
            "source": "manual",
            "note": None,
        }
    )
    assert read.label == "Cleared by customs"


def test_task_rules() -> None:
    with pytest.raises(ValidationError):
        TaskCreate.model_validate({"title": "x", "subject_id": CID})
    assert (
        TaskCreate.model_validate(
            {"title": "x", "subject_type": "booking", "subject_id": CID}
        ).subject_type
        == "booking"
    )
    with pytest.raises(ValidationError):
        TaskUpdate.model_validate({"status": None})


# ---------------------------------------------------------------- views


def test_view_preference_validation() -> None:
    assert ViewPreferenceWrite().layout.value == "list"
    with pytest.raises(ValidationError):
        ViewPreferenceWrite.model_validate({"filters": {"q": "x" * 9000}})
    with pytest.raises(ValidationError):
        ViewPreferenceWrite.model_validate({"group_by": "Has Spaces"})


def test_saved_view_validation() -> None:
    v = SavedViewCreate.model_validate({"page": "shipments", "name": "  Mine "})
    assert v.name == "Mine"
    assert v.scope.value == "user"
    with pytest.raises(ValidationError):
        SavedViewCreate.model_validate({"page": "nowhere", "name": "x"})
    with pytest.raises(ValidationError):
        SavedViewUpdate.model_validate({"filters": None})
    with pytest.raises(ValidationError):
        SavedViewUpdate.model_validate({"filters": {"q": "x" * 9000}})
    assert SavedViewUpdate.model_validate({"filters": {}}).filters == {}
