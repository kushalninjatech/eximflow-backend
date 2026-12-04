"""Inland trips (ADR 0350, ticket #186): the transition table, the request schemas and the
service's reading and writing through a stand-in coordinator. Hermetic: no database."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, cast

import pytest
from pydantic import ValidationError

from app.core.exceptions import NotFoundError
from app.core.shipment_constants import (
    TRIP_FINAL,
    TripLeg,
    TripStatus,
    trip_transition_allowed,
)
from app.models.inland_trip import InlandTrip
from app.schemas.inland_trip import InlandTripCreate, InlandTripUpdate
from app.services.inland_trip_service import InlandTripService
from app.services.shipments.proposals import TripRecorded, TripUpdated

P, D, T, V, C = (
    TripStatus.PLANNED,
    TripStatus.DISPATCHED,
    TripStatus.IN_TRANSIT,
    TripStatus.DELIVERED,
    TripStatus.CANCELLED,
)

ALLOWED = {
    (P, D),
    (P, T),
    (P, V),
    (P, C),
    (D, T),
    (D, V),
    (D, C),
    (T, V),
    (T, C),
}


@pytest.mark.parametrize("current", list(TripStatus))
@pytest.mark.parametrize("target", list(TripStatus))
def test_transition_table(current: TripStatus, target: TripStatus) -> None:
    assert trip_transition_allowed(current, target) is ((current, target) in ALLOWED)


def test_final_statuses_allow_no_move() -> None:
    for final in TRIP_FINAL:
        assert not any(trip_transition_allowed(final, t) for t in TripStatus)


def _create(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "leg": "pre_carriage",
        "transporter_name": "Synthetic Roadways",
        "from_place": "Factory",
        "to_place": "Port",
    }
    body.update(overrides)
    return body


def test_create_defaults_and_trimming() -> None:
    trip = InlandTripCreate.model_validate(_create(from_place="  Factory  "))
    assert trip.leg is TripLeg.PRE_CARRIAGE
    assert trip.from_place == "Factory"
    assert trip.container_ids == []
    assert trip.planned_departure_at is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"leg": "sea"},
        {"from_place": ""},
        {"to_place": "   "},
        {"planned_departure_at": "2026-12-10T04:00:00"},  # no time zone
        {"status": "dispatched"},  # a trip is created planned
        {"departed_at": "2026-12-10T04:00:00Z"},
        {"vehicle_number": "X" * 31},
        {"container_ids": [str(uuid.UUID(int=1))] * 2},
    ],
)
def test_create_refuses_bad_input(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        InlandTripCreate.model_validate(_create(**overrides))


def test_update_only_sets_what_is_sent() -> None:
    update = InlandTripUpdate.model_validate({"status": "dispatched"})
    assert update.model_dump(exclude_unset=True) == {"status": TripStatus.DISPATCHED}


@pytest.mark.parametrize("field_name", ["leg", "from_place", "to_place", "status", "container_ids"])
def test_update_cannot_clear_required_fields(field_name: str) -> None:
    with pytest.raises(ValidationError):
        InlandTripUpdate.model_validate({field_name: None})


def test_update_can_clear_optional_fields() -> None:
    update = InlandTripUpdate.model_validate({"driver_name": None})
    assert update.model_dump(exclude_unset=True) == {"driver_name": None}


# ---------------------------------------------------------------- the service on stand-ins

TENANT = uuid.uuid4()
SHIPMENT = uuid.uuid4()


def _row(**overrides: Any) -> InlandTrip:
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "tenant_id": TENANT,
        "shipment_id": SHIPMENT,
        "leg": "pre_carriage",
        "transporter_party_id": None,
        "transporter_name": "Synthetic Roadways",
        "vehicle_number": None,
        "driver_name": None,
        "driver_phone": None,
        "consignment_note_no": None,
        "transport_permit_no": None,
        "transport_permit_valid_until": None,
        "from_place": "Factory",
        "to_place": "Port",
        "planned_departure_at": None,
        "departed_at": None,
        "arrived_at": None,
        "status": "planned",
        "notes": None,
        "version": 1,
        "created_at": datetime(2026, 12, 4, tzinfo=UTC),
        "updated_at": datetime(2026, 12, 4, tzinfo=UTC),
        "created_by": None,
        "updated_by": None,
    }
    values.update(overrides)
    return InlandTrip(**values)


@dataclass
class FakeTrips:
    rows: list[InlandTrip] = field(default_factory=list)
    containers: dict[uuid.UUID, list[uuid.UUID]] = field(default_factory=dict)

    async def list_for_shipment(self, shipment_id: uuid.UUID) -> list[InlandTrip]:
        return [r for r in self.rows if r.shipment_id == shipment_id]

    async def container_ids(self, trip_ids: Any) -> dict[uuid.UUID, list[uuid.UUID]]:
        return {t: self.containers.get(t, []) for t in trip_ids}

    async def get_for_shipment(self, shipment_id: uuid.UUID, trip_id: uuid.UUID) -> Any:
        return next(
            (r for r in self.rows if r.id == trip_id and r.shipment_id == shipment_id), None
        )

    async def refresh(self, row: InlandTrip) -> None:
        return None


@dataclass
class FakeShipments:
    live: bool = True

    async def get_live(self, shipment_id: uuid.UUID) -> object | None:
        return object() if self.live else None


@dataclass
class Applied:
    subject_id: uuid.UUID | None


@dataclass
class FakeCoordinator:
    trips: FakeTrips
    proposals: list[Any] = field(default_factory=list)

    async def apply(self, shipment_id: uuid.UUID, proposal: Any) -> Applied:
        self.proposals.append((shipment_id, proposal))
        if isinstance(proposal, TripRecorded):
            row = _row()
            self.trips.rows.append(row)
            return Applied(row.id)
        return Applied(proposal.trip_id)


def _service(*, live: bool = True) -> tuple[InlandTripService, FakeTrips, FakeCoordinator]:
    trips = FakeTrips()
    coordinator = FakeCoordinator(trips)
    service = InlandTripService(
        cast(Any, FakeShipments(live)), cast(Any, trips), cast(Any, coordinator)
    )
    return service, trips, coordinator


async def test_list_reads_each_trip_with_its_containers() -> None:
    service, trips, _ = _service()
    row = _row()
    other = _row(shipment_id=uuid.uuid4())
    trips.rows += [row, other]
    container = uuid.uuid4()
    trips.containers[row.id] = [container]

    listed = await service.list_trips(SHIPMENT)

    assert [t.id for t in listed] == [row.id]
    assert listed[0].container_ids == [container]
    assert listed[0].status is TripStatus.PLANNED


async def test_list_of_a_missing_shipment_is_not_found() -> None:
    service, _, _ = _service(live=False)
    with pytest.raises(NotFoundError):
        await service.list_trips(SHIPMENT)


async def test_create_sends_a_trip_recorded_proposal_and_reads_the_row_back() -> None:
    service, _, coordinator = _service()
    data = InlandTripCreate.model_validate(_create())

    trip = await service.create_trip(SHIPMENT, data)

    (shipment_id, proposal) = coordinator.proposals[0]
    assert shipment_id == SHIPMENT
    assert isinstance(proposal, TripRecorded)
    assert proposal.trip is data
    assert trip.version == 1
    assert trip.status is TripStatus.PLANNED


async def test_update_sends_the_trip_version_the_caller_saw() -> None:
    service, trips, coordinator = _service()
    row = _row(status="dispatched", version=2)
    trips.rows.append(row)
    changes = InlandTripUpdate.model_validate({"status": "in_transit"})

    trip = await service.update_trip(SHIPMENT, row.id, changes, expected_version=2)

    (_, proposal) = coordinator.proposals[0]
    assert isinstance(proposal, TripUpdated)
    assert (proposal.trip_id, proposal.if_match_version) == (row.id, 2)
    assert trip.version == 2
    assert trip.status is TripStatus.DISPATCHED  # the stand-in changes nothing
