"""Inland trips (ADR 0350, ticket #186): the transition table, the request schemas and the
service's reading and writing through a stand-in coordinator. Hermetic: no database."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast

import pytest
from pydantic import ValidationError

from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.shipment_constants import (
    TRIP_FINAL,
    TripLeg,
    TripStatus,
    trip_transition_allowed,
)
from app.models.inland_trip import InlandTrip
from app.schemas.inland_trip import InlandTripCreate, InlandTripUpdate
from app.services.inland_trip_service import InlandTripService
from app.services.shipments.coordinator import ShipmentCoordinator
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


# ------------------------------------------- the real coordinator on in-memory repositories

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)


@dataclass
class MemTrips:
    """The trip repository's reads and writes, in memory."""

    rows: list[InlandTrip] = field(default_factory=list)
    held: dict[uuid.UUID, list[uuid.UUID]] = field(default_factory=dict)
    live: set[uuid.UUID] = field(default_factory=set)
    set_calls: int = 0

    async def get_for_shipment(self, shipment_id: uuid.UUID, trip_id: uuid.UUID) -> Any:
        return next((r for r in self.rows if r.id == trip_id), None)

    async def container_ids(self, trip_ids: Any) -> dict[uuid.UUID, list[uuid.UUID]]:
        return {t: list(self.held.get(t, [])) for t in trip_ids}

    async def live_container_ids(self, shipment_id: uuid.UUID, ids: Any) -> set[uuid.UUID]:
        return set(ids) & self.live

    async def set_containers(self, trip: InlandTrip, ids: Any) -> None:
        self.set_calls += 1
        self.held[trip.id] = list(ids)

    async def flush(self) -> None:
        return None

    async def refresh(self, row: InlandTrip) -> None:
        return None

    async def add(self, row: InlandTrip) -> InlandTrip:
        row.id = uuid.uuid4()
        row.version = 1
        self.rows.append(row)
        return row


@dataclass
class MemParties:
    parties: dict[uuid.UUID, Any] = field(default_factory=dict)

    async def get_live(self, party_id: uuid.UUID) -> Any:
        return self.parties.get(party_id)


@dataclass
class Repos:
    parties: MemParties


def _coordinator(trips: MemTrips, parties: MemParties | None = None) -> Any:
    class Coordinator(ShipmentCoordinator):
        _trips = trips  # type: ignore[assignment]

    ctx = cast(Any, SimpleNamespace(tenant_id=TENANT, actor_id=uuid.uuid4()))
    return Coordinator(ctx, cast(Any, Repos(parties or MemParties())))


def _update(coordinator: Any, row: InlandTrip, changes: dict[str, Any], *, version: int = 1) -> Any:
    proposal = TripUpdated(
        trip_id=row.id, changes=InlandTripUpdate.model_validate(changes), if_match_version=version
    )
    return coordinator._update_trip(cast(Any, SimpleNamespace(id=SHIPMENT)), proposal, now=NOW)


def _party(roles: list[str], name: str = "Synthetic Trucking") -> Any:
    return SimpleNamespace(roles=roles, display_name=name, legal_name=name)


async def test_skipping_ahead_to_delivered_fills_both_times() -> None:
    trips = MemTrips(rows=[_row()])
    outcome = await _update(_coordinator(trips), trips.rows[0], {"status": "delivered"})
    row = trips.rows[0]
    assert (row.status, row.departed_at, row.arrived_at) == ("delivered", NOW, NOW)
    assert outcome.changed is not False
    assert row.version == 2


async def test_dispatching_fills_departure_only_and_sent_times_win() -> None:
    sent = datetime(2026, 12, 3, 8, 0, tzinfo=UTC)
    trips = MemTrips(rows=[_row(), _row()])
    coordinator = _coordinator(trips)
    await _update(coordinator, trips.rows[0], {"status": "dispatched"})
    assert (trips.rows[0].departed_at, trips.rows[0].arrived_at) == (NOW, None)
    await _update(
        coordinator, trips.rows[1], {"status": "dispatched", "departed_at": sent.isoformat()}
    )
    assert trips.rows[1].departed_at == sent


