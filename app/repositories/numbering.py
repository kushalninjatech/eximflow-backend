"""Numbering series data access (tenant-scoped)."""

from __future__ import annotations

from sqlalchemy import select

from app.models.numbering import NumberingSeries
from app.repositories.base import BaseRepository


class NumberingRepository(BaseRepository[NumberingSeries]):
    model = NumberingSeries

    async def get_by_key(self, key: str, *, lock: bool = False) -> NumberingSeries | None:
        stmt = select(NumberingSeries).where(NumberingSeries.key == key)
        if lock:
            # Serialises concurrent `next()` calls for the same series.
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def all(self) -> list[NumberingSeries]:
        stmt = select(NumberingSeries).order_by(NumberingSeries.key)
        return list((await self.db.execute(stmt)).scalars())
