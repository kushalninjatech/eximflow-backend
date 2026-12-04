"""Shipping instruction drafts: one row per shipment (ADR 0353)."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.core.ids import new_id
from app.models.si_draft import ShippingInstructionDraft
from app.repositories.base import BaseRepository


class SiDraftRepository(BaseRepository[ShippingInstructionDraft]):
    model = ShippingInstructionDraft

    async def for_shipment(
        self, shipment_id: uuid.UUID, *, lock: bool = False
    ) -> ShippingInstructionDraft | None:
        stmt = select(ShippingInstructionDraft).where(
            ShippingInstructionDraft.shipment_id == shipment_id
        )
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
    ) -> ShippingInstructionDraft:
        """The shipment's draft, created empty on first use. Two first requests at once end with
        one row (the loser's insert does nothing)."""
        await self.db.execute(
            insert(ShippingInstructionDraft)
            .values(
                id=new_id(),
                tenant_id=tenant_id,
                shipment_id=shipment_id,
                edits={},
                version=1,
                created_by=actor_id,
                updated_by=actor_id,
            )
            .on_conflict_do_nothing(index_elements=["shipment_id"])
        )
        draft = await self.for_shipment(shipment_id, lock=lock)
        if draft is None:  # pragma: no cover - the insert above guarantees the row
            raise RuntimeError("shipping instruction draft missing after insert")
        await self.db.refresh(draft)
        return draft
