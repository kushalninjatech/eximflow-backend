"""Data access for returns and re-imports (#294, ADR 0413). Tenant-scoped by RLS (a record of another
workspace is not found) and entity-scoped by the session (ADR 0130: a member limited to some
entities neither lists nor opens another entity's returns, shipments or invoices). The list is
keyset-paginated newest first; the labels of a page load in one query per kind, never per row."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import delete, select

from app.core.customs_constants import LIVE_DECLARATION_STATUSES
from app.core.order_constants import ReturnStatus
from app.models.customs import CustomsDeclaration
from app.models.entity import LegalEntity
from app.models.party import Party
from app.models.payments import Invoice, InvoiceNote
from app.models.product import Product
from app.models.shipment import Shipment, ShipmentLine
from app.models.tenant import Tenant
from app.models.trade_return import TradeReturn, TradeReturnLine
from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class ReturnedQuantity:
    """What earlier returns took off one shipment line."""

    shipment_line_id: uuid.UUID
    quantity: Decimal
    unit: str
    # The earlier return's ref, to name it when its unit no longer fits the line.
    return_ref: str = ""


class TradeReturnRepository(BaseRepository[TradeReturn]):
    model = TradeReturn

    async def get_one(self, return_id: uuid.UUID, *, lock: bool = False) -> TradeReturn | None:
        stmt = select(TradeReturn).where(
            TradeReturn.id == return_id, TradeReturn.archived_at.is_(None)
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self,
        *,
        status: str | None,
        buyer_id: uuid.UUID | None,
        shipment_id: uuid.UUID | None,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[TradeReturn], str | None]:
        stmt = select(TradeReturn).where(TradeReturn.archived_at.is_(None))
        if status is not None:
            stmt = stmt.where(TradeReturn.status == status)
        if buyer_id is not None:
            stmt = stmt.where(TradeReturn.buyer_id == buyer_id)
        if shipment_id is not None:
            stmt = stmt.where(TradeReturn.shipment_id == shipment_id)
        return await self.page(
            stmt,
            sort=[TradeReturn.created_at, TradeReturn.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    # ---------------------------------------------------------------- lines

    async def lines_for(
        self, return_ids: Iterable[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[TradeReturnLine]]:
        ids = list(return_ids)
        out: dict[uuid.UUID, builtins.list[TradeReturnLine]] = {i: [] for i in ids}
        if not ids:
            return out
        stmt = (
            select(TradeReturnLine)
            .where(TradeReturnLine.return_id.in_(ids))
            .order_by(TradeReturnLine.id)  # UUIDv7: the order they were given in
        )
        for line in (await self.db.execute(stmt)).scalars():
            out[line.return_id].append(line)
        return out

    async def replace_lines(self, return_id: uuid.UUID, lines: Sequence[TradeReturnLine]) -> None:
        await self.db.execute(delete(TradeReturnLine).where(TradeReturnLine.return_id == return_id))
        self.db.add_all(lines)
        await self.db.flush()

    async def returned(
        self, shipment_line_ids: Iterable[uuid.UUID], *, exclude: uuid.UUID | None
    ) -> builtins.list[ReturnedQuantity]:
        """Quantities earlier returns (not cancelled) took off these lines. Read across entities:
        the bound is the shipment line's, whoever may see the other return."""
        ids = list(shipment_line_ids)
        if not ids:
            return []
        stmt = (
            select(
                TradeReturnLine.shipment_line_id,
                TradeReturnLine.quantity,
                TradeReturnLine.unit,
                TradeReturn.ref,
            )
            .join(TradeReturn, TradeReturn.id == TradeReturnLine.return_id)
            .where(
                TradeReturnLine.shipment_line_id.in_(ids),
                TradeReturn.status != ReturnStatus.CANCELLED.value,
                TradeReturn.archived_at.is_(None),
            )
            .execution_options(entity_scope=False)
        )
        if exclude is not None:
            stmt = stmt.where(TradeReturn.id != exclude)
        return [
            ReturnedQuantity(r[0], r[1], r[2], r[3])
            for r in (await self.db.execute(stmt)).all()
            if r[0] is not None
        ]

    # ---------------------------------------------------------------- what a return points at

    async def shipment(self, shipment_id: uuid.UUID, *, lock: bool = False) -> Shipment | None:
        """The shipment; `lock` takes its row lock (`FOR UPDATE`) so writes that bound returns by
        what it shipped run one at a time per shipment (ADR 0413 §2)."""
        stmt = select(Shipment).where(Shipment.id == shipment_id, Shipment.archived_at.is_(None))
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def shipment_lines(
        self, shipment_line_ids: Iterable[uuid.UUID]
    ) -> dict[uuid.UUID, ShipmentLine]:
        ids = set(shipment_line_ids)
        if not ids:
            return {}
        stmt = select(ShipmentLine).where(ShipmentLine.id.in_(ids))
        return {line.id: line for line in (await self.db.execute(stmt)).scalars()}

    async def party(self, party_id: uuid.UUID) -> Party | None:
        stmt = select(Party).where(Party.id == party_id, Party.archived_at.is_(None))
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def invoice(self, invoice_id: uuid.UUID) -> Invoice | None:
        return (
            await self.db.execute(select(Invoice).where(Invoice.id == invoice_id))
        ).scalar_one_or_none()

    async def export_declaration(self, shipment_id: uuid.UUID) -> CustomsDeclaration | None:
        """The shipment's latest live export declaration (filed, cleared or completed)."""
        stmt = (
            select(CustomsDeclaration)
            .where(
                CustomsDeclaration.shipment_id == shipment_id,
                CustomsDeclaration.trade_direction == "export",
                CustomsDeclaration.status.in_([s.value for s in LIVE_DECLARATION_STATUSES]),
            )
            .order_by(
                CustomsDeclaration.declaration_date.desc().nulls_last(),
                CustomsDeclaration.id.desc(),
            )
            .limit(1)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def home_country(self, entity_id: uuid.UUID, tenant_id: uuid.UUID) -> str | None:
        """The entity's country (ADR 0130), else the workspace's."""
        country = (
            await self.db.execute(select(LegalEntity.country).where(LegalEntity.id == entity_id))
        ).scalar_one_or_none()
        if country:
            return str(country)
        tenant = await self.db.get(Tenant, tenant_id)
        return tenant.country if tenant is not None else None

    # ---------------------------------------------------------------- labels (one query per kind)

    async def party_names(self, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, str]:
        wanted = set(ids)
        if not wanted:
            return {}
        stmt = select(Party.id, Party.display_name, Party.legal_name).where(Party.id.in_(wanted))
        return {r[0]: r[1] or r[2] for r in (await self.db.execute(stmt)).all()}

    async def shipment_refs(self, ids: Iterable[uuid.UUID | None]) -> dict[uuid.UUID, str]:
        wanted = {i for i in ids if i is not None}
        if not wanted:
            return {}
        stmt = select(Shipment.id, Shipment.ref).where(Shipment.id.in_(wanted))
        return {r[0]: r[1] for r in (await self.db.execute(stmt)).all()}

    async def invoice_refs(self, ids: Iterable[uuid.UUID | None]) -> dict[uuid.UUID, str | None]:
        wanted = {i for i in ids if i is not None}
        if not wanted:
            return {}
        stmt = select(Invoice.id, Invoice.ref).where(Invoice.id.in_(wanted))
        return {r[0]: r[1] for r in (await self.db.execute(stmt)).all()}

    async def note_refs(self, ids: Iterable[uuid.UUID | None]) -> dict[uuid.UUID, str]:
        wanted = {i for i in ids if i is not None}
        if not wanted:
            return {}
        stmt = select(InvoiceNote.id, InvoiceNote.ref).where(InvoiceNote.id.in_(wanted))
        return {r[0]: r[1] for r in (await self.db.execute(stmt)).all()}

    async def product_names(self, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, str]:
        wanted = set(ids)
        if not wanted:
            return {}
        stmt = select(Product.id, Product.name).where(Product.id.in_(wanted))
        return {r[0]: r[1] for r in (await self.db.execute(stmt)).all()}
