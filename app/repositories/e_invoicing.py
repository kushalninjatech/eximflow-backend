"""E-invoicing scope rows (tenant-scoped by RLS)."""

from __future__ import annotations

import builtins
import uuid

from sqlalchemy import select

from app.models.e_invoicing import EntityEInvoiceScope
from app.repositories.base import BaseRepository


class EntityEInvoiceScopeRepository(BaseRepository[EntityEInvoiceScope]):
    model = EntityEInvoiceScope

    async def for_entity(self, entity_id: uuid.UUID) -> builtins.list[EntityEInvoiceScope]:
        stmt = select(EntityEInvoiceScope).where(EntityEInvoiceScope.entity_id == entity_id)
        return list((await self.db.execute(stmt)).scalars())

    async def get_scheme(
        self, entity_id: uuid.UUID, scheme_code: str, *, lock: bool = False
    ) -> EntityEInvoiceScope | None:
        stmt = select(EntityEInvoiceScope).where(
            EntityEInvoiceScope.entity_id == entity_id,
            EntityEInvoiceScope.scheme_code == scheme_code,
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()
