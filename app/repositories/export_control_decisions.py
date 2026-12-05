"""Data access for the export-control checks (#116, ADR 0284): the decisions per sales-order line
and regime, and the reads the checks and the licence drawdown need (the order or shipment with its
lines, the seller entity's and buyer's countries, licences under lock, live drawdowns, the
shipment's cleared export declarations). Tenant-scoped by RLS; a member limited to some entities
sees only theirs (ADR 0130). Every read is one query per kind of row (no N+1)."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import TradeDirection
from app.core.customs_constants import CLEARED_DECLARATION_STATUSES
from app.core.export_control_constants import DrawdownSource
from app.models.customs import CustomsDeclaration
from app.models.entity import LegalEntity
from app.models.export_controls import (
    ExportControlDecision,
    ExportLicence,
    ExportLicenceDrawdown,
)
from app.models.orders import SalesOrder, SalesOrderLine
from app.models.party import Party
from app.models.shipment import Shipment, ShipmentLine
from app.repositories.base import BaseRepository


class ExportControlDecisionRepository(BaseRepository[ExportControlDecision]):
    model = ExportControlDecision

    async def for_lines(
        self, line_ids: Sequence[uuid.UUID]
    ) -> builtins.list[ExportControlDecision]:
        if not line_ids:
            return []
        stmt = (
            select(ExportControlDecision)
            .where(ExportControlDecision.sales_order_line_id.in_(line_ids))
            .order_by(ExportControlDecision.sales_order_line_id, ExportControlDecision.regime)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def get_for(
        self, line_id: uuid.UUID, regime: str, *, lock: bool = False
    ) -> ExportControlDecision | None:
        stmt = select(ExportControlDecision).where(
            ExportControlDecision.sales_order_line_id == line_id,
            ExportControlDecision.regime == regime,
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()


class ExportControlLookups:
    """Reads across orders, shipments, parties, entities, licences and customs for the checks."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    # ---------------------------------------------------------------- orders

    async def order(self, order_id: uuid.UUID, *, lock: bool = False) -> SalesOrder | None:
        stmt = select(SalesOrder).where(SalesOrder.id == order_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def orders(self, order_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, SalesOrder]:
        if not order_ids:
            return {}
        stmt = select(SalesOrder).where(SalesOrder.id.in_(order_ids))
        return {r.id: r for r in (await self.db.execute(stmt)).scalars()}

    async def order_lines(self, order_id: uuid.UUID) -> builtins.list[SalesOrderLine]:
        stmt = (
            select(SalesOrderLine)
            .where(SalesOrderLine.sales_order_id == order_id)
            .order_by(SalesOrderLine.line_no)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def order_lines_by_id(
        self, line_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, SalesOrderLine]:
        if not line_ids:
            return {}
        stmt = select(SalesOrderLine).where(SalesOrderLine.id.in_(line_ids))
        return {r.id: r for r in (await self.db.execute(stmt)).scalars()}

    # ---------------------------------------------------------------- shipments

    async def shipment(self, shipment_id: uuid.UUID) -> Shipment | None:
        return (
            await self.db.execute(select(Shipment).where(Shipment.id == shipment_id))
        ).scalar_one_or_none()

    async def shipment_lines(self, shipment_id: uuid.UUID) -> builtins.list[ShipmentLine]:
        stmt = (
            select(ShipmentLine)
            .where(ShipmentLine.shipment_id == shipment_id)
            .order_by(ShipmentLine.line_no)
        )
        return list((await self.db.execute(stmt)).scalars())

    # ---------------------------------------------------------------- parties and entities

    async def party_country(self, party_id: uuid.UUID | None) -> str | None:
        if party_id is None:
            return None
        stmt = select(Party.country).where(Party.id == party_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def entity_country(self, entity_id: uuid.UUID | None) -> str | None:
        if entity_id is None:
            return None
        stmt = select(LegalEntity.country).where(LegalEntity.id == entity_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    # ---------------------------------------------------------------- licences

    async def licences(
        self, licence_ids: Sequence[uuid.UUID], *, lock: bool = False
    ) -> dict[uuid.UUID, ExportLicence]:
        """These licences; locked in id order (one order for every writer, so two drawdowns
        never wait on each other crosswise)."""
        if not licence_ids:
            return {}
        stmt = (
            select(ExportLicence)
            .where(ExportLicence.id.in_(sorted(set(licence_ids))))
            .order_by(ExportLicence.id)
        )
        if lock:
            stmt = stmt.with_for_update()
        return {r.id: r for r in (await self.db.execute(stmt)).scalars()}

    async def live_drawdowns(
        self, shipment_id: uuid.UUID, *, source: DrawdownSource | None = None
    ) -> builtins.list[ExportLicenceDrawdown]:
        """The shipment's drawdowns not reversed, oldest first (`source`: only those that writer
        wrote, such as the clearance hook's own; None: all of them)."""
        stmt = (
            select(ExportLicenceDrawdown)
            .where(
                ExportLicenceDrawdown.shipment_id == shipment_id,
                ExportLicenceDrawdown.reversed_at.is_(None),
            )
            .order_by(ExportLicenceDrawdown.created_at, ExportLicenceDrawdown.id)
        )
        if source is not None:
            stmt = stmt.where(ExportLicenceDrawdown.source == source.value)
        return list((await self.db.execute(stmt)).scalars())

    async def drawn_quantities(
        self, order_lines: Sequence[SalesOrderLine]
    ) -> dict[uuid.UUID, Decimal]:
        """Per sales-order line, the quantity (in the order line's unit) of its shipment lines that
        already drew a licence down: that use is in the licences' `*_used` already."""
        if not order_lines:
            return {}
        drawn = (
            select(ExportLicenceDrawdown.id)
            .where(
                ExportLicenceDrawdown.shipment_line_id == ShipmentLine.id,
                ExportLicenceDrawdown.reversed_at.is_(None),
            )
            .exists()
        )
        stmt = (
            select(ShipmentLine.sales_order_line_id, func.sum(ShipmentLine.quantity))
            .join(SalesOrderLine, SalesOrderLine.id == ShipmentLine.sales_order_line_id)
            .where(
                ShipmentLine.sales_order_line_id.in_([ln.id for ln in order_lines]),
                ShipmentLine.quantity_unit == SalesOrderLine.unit,
                drawn,
            )
            .group_by(ShipmentLine.sales_order_line_id)
        )
        return {
            line_id: Decimal(total)
            for line_id, total in (await self.db.execute(stmt)).all()
            if line_id is not None and total is not None
        }

    async def add_drawdown(self, row: ExportLicenceDrawdown) -> ExportLicenceDrawdown:
        self.db.add(row)
        await self.db.flush()
        return row

    async def flush(self) -> None:
        await self.db.flush()

    # ---------------------------------------------------------------- customs

    async def declaration(self, declaration_id: uuid.UUID) -> CustomsDeclaration | None:
        stmt = select(CustomsDeclaration).where(CustomsDeclaration.id == declaration_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def cleared_exports(self, shipment_id: uuid.UUID) -> int:
        """How many of the shipment's export declarations customs cleared (or the goods left)."""
        stmt = select(func.count()).where(
            CustomsDeclaration.shipment_id == shipment_id,
            CustomsDeclaration.trade_direction == TradeDirection.EXPORT.value,
            CustomsDeclaration.status.in_([s.value for s in CLEARED_DECLARATION_STATUSES]),
        )
        return int((await self.db.execute(stmt)).scalar_one())

    # --- #510 drawdowns by hand
    async def given_back_by_hand(
        self, shipment_id: uuid.UUID
    ) -> builtins.set[tuple[uuid.UUID, uuid.UUID]]:
        """(licence, shipment line) pairs of the shipment whose clearance drawdown a person gave
        back (`reversal_reason` set): the hook never draws them again (ADR 0455 §5)."""
        stmt = select(
            ExportLicenceDrawdown.licence_id, ExportLicenceDrawdown.shipment_line_id
        ).where(
            ExportLicenceDrawdown.shipment_id == shipment_id,
            ExportLicenceDrawdown.source == DrawdownSource.CLEARANCE.value,
            ExportLicenceDrawdown.reversal_reason.is_not(None),
            ExportLicenceDrawdown.shipment_line_id.is_not(None),
        )
        return {
            (licence_id, line_id)
            for licence_id, line_id in (await self.db.execute(stmt)).all()
            if line_id is not None
        }
