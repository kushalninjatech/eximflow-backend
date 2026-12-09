"""Government data file runs and the record reads their inputs are assembled from (ADR 0396).

Reads of invoices, shipments, declarations and orders go through the ORM, so legal-entity scoping
(ADR 0130) applies as it does everywhere else; RLS keeps them to the caller's workspace.
"""

from __future__ import annotations

import builtins
import uuid
from collections import defaultdict
from collections.abc import Sequence

from sqlalchemy import select

from app.core.customs_constants import DeclarationStatus
from app.models.customs import CustomsDeclaration
from app.models.gov_file import GovFileRun
from app.models.inland_trip import InlandTrip
from app.models.orders import SalesOrderLine
from app.models.payments import Invoice
from app.models.product import Product
from app.models.shipment import Shipment, ShipmentLine
from app.repositories.base import BaseRepository


class GovFileRepository(BaseRepository[GovFileRun]):
    model = GovFileRun

    async def search(
        self,
        *,
        kind_code: str | None,
        record_types: Sequence[str],
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[GovFileRun], str | None]:
        stmt = select(GovFileRun).where(GovFileRun.record_type.in_(list(record_types)))
        if kind_code is not None:
            stmt = stmt.where(GovFileRun.kind_code == kind_code)
        return await self.page(
            stmt,
            sort=[GovFileRun.created_at, GovFileRun.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    # ---------------------------------------------------------------- records

    async def invoices(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, Invoice]:
        stmt = select(Invoice).where(Invoice.id.in_(list(ids)))
        return {i.id: i for i in (await self.db.execute(stmt)).scalars()}

    async def invoices_by_ref(self, refs: Sequence[str]) -> dict[str, Invoice]:
        stmt = select(Invoice).where(Invoice.ref.in_(list(refs)))
        return {i.ref: i for i in (await self.db.execute(stmt)).scalars() if i.ref is not None}

    async def lock_invoice(self, invoice_id: uuid.UUID) -> Invoice | None:
        stmt = select(Invoice).where(Invoice.id == invoice_id).with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def shipments(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, Shipment]:
        stmt = select(Shipment).where(Shipment.id.in_(list(ids)))
        return {s.id: s for s in (await self.db.execute(stmt)).scalars()}

    async def shipment_lines(
        self, shipment_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[ShipmentLine]]:
        out: dict[uuid.UUID, builtins.list[ShipmentLine]] = defaultdict(list)
        if not shipment_ids:
            return out
        stmt = (
            select(ShipmentLine)
            .where(ShipmentLine.shipment_id.in_(list(shipment_ids)))
            .order_by(ShipmentLine.shipment_id, ShipmentLine.line_no)
        )
        for line in (await self.db.execute(stmt)).scalars():
            out[line.shipment_id].append(line)
        return out

    async def order_lines(
        self, sales_order_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[tuple[SalesOrderLine, str | None]]]:
        """Each order's lines with their product's HS code."""
        out: dict[uuid.UUID, builtins.list[tuple[SalesOrderLine, str | None]]] = defaultdict(list)
        if not sales_order_ids:
            return out
        stmt = (
            select(SalesOrderLine, Product.hs_code)
            .outerjoin(Product, Product.id == SalesOrderLine.product_id)
            .where(SalesOrderLine.sales_order_id.in_(list(sales_order_ids)))
            .order_by(SalesOrderLine.sales_order_id, SalesOrderLine.line_no)
        )
        for line, hs_code in (await self.db.execute(stmt)).tuples():
            out[line.sales_order_id].append((line, hs_code))
        return out

    async def declarations(
        self, shipment_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, CustomsDeclaration]:
        """Each shipment's latest declaration that isn't cancelled."""
        if not shipment_ids:
            return {}
        stmt = (
            select(CustomsDeclaration)
            .where(
                CustomsDeclaration.shipment_id.in_(list(shipment_ids)),
                CustomsDeclaration.status != DeclarationStatus.CANCELLED.value,
            )
            .order_by(CustomsDeclaration.created_at, CustomsDeclaration.id)
        )
        return {d.shipment_id: d for d in (await self.db.execute(stmt)).scalars()}

    async def inland_trips(self, shipment_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, InlandTrip]:
        """Each shipment's first inland trip."""
        if not shipment_ids:
            return {}
        stmt = (
            select(InlandTrip)
            .where(InlandTrip.shipment_id.in_(list(shipment_ids)))
            .order_by(InlandTrip.created_at.desc(), InlandTrip.id.desc())
        )
        return {t.shipment_id: t for t in (await self.db.execute(stmt)).scalars()}
