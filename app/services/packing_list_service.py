"""The packing-list builder (SHP-11, ADR 0092): package ranges per cargo line and container, their
totals and the checks that keep them consistent with the cargo lines and container contents.
Saving and finalizing are shipment proposals (`ShipmentCoordinator`); finalizing drafts the packing
list document through the document engine (compose), never a PDF of its own."""

from __future__ import annotations

import uuid
from typing import Any

from app.core import clock, copy
from app.core.compose_constants import ComposeDocType
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.execution_constants import PackingListStatus
from app.repositories.shipment import ShipmentRepositories
from app.schemas.compose import GenerateRequest
from app.schemas.shipment_execution import (
    PackageRowRead,
    PackageRowWrite,
    PackingCheckRead,
    PackingListFinalized,
    PackingListRead,
    PackingListWrite,
    PackingSuggestionRead,
    PackingTotalsRead,
)
from app.services.compose_service import ComposeService
from app.services.packing_math import PackingError, resolve_weights
from app.services.product_catalog_service import ProductCatalogService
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
        catalog: ProductCatalogService | None = None,
    ) -> None:
        self._r = repos
        self._coordinator = coordinator
        self._compose = compose
        # Product packings (products-pricing, ADR 0082): figures and suggestions per line.
        self._catalog = catalog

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
                    product_packing_id=row.product_packing_id,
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
            suggestions=await self._suggestions(list(lines.values())),
            updated_at=pl.updated_at if pl else None,
        )

    async def _suggestions(self, lines: list[Any]) -> list[PackingSuggestionRead]:
        """How each cargo line with a product packs in the product's default packing (else its
        first): `plan_packing` of products-pricing. Lines that don't convert are left out."""
        if self._catalog is None:
            return []
        out: list[PackingSuggestionRead] = []
        for line in sorted(lines, key=lambda x: x.line_no):
            if line.product_id is None:
                continue
            try:
                packings = await self._catalog.list_packings(line.product_id)
                if not packings:
                    continue
                packing = packings[0]
                plan = await self._catalog.plan_packing(
                    line.product_id, packing.id, line.quantity, line.quantity_unit
                )
            except (NotFoundError, UnprocessableError):
                continue
            out.append(
                PackingSuggestionRead(
                    shipment_line_id=line.id,
                    line_no=line.line_no,
                    product_packing_id=packing.id,
                    packing_name=packing.name,
                    package_type=packing.package_type,
                    quantity=plan.quantity,
                    quantity_unit=plan.unit,
                    packages=plan.packages,
                    full_packages=plan.full_packages,
                    last_package_quantity=plan.last_package_quantity,
                    net_weight=plan.net_weight,
                    gross_weight=plan.gross_weight,
                    weight_unit=plan.weight_unit,
                    volume_cbm=plan.volume_cbm,
                    pallets=plan.pallets,
                )
            )
        return out

    async def _filled(self, shipment_id: uuid.UUID, data: PackingListWrite) -> PackingListWrite:
        """Rows that name a product packing take its per-package figures where they give none
        (package type, quantity, net/gross weight, dimensions)."""
        if not any(r.product_packing_id for r in data.packages):
            return data
        lines = {line.id: line for line in await self._r.lines.for_shipment(shipment_id)}
        rows: list[PackageRowWrite] = []
        for i, row in enumerate(data.packages):
            if row.product_packing_id is None:
                rows.append(row)
                continue
            line = lines.get(row.shipment_line_id)
            if line is None or line.product_id is None or self._catalog is None:
                raise UnprocessableError(
                    copy.EXECUTION["packing_without_product"],
                    details={"code": "packing_without_product", "row": i},
                )
            try:
                packing = await self._catalog.get_packing(line.product_id, row.product_packing_id)
            except NotFoundError as exc:
                raise UnprocessableError(
                    copy.EXECUTION["packing_not_of_product"],
                    details={"code": "packing_not_found", "row": i},
                ) from exc
            if packing.archived_at is not None:
                raise UnprocessableError(
                    copy.EXECUTION["packing_archived"],
                    details={"code": "packing_archived", "row": i},
                )
            given = row.model_fields_set
            fill: dict[str, Any] = {}
            if "package_type" not in given:
                fill["package_type"] = packing.package_type
            if not given & {"quantity_per_package", "quantity_unit"}:
                fill["quantity_per_package"] = packing.quantity_per_package
                fill["quantity_unit"] = packing.quantity_unit
            weight_fields = {"net_weight_per_package", "gross_weight_per_package", "weight_unit"}
            if not given & weight_fields and packing.weight_unit is not None:
                try:
                    w = resolve_weights(
                        packing.net_weight, packing.tare_weight, packing.gross_weight
                    )
                except PackingError:  # pragma: no cover - the catalog validates packings
                    w = None
                if w is not None:
                    fill["net_weight_per_package"] = w.net
                    fill["gross_weight_per_package"] = w.gross
                    fill["weight_unit"] = packing.weight_unit
            size_fields = {"length", "width", "height", "dimension_unit"}
            size_fields |= {"volume_per_package", "volume_unit"}
            if not given & size_fields and packing.length is not None:
                fill["length"] = packing.length
                fill["width"] = packing.width
                fill["height"] = packing.height
                fill["dimension_unit"] = packing.dimension_unit
            try:
                rows.append(PackageRowWrite.model_validate({**row.model_dump(), **fill}))
            except ValueError as exc:
                raise UnprocessableError(
                    str(exc), details={"code": "packing_figures_invalid", "row": i}
                ) from exc
        return data.model_copy(update={"packages": rows})

    async def save(
        self, shipment_id: uuid.UUID, data: PackingListWrite, *, expected_version: int | None
    ) -> Versioned[PackingListRead]:
        data = await self._filled(shipment_id, data)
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
