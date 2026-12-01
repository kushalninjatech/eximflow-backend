"""Generic async repository — the shared CRUD every concrete repo inherits.

Repositories are the ONLY layer that touches the DB. Services depend on these, never on the session
directly. The session they get is already tenant-scoped (`tenant_session`), so RLS filters every
query; repositories never add `tenant_id` filters by hand and never take a tenant id as a parameter.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import Base


class BaseRepository[ModelT: Base]:
    model: type[ModelT]

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def get(self, id: uuid.UUID) -> ModelT | None:
        return await self.db.get(self.model, id)

    async def get_for_update(self, id: uuid.UUID) -> ModelT | None:
        """Row lock for the single-writer pattern (ADR 0002). Hold it only for the domain write."""
        return await self.db.get(self.model, id, with_for_update=True)

    async def list(self, *, limit: int = 50, offset: int = 0) -> Sequence[ModelT]:
        result = await self.db.execute(select(self.model).limit(limit).offset(offset))
        return result.scalars().all()

    async def add(self, obj: ModelT) -> ModelT:
        self.db.add(obj)
        await self.db.flush()  # assign PK/defaults without ending the transaction
        return obj

    async def delete(self, obj: ModelT) -> None:
        await self.db.delete(obj)
        await self.db.flush()
