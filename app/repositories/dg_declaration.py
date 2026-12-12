"""Dangerous goods declarations: one row per shipment (ADR 0352)."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.core.ids import new_id
from app.models.dg_declaration import DgDeclaration
from app.models.product import ProductDGInfo
from app.repositories.base import BaseRepository


class DgDeclarationRepository(BaseRepository[DgDeclaration]):
    model = DgDeclaration

    async def for_shipment(
        self, shipment_id: uuid.UUID, *, lock: bool = False
    ) -> DgDeclaration | None:
        stmt = select(DgDeclaration).where(DgDeclaration.shipment_id == shipment_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def ensure(
        self,
        shipment_id: uuid.UUID,
        *,
        tenant_id: uuid.UUID,
        actor_id: uuid.UUID | None,
        lock: bool = False,
    ) -> DgDeclaration:
        """The shipment's declaration, created as an empty draft on first use. Two first requests
        at once end with one row (the loser's insert does nothing)."""
        await self.db.execute(
            insert(DgDeclaration)
            .values(
                id=new_id(),
                tenant_id=tenant_id,
                shipment_id=shipment_id,
                status="draft",
                line_details={},
                version=1,
                created_by=actor_id,
                updated_by=actor_id,
            )
            .on_conflict_do_nothing(index_elements=["shipment_id"])
        )
        row = await self.for_shipment(shipment_id, lock=lock)
        if row is None:  # pragma: no cover - the insert above guarantees the row
            raise RuntimeError("dg declaration missing after insert")
        await self.db.refresh(row)
        return row

    async def dg_info(self, product_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, ProductDGInfo]:
        """The current DG data of these products, in one query (read fresh, never copied)."""
        if not product_ids:
            return {}
        stmt = select(ProductDGInfo).where(ProductDGInfo.product_id.in_(list(set(product_ids))))
        return {row.product_id: row for row in (await self.db.execute(stmt)).scalars()}
