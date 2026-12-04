"""Container load plan of a shipment (SHP-03e, ADR 0356): reads the packing list, container types
and line DG data and hands them to the pure `load_plan` module. Computed on read; nothing is
stored."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from app.core import clock, copy
from app.core.exceptions import NotFoundError
from app.models.shipment import Shipment
from app.models.shipment_execution import PackingList
from app.repositories.product import ProductDGRepository
from app.repositories.reference import ContainerTypeRepository
from app.repositories.shipment import ShipmentRepositories
from app.schemas.load_plan import (
    ContainerLoadRead,
    LoadLineRead,
    LoadPlanRead,
    LoadWarning,
)
from app.services import load_plan
from app.services.shipments.execution import row_facts


@dataclass(frozen=True)
class ShipmentLoad:
    """The shipment's load plan with the packing list it was computed from (None: no list yet)."""

    shipment: Shipment
    packing_list: PackingList | None
    plan: load_plan.LoadPlan


async def compute_for_shipment(
    repos: ShipmentRepositories,
    dangerous_goods: ProductDGRepository,
    container_types: ContainerTypeRepository,
    shipment: Shipment,
) -> ShipmentLoad:
    packing_list = await repos.packing_lists.for_shipment(shipment.id)
    rows = await repos.packages.for_list(packing_list.id) if packing_list is not None else []
    containers = await repos.containers.for_shipment(shipment.id)
    shipment_lines = await repos.lines.for_shipment(shipment.id)

    imdg: dict[uuid.UUID, str | None] = {}
    for line in shipment_lines:
        if line.product_id is not None and line.product_id not in imdg:
            info = await dangerous_goods.for_product(line.product_id)
            imdg[line.product_id] = info.imdg_class if info is not None else None
    lines = {
        line.id: load_plan.LineFacts(
            id=line.id,
            line_no=line.line_no,
            description=line.description,
            imdg_class=imdg.get(line.product_id) if line.product_id else None,
        )
        for line in shipment_lines
    }
    capacities: dict[str, load_plan.Capacity] = {}
    for code in {c.size_type for c in containers if c.size_type}:
        row = await container_types.get_by_code(code)
        if row is not None:
            capacities[code] = load_plan.Capacity(row.max_payload_kg, row.internal_volume_cbm)
    plan = load_plan.compute(
        [row_facts(r) for r in rows],
        lines,
        [load_plan.ContainerFacts(c.id, c.container_number, c.size_type) for c in containers],
        capacities,
    )
    return ShipmentLoad(shipment, packing_list, plan)


def to_read(result: ShipmentLoad) -> LoadPlanRead:
    plan = result.plan
    return LoadPlanRead(
        shipment_id=result.shipment.id,
        packing_list_id=result.packing_list.id if result.packing_list else None,
        containers=[
            ContainerLoadRead(
                container_id=c.container_id,
                container_number=c.container_number,
                size_type=c.size_type,
                capacity_source="typical" if c.capacity_source == "typical" else None,
                max_payload_kg=c.max_payload_kg,
                internal_volume_cbm=c.internal_volume_cbm,
                packages=c.packages,
                gross_weight_kg=c.gross_weight_kg,
                volume_cbm=c.volume_cbm,
                payload_utilisation_pct=c.payload_utilisation_pct,
                volume_utilisation_pct=c.volume_utilisation_pct,
                lines=[
                    LoadLineRead(
                        line_id=x.line_id,
                        line_no=x.line_no,
                        description=x.description,
                        packages=x.packages,
                        gross_weight_kg=x.gross_weight_kg,
                        volume_cbm=x.volume_cbm,
                        imdg_class=x.imdg_class,
                    )
                    for x in c.lines
                ],
                warnings=[w.code for w in c.warnings],
            )
            for c in plan.containers
        ],
        unassigned_packages=plan.unassigned_packages,
        warnings=[
            LoadWarning(code=w.code, container_id=w.container_id, detail=w.detail)
            for w in (*plan.warnings, *(w for c in plan.containers for w in c.warnings))
        ],
        generated_at=clock.now(),
    )


class LoadPlanService:
    def __init__(
        self,
        repos: ShipmentRepositories,
        dangerous_goods: ProductDGRepository,
        container_types: ContainerTypeRepository,
    ) -> None:
        self._r = repos
        self._dg = dangerous_goods
        self._types = container_types

    async def get(self, shipment_id: uuid.UUID) -> LoadPlanRead:
        shipment = await self._r.shipments.get_live(shipment_id)
        if shipment is None:
            raise NotFoundError(copy.SHIPMENT["not_found"])
        return to_read(await compute_for_shipment(self._r, self._dg, self._types, shipment))
