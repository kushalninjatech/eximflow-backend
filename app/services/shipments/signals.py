"""How other modules tell the shipment coordinator that facts it derives status tracks from
changed (ADR 0071): documents uploaded or reviewed, invoices, payments, realisation, incentive
claims. They never write shipment tables; the coordinator re-derives under its row lock and
writes only when a track actually moves."""

from __future__ import annotations

import uuid

from app.core.exceptions import ConflictError, NotFoundError
from app.core.logging import get_logger
from app.services.shipments.coordinator import ShipmentCoordinator
from app.services.shipments.proposals import TracksRefreshRequested

log = get_logger("shipments")


class TrackSignals:
    def __init__(self, coordinator: ShipmentCoordinator) -> None:
        self._coordinator = coordinator

    async def facts_changed(self, shipment_id: uuid.UUID | None) -> None:
        """Derive the shipment's tracks again. A deleted shipment is skipped quietly."""
        if shipment_id is None:
            return
        try:
            await self._coordinator.apply(shipment_id, TracksRefreshRequested())
        except (NotFoundError, ConflictError):
            log.info("tracks_signal_skipped", shipment_id=str(shipment_id))
