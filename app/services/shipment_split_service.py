"""Split a shipment and merge shipments (BM-92, SHP-17, ADR 0351).

Thin over `ShipmentCoordinator.split` / `.merge` (ADR 0002: the coordinator is the only writer of
shipments and their lines). This service turns the request into the proposal and answers with
each shipment and its lines as they stand afterwards.
"""

from __future__ import annotations

import uuid

from app.core.tenancy import TenantContext
from app.repositories.shipment import ShipmentRepositories
from app.schemas.shipment import ShipmentLineRead, ShipmentRead
from app.schemas.shipment_split import (
    MergedShipmentRef,
    ShipmentMergeRequest,
    ShipmentMergeResult,
    ShipmentSplitRequest,
    ShipmentSplitResult,
    ShipmentWithLines,
)
from app.services.shipments.coordinator import ShipmentCoordinator
from app.services.shipments.proposals import ShipmentsMerged, ShipmentSplit


class ShipmentSplitService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: ShipmentRepositories,
        coordinator: ShipmentCoordinator,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._coordinator = coordinator

    async def split(
        self, shipment_id: uuid.UUID, data: ShipmentSplitRequest, *, expected_version: int
    ) -> ShipmentSplitResult:
        applied = await self._coordinator.split(
            shipment_id,
            ShipmentSplit(lines=data.lines, reason=data.reason),
            expected_version=expected_version,
        )
        return ShipmentSplitResult(
            source=await self._with_lines(applied.source),
            created=await self._with_lines(applied.created),
        )

    async def merge(self, data: ShipmentMergeRequest) -> ShipmentMergeResult:
        applied = await self._coordinator.merge(
            ShipmentsMerged(
                into_shipment_id=data.into_shipment_id,
                from_shipment_ids=data.from_shipment_ids,
                reason=data.reason,
            ),
            expected_version=data.into_version,
        )
        return ShipmentMergeResult(
            shipment=await self._with_lines(applied.shipment),
            merged=[MergedShipmentRef(id=i, ref=ref) for i, ref in applied.merged],
        )

    async def _with_lines(self, shipment: ShipmentRead) -> ShipmentWithLines:
        lines = await self._r.lines.for_shipment(shipment.id)
        return ShipmentWithLines.model_validate(
            {
                **shipment.model_dump(),
                "lines": [ShipmentLineRead.model_validate(line) for line in lines],
            }
        )
