"""Data access for courier dispatches (ADR 0357). Tenant-scoped by RLS. Every read joins the
dispatch's shipment, so a member limited to some legal entities (ADR 0130) sees only the
dispatches of shipments they may see (the ORM's entity filter applies to the joined shipment)."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence

from sqlalchemy import select

from app.models.courier_dispatch import CourierDispatch
from app.models.document import Document
from app.models.document_set import DocumentSet
from app.models.party import Party
from app.models.shipment import Shipment
from app.repositories.base import BaseRepository


class CourierDispatchRepository(BaseRepository[CourierDispatch]):
    model = CourierDispatch

    async def get_one(
        self, dispatch_id: uuid.UUID, *, lock: bool = False
    ) -> CourierDispatch | None:
        stmt = (
            select(CourierDispatch)
            .join(Shipment, Shipment.id == CourierDispatch.shipment_id)
            .where(CourierDispatch.id == dispatch_id)
        )
        if lock:
            stmt = stmt.with_for_update(of=CourierDispatch)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self, *, shipment_id: uuid.UUID | None, cursor: str | None, limit: int | None
    ) -> tuple[builtins.list[CourierDispatch], str | None]:
        stmt = (
            select(CourierDispatch)
            .join(Shipment, Shipment.id == CourierDispatch.shipment_id)
            .where(CourierDispatch.archived_at.is_(None))
        )
        if shipment_id is not None:
            stmt = stmt.where(CourierDispatch.shipment_id == shipment_id)
        return await self.page(
            stmt,
            sort=[CourierDispatch.created_at, CourierDispatch.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    # ---------------------------------------------------------------- lookups

    async def live_shipment(self, shipment_id: uuid.UUID) -> Shipment | None:
        stmt = select(Shipment).where(Shipment.id == shipment_id, Shipment.archived_at.is_(None))
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def documents(self, document_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, Document]:
        if not document_ids:
            return {}
        stmt = select(Document).where(Document.id.in_(document_ids))
        return {d.id: d for d in (await self.db.execute(stmt)).scalars()}

    async def document_set(self, set_id: uuid.UUID) -> DocumentSet | None:
        stmt = select(DocumentSet).where(DocumentSet.id == set_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def live_party(self, party_id: uuid.UUID) -> Party | None:
        stmt = select(Party).where(
            Party.id == party_id, Party.archived_at.is_(None), Party.is_active.is_(True)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def shipment_refs(self, shipment_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not shipment_ids:
            return {}
        stmt = select(Shipment.id, Shipment.ref).where(Shipment.id.in_(shipment_ids))
        return {sid: ref for sid, ref in (await self.db.execute(stmt)).all()}