async def test_a_final_trip_takes_non_status_edits_but_not_a_status_resend() -> None:
    trips = MemTrips(rows=[_row(status="delivered", departed_at=NOW, arrived_at=NOW)])
    coordinator = _coordinator(trips)
    fixed = datetime(2026, 12, 4, 13, 0, tzinfo=UTC)
    await _update(coordinator, trips.rows[0], {"arrived_at": fixed.isoformat(), "notes": "Fixed"})
    assert (trips.rows[0].arrived_at, trips.rows[0].notes) == (fixed, "Fixed")
    with pytest.raises(ConflictError) as err:
        await _update(coordinator, trips.rows[0], {"status": "delivered"}, version=2)
    assert err.value.details["code"] == "trip_transition_invalid"


async def test_arrival_before_departure_is_refused() -> None:
    trips = MemTrips(rows=[_row(status="dispatched", departed_at=NOW)])
    with pytest.raises(UnprocessableError) as err:
        await _update(_coordinator(trips), trips.rows[0], {"arrived_at": "2026-12-04T11:00:00Z"})
    assert err.value.details["code"] == "trip_times_invalid"


async def test_cancelling_needs_a_reason_sent_or_stored() -> None:
    trips = MemTrips(rows=[_row(), _row(notes="Truck broke down")])
    coordinator = _coordinator(trips)
    with pytest.raises(UnprocessableError) as err:
        await _update(coordinator, trips.rows[0], {"status": "cancelled"})
    assert err.value.details["code"] == "trip_cancel_reason_missing"
    with pytest.raises(UnprocessableError):
        await _update(coordinator, trips.rows[0], {"status": "cancelled", "notes": "  "})
    assert trips.rows[0].status == "planned"
    await _update(coordinator, trips.rows[0], {"status": "cancelled", "notes": "Strike"})
    await _update(coordinator, trips.rows[1], {"status": "cancelled"})
    assert [r.status for r in trips.rows] == ["cancelled", "cancelled"]


async def test_a_recorded_transporter_is_not_rechecked_unless_sent() -> None:
    party_id = uuid.uuid4()
    trips = MemTrips(rows=[_row(transporter_party_id=party_id, transporter_name="Old Name")])
    # The party is no longer there (archived): a plain status move still works.
    await _update(_coordinator(trips), trips.rows[0], {"status": "dispatched"})
    assert trips.rows[0].status == "dispatched"
    assert trips.rows[0].transporter_name == "Old Name"


async def test_a_transporter_sent_is_checked_and_names_the_trip() -> None:
    good, bad = uuid.uuid4(), uuid.uuid4()
    parties = MemParties({good: _party(["trucker"], "New Trucking"), bad: _party(["customer"])})
    trips = MemTrips(rows=[_row()])
    coordinator = _coordinator(trips, parties)
    with pytest.raises(UnprocessableError) as err:
        await _update(coordinator, trips.rows[0], {"transporter_party_id": str(bad)})
    assert err.value.details["code"] == "trip_transporter_invalid"
    await _update(coordinator, trips.rows[0], {"transporter_party_id": str(good)})
    assert trips.rows[0].transporter_name == "New Trucking"


async def test_a_blank_transporter_name_answers_with_the_missing_code() -> None:
    assert InlandTripCreate.model_validate(_create(transporter_name="  ")).transporter_name is None
    trips = MemTrips(rows=[_row()])
    with pytest.raises(UnprocessableError) as err:
        await _update(_coordinator(trips), trips.rows[0], {"transporter_name": ""})
    assert err.value.details["code"] == "trip_transporter_missing"


async def test_resending_containers_archived_since_is_fine_but_new_ones_must_be_live() -> None:
    old, fresh = uuid.uuid4(), uuid.uuid4()
    row = _row()
    trips = MemTrips(rows=[row], held={row.id: [old]}, live=set())  # `old` was archived
    coordinator = _coordinator(trips)
    await _update(coordinator, row, {"container_ids": [str(old)], "to_place": "Gate 4"})
    assert row.to_place == "Gate 4"
    assert trips.set_calls == 0
    with pytest.raises(UnprocessableError) as err:
        await _update(coordinator, row, {"container_ids": [str(old), str(fresh)]}, version=2)
    assert err.value.details["code"] == "trip_container_foreign"
