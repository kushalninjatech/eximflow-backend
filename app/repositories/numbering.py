"""Numbering series data access (tenant-scoped).

A key has one workspace series (`entity_id IS NULL`) and optionally one per legal entity
(ADR 0130 §4).
"""

from __future__ import annotations

import uuid

from sqlalchemy import select

from app.models.numbering import NumberingSeries
from app.repositories.base import BaseRepository


class NumberingRepository(BaseRepository[NumberingSeries]):
    model = NumberingSeries

    async def get_by_key(
        self, key: str, *, lock: bool = False, entity_id: uuid.UUID | None = None
    ) -> NumberingSeries | None:
        """The workspace series of `key`, or with `entity_id` that entity's own one."""
        stmt = select(NumberingSeries).where(NumberingSeries.key == key)
        stmt = stmt.where(
            NumberingSeries.entity_id.is_(None)
            if entity_id is None
            else NumberingSeries.entity_id == entity_id
        )
        if lock:
            # Serialises concurrent `next()` calls for the same series.
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def all(self, *, entity_id: uuid.UUID | None = None) -> list[NumberingSeries]:
        """The workspace series, or with `entity_id` that entity's own ones."""
        stmt = select(NumberingSeries).order_by(NumberingSeries.key)
        stmt = stmt.where(
            NumberingSeries.entity_id.is_(None)
            if entity_id is None
            else NumberingSeries.entity_id == entity_id
        )
        return list((await self.db.execute(stmt)).scalars())

    async def with_template(self, key: str, template: str) -> list[NumberingSeries]:
        """Every series of `key` (workspace and entities) that uses `template`."""
        stmt = select(NumberingSeries).where(
            NumberingSeries.key == key, NumberingSeries.template == template
        )
        return list((await self.db.execute(stmt)).scalars())
