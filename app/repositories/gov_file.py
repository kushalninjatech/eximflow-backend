"""Government data file runs and the record reads their inputs are assembled from (ADR 0396).

Reads of invoices, shipments, declarations and orders go through the ORM, so legal-entity scoping
(ADR 0130) applies as it does everywhere else; RLS keeps them to the caller's workspace.
"""

from __future__ import annotations

import builtins
import uuid
from collections import defaultdict
from collections.abc import Sequence

from sqlalchemy import func, select

from app.core.constants import TradeDirection  # --- #639
from app.core.customs_constants import CustomsDeclarationStatus
from app.core.payment_constants import InvoiceStatus
from app.core.shipment_constants import TripLeg, TripStatus  # --- #639
from app.models.company import CompanyRegistration  # --- #340
from app.models.customs import CustomsDeclaration
from app.models.gov_file import GovFileRun
from app.models.inland_trip import InlandTrip
from app.models.orders import SalesOrder, SalesOrderLine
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
    ) -> dict[uuid.UUID, builtins.list[tuple[SalesOrderLine, str | None, str]]]:
        """Each order's lines with their product's HS code and the order's currency."""
        out: dict[uuid.UUID, builtins.list[tuple[SalesOrderLine, str | None, str]]] = defaultdict(
            list
        )
        if not sales_order_ids:
            return out
        stmt = (
            select(SalesOrderLine, Product.hs_code, SalesOrder.currency)
            .join(SalesOrder, SalesOrder.id == SalesOrderLine.sales_order_id)
            .outerjoin(Product, Product.id == SalesOrderLine.product_id)
            .where(SalesOrderLine.sales_order_id.in_(list(sales_order_ids)))
            .order_by(SalesOrderLine.sales_order_id, SalesOrderLine.line_no)
        )
        for line, hs_code, currency in (await self.db.execute(stmt)).all():
            out[line.sales_order_id].append((line, hs_code, currency))
        return out

    async def live_invoice_counts(
        self, *, shipment_ids: Sequence[uuid.UUID], sales_order_ids: Sequence[uuid.UUID]
    ) -> tuple[dict[uuid.UUID, int], dict[uuid.UUID, int]]:
        """How many invoices that aren't cancelled each shipment and each order carries."""
        live = Invoice.status != InvoiceStatus.CANCELLED.value
        by_shipment: dict[uuid.UUID, int] = {}
        by_order: dict[uuid.UUID, int] = {}
        if shipment_ids:
            stmt = (
                select(Invoice.shipment_id, func.count())
                .where(Invoice.shipment_id.in_(list(shipment_ids)), live)
                .group_by(Invoice.shipment_id)
            )
            by_shipment = {k: int(n) for k, n in (await self.db.execute(stmt)).all() if k}
        if sales_order_ids:
            stmt = (
                select(Invoice.sales_order_id, func.count())
                .where(Invoice.sales_order_id.in_(list(sales_order_ids)), live)
                .group_by(Invoice.sales_order_id)
            )
            by_order = {k: int(n) for k, n in (await self.db.execute(stmt)).all() if k}
        return by_shipment, by_order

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
                CustomsDeclaration.status != CustomsDeclarationStatus.CANCELLED.value,
            )
            .order_by(CustomsDeclaration.created_at, CustomsDeclaration.id)
        )
        return {d.shipment_id: d for d in (await self.db.execute(stmt)).scalars()}

    async def inland_trips(self, shipment_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, InlandTrip]:
        """Each shipment's first inland trip; for an export shipment, its latest pre-carriage trip
        that isn't cancelled, when it has one (#639: the trip to the port of exit)."""
        if not shipment_ids:
            return {}
        stmt = (
            select(InlandTrip, Shipment.trade_direction)
            .join(Shipment, Shipment.id == InlandTrip.shipment_id)
            .where(InlandTrip.shipment_id.in_(list(shipment_ids)))
            .order_by(InlandTrip.created_at.desc(), InlandTrip.id.desc())
        )
        first: dict[uuid.UUID, InlandTrip] = {}
        pre_carriage: dict[uuid.UUID, InlandTrip] = {}
        for trip, direction in (await self.db.execute(stmt)).tuples():
            first[trip.shipment_id] = trip  # newest first, so the oldest is left
            if (
                direction == TradeDirection.EXPORT.value
                and trip.leg == TripLeg.PRE_CARRIAGE.value
                and trip.status != TripStatus.CANCELLED.value
                and trip.shipment_id not in pre_carriage
            ):
                pre_carriage[trip.shipment_id] = trip  # newest first, so the latest is kept
        return {**first, **pre_carriage}

    # --- #340 checking a response row's seller
    async def registered_tax_ids(self, entity_id: uuid.UUID, type_code: str) -> set[str]:
        """The live registration numbers of `type_code` the entity holds (any location),
        upper-cased."""
        stmt = select(CompanyRegistration.number).where(
            CompanyRegistration.entity_id == entity_id,
            CompanyRegistration.type_code == type_code,
            CompanyRegistration.archived_at.is_(None),
        )
        return {n.strip().upper() for n in (await self.db.execute(stmt)).scalars()}
