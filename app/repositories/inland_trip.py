"""Inland trips and the containers they carry (ADR 0350)."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Iterable

from sqlalchemy import delete, select

from app.models.inland_trip import InlandTrip, InlandTripContainer
from app.models.shipment import Container
from app.repositories.base import BaseRepository


class InlandTripRepository(BaseRepository[InlandTrip]):
    model = InlandTrip

    async def get_for_shipment(
        self, shipment_id: uuid.UUID, trip_id: uuid.UUID
    ) -> InlandTrip | None:
        stmt = select(InlandTrip).where(
            InlandTrip.id == trip_id, InlandTrip.shipment_id == shipment_id
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def list_for_shipment(self, shipment_id: uuid.UUID) -> builtins.list[InlandTrip]:
        """Every trip of the shipment, cancelled ones included, soonest planned departure first."""
        stmt = (
            select(InlandTrip)
            .where(InlandTrip.shipment_id == shipment_id)
            .order_by(
                InlandTrip.planned_departure_at.asc().nulls_last(),
                InlandTrip.created_at,
                InlandTrip.id,
            )
        )
        return list((await self.db.execute(stmt)).scalars())

    async def container_ids(
        self, trip_ids: Iterable[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[uuid.UUID]]:
        wanted = list(trip_ids)
        found: dict[uuid.UUID, builtins.list[uuid.UUID]] = {t: [] for t in wanted}
        if not wanted:
            return found
        stmt = (
            select(InlandTripContainer.trip_id, InlandTripContainer.container_id)
            .where(InlandTripContainer.trip_id.in_(wanted))
            .order_by(InlandTripContainer.container_id)
        )
        for trip_id, container_id in (await self.db.execute(stmt)).all():
            found[trip_id].append(container_id)
        return found

    async def set_containers(self, trip: InlandTrip, container_ids: Iterable[uuid.UUID]) -> None:
        """Replace the containers on the trip."""
        await self.db.execute(
            delete(InlandTripContainer).where(InlandTripContainer.trip_id == trip.id)
        )
        for container_id in container_ids:
            self.db.add(
                InlandTripContainer(
                    tenant_id=trip.tenant_id, trip_id=trip.id, container_id=container_id
                )
            )
        await self.db.flush()

    async def live_container_ids(
        self, shipment_id: uuid.UUID, container_ids: Iterable[uuid.UUID]
    ) -> set[uuid.UUID]:
        """Which of `container_ids` are live containers of this shipment."""
        wanted = list(container_ids)
        if not wanted:
            return set()
        stmt = select(Container.id).where(
            Container.shipment_id == shipment_id,
            Container.id.in_(wanted),
            Container.archived_at.is_(None),
        )
        return set((await self.db.execute(stmt)).scalars())
