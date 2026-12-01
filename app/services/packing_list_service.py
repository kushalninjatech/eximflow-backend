"""The packing-list builder (SHP-11, ADR 0092): package ranges per cargo line and container, their
totals and the checks that keep them consistent with the cargo lines and container contents.
Saving and finalizing are shipment proposals (`ShipmentCoordinator`); finalizing drafts the packing
list document through the document engine (compose), never a PDF of its own."""

from __future__ import annotations

import uuid

from app.core import clock, copy
from app.core.compose_constants import ComposeDocType
from app.core.exceptions import ConflictError, NotFoundError
from app.core.execution_constants import PackingListStatus
from app.repositories.shipment import ShipmentRepositories
from app.schemas.compose import GenerateRequest
from app.schemas.shipment_execution import (
    PackageRowRead,
    PackingCheckRead,
    PackingListFinalized,
    PackingListRead,
    PackingListWrite,
    PackingTotalsRead,
)
from app.services.compose_service import ComposeService
from app.services.shipments import packing
from app.services.shipments.coordinator import ShipmentCoordinator
from app.services.shipments.execution import ensure_finalizable
from app.services.shipments.proposals import PackingListFinalized as Finalized
from app.services.shipments.proposals import PackingListSaved

type Versioned[T] = tuple[T, int]


def _totals(t: packing.Totals) -> PackingTotalsRead:
    return PackingTotalsRead(
        packages=t.packages,
        net_weight_kg=t.net_kg,
        gross_weight_kg=t.gross_kg,
        volume_m3=t.volume_m3,
    )


class PackingListService:
    def __init__(
        self,
        repos: ShipmentRepositories,
        coordinator: ShipmentCoordinator,
        compose: ComposeService | None = None,
    ) -> None:
        self._r = repos
        self._coordinator = coordinator
        self._compose = compose

    async def get(self, shipment_id: uuid.UUID) -> PackingListRead:
        """The packing list with derived totals and checks; an empty draft when none was saved
        yet (reads never write)."""
        s = await self._r.shipments.get_live(shipment_id)
        if s is None:
            raise NotFoundError(copy.SHIPMENT["not_found"])
        pl = await self._r.packing_lists.for_shipment(s.id)
        rows = await self._r.packages.for_list(pl.id) if pl is not None else []
        assessment = await self._coordinator.packing_assessment(s, pl)
        lines = {line.id: line for line in await self._r.lines.for_shipment(s.id)}
        numbers = {c.id: c.container_number for c in await self._r.containers.for_shipment(s.id)}
        packages: list[PackageRowRead] = []
        for row, t in zip(rows, assessment.rows, strict=True):
            line = lines.get(row.shipment_line_id)
            packages.append(
                PackageRowRead(
                    id=row.id,
                    seq=row.seq,
                    shipment_line_id=row.shipment_line_id,
                    line_no=line.line_no if line else None,
                    line_description=line.description if line else None,
                    container_id=row.container_id,
                    container_number=numbers.get(row.container_id) if row.container_id else None,
                    package_from=row.package_from,
                    package_to=row.package_to,
                    package_count=t.count,
                    package_type=row.package_type,
                    marks=row.marks,
                    batch=row.batch,
                    pallet_no=row.pallet_no,
                    quantity_per_package=row.quantity_per_package,
                    quantity_unit=row.quantity_unit,
                    net_weight_per_package=row.net_weight_per_package,
                    gross_weight_per_package=row.gross_weight_per_package,
                    weight_unit=row.weight_unit,
                    length=row.length,
                    width=row.width,
                    height=row.height,
                    dimension_unit=row.dimension_unit,
                    volume_per_package=row.volume_per_package,
                    volume_unit=row.volume_unit,
                    total_quantity=t.quantity,
                    net_weight_kg=t.net_kg,
                    gross_weight_kg=t.gross_kg,
                    volume_m3=t.volume_m3,
                )
            )
        return PackingListRead(
            shipment_id=s.id,
            exists=pl is not None,
            status=PackingListStatus(pl.status) if pl else PackingListStatus.DRAFT,
            revision=pl.revision if pl else 0,
            shipping_marks=pl.shipping_marks if pl else None,
            notes=pl.notes if pl else None,
            total_net_weight_kg=pl.total_net_weight_kg if pl else None,
            total_gross_weight_kg=pl.total_gross_weight_kg if pl else None,
            total_volume_m3=pl.total_volume_m3 if pl else None,
            override_reason=pl.override_reason if pl else None,
            revision_reason=pl.revision_reason if pl else None,
            finalized_at=pl.finalized_at if pl else None,
            finalized_by=pl.finalized_by if pl else None,
            document_id=pl.document_id if pl else None,
            generated_document_id=pl.generated_document_id if pl else None,
            packages=packages,
            computed=_totals(assessment.computed),
            declared=_totals(assessment.declared),
            checks=[
                PackingCheckRead(code=c.code, blocking=c.blocking, message=c.message, data=c.data)
                for c in assessment.checks
            ],
            can_finalize=bool(rows) and assessment.can_finalize,
            updated_at=pl.updated_at if pl else None,
        )

    async def save(
        self, shipment_id: uuid.UUID, data: PackingListWrite, *, expected_version: int | None
    ) -> Versioned[PackingListRead]:
        result = await self._coordinator.apply(
            shipment_id, PackingListSaved(packing_list=data), expected_version=expected_version
        )
        return await self.get(shipment_id), result.shipment.version

    async def finalize(
        self, shipment_id: uuid.UUID, *, expected_version: int | None
    ) -> Versioned[PackingListFinalized]:
        """Check, draft the packing list document through compose, then mark the list final.
        All in the request's transaction under the shipment's row lock."""
        if self._compose is None:  # pragma: no cover - wired in deps
            raise RuntimeError("PackingListService.finalize needs the compose service")
        s = await self._coordinator.lock(shipment_id, expected_version=expected_version)
        pl = await self._r.packing_lists.for_shipment(s.id)
        if pl is None:
            raise NotFoundError(copy.EXECUTION["packing_list_not_found"])
        if pl.status == PackingListStatus.FINAL.value:
            raise ConflictError(
                copy.EXECUTION["packing_list_final"], details={"code": "packing_list_final"}
            )
        ensure_finalizable(await self._coordinator.packing_assessment(s, pl))
        generated = await self._compose.generate(
            GenerateRequest(type=ComposeDocType.PL, shipment_id=s.id, doc_date=clock.now().date())
        )
        result = await self._coordinator.apply(
            s.id,
            Finalized(document_id=generated.document_id, generated_document_id=generated.id),
        )
        return (
            PackingListFinalized(
                packing_list=await self.get(s.id),
                generated_document_id=generated.id,
                document_id=generated.document_id,
                approval_id=generated.approval_id,
            ),
            result.shipment.version,
        )
