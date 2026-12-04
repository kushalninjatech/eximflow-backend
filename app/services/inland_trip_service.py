"""Inland trips of a shipment (ADR 0350): list, record, change.

Trips are child records of the shipment, so every write goes through
`ShipmentCoordinator.apply` (ADR 0002): the coordinator validates, writes the trip, bumps the
shipment's version and records the audit entry and event. This service reads them back as
schemas and keeps the trip's own `version` (the ETag) apart from the shipment's.
"""

from __future__ import annotations

import uuid

from app.core import copy
from app.core.exceptions import NotFoundError
from app.models.inland_trip import InlandTrip
from app.repositories.inland_trip import InlandTripRepository
from app.repositories.shipment import ShipmentRepository
from app.schemas.inland_trip import InlandTripCreate, InlandTripRead, InlandTripUpdate
from app.services.shipments.coordinator import ShipmentCoordinator
from app.services.shipments.proposals import TripRecorded, TripUpdated


class InlandTripService:
    def __init__(
        self,
        shipments: ShipmentRepository,
        trips: InlandTripRepository,
        coordinator: ShipmentCoordinator,
    ) -> None:
        self._shipments = shipments
        self._trips = trips
        self._coordinator = coordinator

    async def list_trips(self, shipment_id: uuid.UUID) -> list[InlandTripRead]:
        await self._shipment(shipment_id)
        rows = await self._trips.list_for_shipment(shipment_id)
        containers = await self._trips.container_ids(r.id for r in rows)
        return [_read(r, containers[r.id]) for r in rows]

    async def create_trip(self, shipment_id: uuid.UUID, data: InlandTripCreate) -> InlandTripRead:
        result = await self._coordinator.apply(shipment_id, TripRecorded(trip=data))
        assert result.subject_id is not None
        return await self._read(shipment_id, result.subject_id)

    async def update_trip(
        self,
        shipment_id: uuid.UUID,
        trip_id: uuid.UUID,
        data: InlandTripUpdate,
        *,
        expected_version: int,
    ) -> InlandTripRead:
        await self._coordinator.apply(
            shipment_id,
            TripUpdated(trip_id=trip_id, changes=data, if_match_version=expected_version),
        )
        return await self._read(shipment_id, trip_id)

    async def _shipment(self, shipment_id: uuid.UUID) -> None:
        if await self._shipments.get_live(shipment_id) is None:
            raise NotFoundError(
                copy.SHIPMENT["not_found"], context={"shipment_id": str(shipment_id)}
            )

    async def _read(self, shipment_id: uuid.UUID, trip_id: uuid.UUID) -> InlandTripRead:
        row = await self._trips.get_for_shipment(shipment_id, trip_id)
        if row is None:  # pragma: no cover - the coordinator just wrote or found it
            raise NotFoundError(copy.TRIPS["not_found"], context={"trip_id": str(trip_id)})
        await self._trips.refresh(row)
        containers = await self._trips.container_ids([row.id])
        return _read(row, containers[row.id])


def _read(row: InlandTrip, container_ids: list[uuid.UUID]) -> InlandTripRead:
    return InlandTripRead.model_validate({**_columns(row), "container_ids": container_ids})


def _columns(row: InlandTrip) -> dict[str, object]:
    return {c.key: getattr(row, c.key) for c in InlandTrip.__table__.columns}
